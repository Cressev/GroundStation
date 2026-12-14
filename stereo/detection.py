"""左目目标检测：可选 ONNX Runtime、等比填充和按类别抑制重叠框。"""

import ast
from pathlib import Path
import threading
import time

import cv2
import numpy as np


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "detection"
MAX_AGE = 0.35
CONFIDENCE = 0.35


class YoloDetector:
    """读取 Ultralytics Detect 的未内置 NMS 输出 [1, 4 + 类别数, N]。"""

    def __init__(self, path):
        if Path(path).suffix.lower() != ".onnx" or not Path(path).is_file():
            raise ValueError("请选择存在的 ONNX 权重")
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("请在地面站环境安装 onnxruntime") from exc

        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        inputs, outputs = self.session.get_inputs(), self.session.get_outputs()
        meta = self.session.get_modelmeta().custom_metadata_map
        if (len(inputs) != 1 or len(outputs) != 1 or meta.get("task", "detect") != "detect"
                or meta.get("end2end", "").lower() == "true"):
            raise ValueError("需要单输入、单输出的 YOLO Detect 模型，导出时关闭 NMS 和端到端输出")
        inp = inputs[0]
        if (inp.type != "tensor(float)" or len(inp.shape) != 4 or inp.shape[1] != 3
                or isinstance(inp.shape[0], int) and inp.shape[0] != 1):
            raise ValueError("模型输入应为单张 RGB 图片，格式为 FP32 NCHW")
        self.input_name = inp.name
        self.height, self.width = [v if isinstance(v, int) else 640 for v in inp.shape[2:]]
        if not all(32 <= v <= 2048 for v in (self.height, self.width)):
            raise ValueError("模型输入边长需在 32–2048 之间")
        names = ast.literal_eval(meta.get("names", "{}"))
        if isinstance(names, list):
            names = dict(enumerate(names))
        if not isinstance(names, dict):
            raise ValueError("模型类别表不正确")
        self.names = {int(k): str(v) for k, v in names.items()}
        self(np.zeros((self.height, self.width, 3), np.uint8))

    def __call__(self, frame):
        """返回归一化框，不修改传入的画面。"""
        h, w = frame.shape[:2]
        ratio = min(self.width / w, self.height / h)
        rw, rh = max(1, round(w * ratio)), max(1, round(h * ratio))
        dx, dy = (self.width - rw) // 2, (self.height - rh) // 2
        canvas = np.full((self.height, self.width, 3), 114, np.uint8)
        canvas[dy:dy+rh, dx:dx+rw] = cv2.resize(frame, (rw, rh))
        blob = cv2.dnn.blobFromImage(canvas, 1/255, swapRB=True)
        pred = self.session.run(None, {self.input_name: blob})[0]
        return decode(pred, self.names, dx, dy, rw, rh)


def decode(pred, names, dx, dy, width, height):
    """解开 YOLOv8/11 标准检测头；拒绝不兼容输出，不硬编码类别。"""
    if (pred.ndim != 3 or pred.shape[0] != 1 or not 5 <= pred.shape[1] <= 1028
            or pred.shape[2] <= 6 or (names and pred.shape[1] != 4 + len(names))):
        raise ValueError("不兼容的输出，需 [1, 4+类别数, N]，非分割或内置 NMS 模型")
    scores = pred[0, 4:].max(axis=0)
    ids = np.flatnonzero((scores >= CONFIDENCE) & (scores <= 1))
    if not ids.size:
        return []
    ids = ids[np.argsort(-scores[ids])[:1000]]
    classes = pred[0, 4:][:, ids].argmax(axis=0)
    xywh = pred[0, :4].T[ids].astype(np.float32)
    xywh[:, :2] -= xywh[:, 2:] * 0.5 + (dx, dy)
    xywh /= (width, height, width, height)
    xywh[:, 2:] += xywh[:, :2]
    np.clip(xywh, 0, 1, out=xywh)
    xywh[:, 2:] -= xywh[:, :2]
    valid = (xywh[:, 2:] > 0).all(axis=1)
    boxes, scores, classes = xywh[valid], scores[ids][valid], classes[valid]
    if not len(boxes):
        return []
    keep = cv2.dnn.NMSBoxesBatched(boxes.tolist(), scores.tolist(), classes.tolist(),
                                   CONFIDENCE, 0.45)
    return [(*boxes[i].tolist(), names.get(int(classes[i]), f"类别{classes[i]}"), float(scores[i]))
            for i in np.asarray(keep).ravel()[:30]]


class DetectionWorker:
    """单个后台线程；只留最新输入和最新结果，加载和释放模型也不在界面线程。"""

    def __init__(self, factory=YoloDetector):
        self.factory = factory
        self.condition = threading.Condition()
        self.closed = False
        self.generation = 0
        self.path = self.pending = self.output = None
        self.thread = threading.Thread(target=self._run, name="left-detection", daemon=True)
        self.thread.start()

    def configure(self, path):
        """切换模型、关闭或重置视频源；在途推理完成后检查版本。"""
        with self.condition:
            self.path = path
            self.pending = self.output = None
            self.generation += 1
            self.condition.notify()

    def submit(self, frame, fps):
        with self.condition:
            if self.path and not self.closed:
                self.pending = (time.perf_counter(), frame, fps)
                self.condition.notify()

    def take_latest(self):
        with self.condition:
            result, self.output = self.output, None
            return result

    def close(self):
        with self.condition:
            self.closed = True
            self.pending = self.output = None
            self.condition.notify()

    def _run(self):
        loaded = model = None
        last_start = 0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.path != loaded or self.pending)
                if self.closed:
                    return
                path, generation = self.path, self.generation
                loading = path != loaded
                if not loading:
                    delay = last_start + 1/self.pending[2] - time.perf_counter()
                    if delay > 0:
                        self.condition.wait(delay)
                        continue
                    stamp, frame, _ = self.pending
                    self.pending = None
            try:
                if loading:
                    model = None
                    loaded = None
                    if not path:
                        continue
                    model = self.factory(path)
                    loaded = path
                    last_start = 0
                    result = {"ready": True}
                else:
                    last_start = time.perf_counter()
                    if last_start - stamp > MAX_AGE:
                        continue
                    boxes = model(frame)
                    result = dict(stamp=stamp, boxes=boxes, finished=time.perf_counter())
            except Exception as exc:
                result = {"error": str(exc)[:300] or type(exc).__name__}
            with self.condition:
                if not self.closed and generation == self.generation:
                    if "error" in result:
                        self.path = self.pending = None
                    self.output = result
