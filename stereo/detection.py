"""左目目标检测：ONNX 或可信水下生物 PT，共用等比填充和去重。"""

import ast
import hashlib
import io
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import time

import stereo_runtime  # spawn 子进程也保持与主程序相同的 OpenCV
import cv2
import numpy as np


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "detection"
MAX_AGE = 0.35
CONFIDENCE = 0.35
BRACKISH_PT = {
    "4ea0763f8ddded74caf177c12866c8000707320b131fd769c796cf97f19ea724": 6308650,
    "2a96029dbbe0477e3cf6dc9f0427d0400037c884ff4d4b4573e4dfe0de86090b": 22579562,
}


class YoloDetector:
    """读取 Ultralytics Detect 的未内置 NMS 输出 [1, 4 + 类别数, N]。"""

    def __init__(self, path, cuda=False):
        if Path(path).suffix.lower() != ".onnx" or not Path(path).is_file():
            raise ValueError("请选择存在的 ONNX 权重")
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("请在地面站环境安装 onnxruntime") from exc

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1 if cuda else 3
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        provider = "CUDAExecutionProvider" if cuda else "CPUExecutionProvider"
        if provider not in ort.get_available_providers():
            raise RuntimeError("当前 ONNX Runtime 不支持 " + provider)
        self.session = ort.InferenceSession(str(path), options, providers=[provider])
        if self.session.get_providers()[0] != provider:
            raise RuntimeError("CUDA 初始化失败，请检查 CUDA 12 和 cuDNN 9")
        self.session.disable_fallback()
        self.device = "GPU" if cuda else "CPU"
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
        return decode(self._predict(blob), self.names, dx, dy, rw, rh)

    def _predict(self, blob):
        return self.session.run(None, {self.input_name: blob})[0]


class TrustRequired(Exception):
    """未确认的文件只计算摘要，不反序列化。"""


def _pt_bytes(path, trusted):
    """校验和加载使用相同字节，避免同名替换继承信任。"""
    limit = 256 * 1024 * 1024
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("PT 文件为空或超过 256 MiB")
    digest = hashlib.sha256(data).hexdigest()
    if BRACKISH_PT.get(digest) != len(data) and digest not in trusted:
        raise TrustRequired(digest)
    return io.BytesIO(data), digest


def _biology_names(names):
    """只接受全部类别均在支持范围内的水下生物检测模型。"""
    supported = {
        "fish", "small_fish", "crab", "shrimp", "jellyfish", "starfish",
        "sea_cucumber", "shell", "scallop", "sea_urchin", "urchin", "coral",
        "鱼", "鱼类", "小鱼", "螃蟹", "蟹", "虾", "水母", "海星", "海参", "贝壳",
        "扇贝", "海胆", "珊瑚",
    }
    if isinstance(names, (tuple, list)):
        names = dict(enumerate(names))
    if not isinstance(names, dict) or not names:
        raise ValueError("PT 缺少类别表")
    labels = {int(k): str(v) for k, v in names.items()}
    if (set(labels) != set(range(len(names))) or
            any(v.strip().lower().replace(" ", "_").replace("-", "_") not in supported
                for v in labels.values())):
        raise ValueError("PT 类别不在支持的水下生物范围内，请选择纯生物检测模型")
    return labels


class BiologyDetector(YoloDetector):
    """在推理子进程受限读取标准 YOLOv8/11 生物检测检查点。"""

    def __init__(self, path, trusted):
        data, self.digest = _pt_bytes(path, trusted)
        runtime = MODEL_DIR.parents[1] / ".runtime"
        vendor = runtime / "torch-vendor.txt"
        if vendor.is_file():
            folder = Path(vendor.read_text(encoding="utf-8-sig").strip())
            if not folder.is_absolute() or not (folder / "torch").is_dir():
                raise ValueError("本机 PyTorch 依赖路径不可用")
            sys.path.insert(0, str(folder))
        os.environ.update(YOLO_OFFLINE="true", YOLO_AUTOINSTALL="false",
                          YOLO_CONFIG_DIR=str(runtime / "ultralytics"))
        import torch
        from torch import nn
        from ultralytics.nn import modules as m
        from ultralytics.nn.tasks import DetectionModel
        self.torch = torch
        torch.set_num_threads(3)
        layers = [set, DetectionModel, nn.SiLU, nn.BatchNorm2d, nn.ModuleList, nn.Sequential,
                  nn.Conv2d, nn.Identity, nn.MaxPool2d, nn.Upsample, m.Attention, m.Bottleneck,
                  m.C2PSA, m.C2f, m.block.C3k, m.C3k2, m.DFL, m.block.PSABlock, m.SPPF,
                  m.Concat, m.Conv, m.DWConv, m.Detect]
        try:
            with torch.serialization.safe_globals(layers):
                checkpoint = torch.load(data, map_location="cpu", weights_only=True)
        except Exception as exc:
            raise ValueError("PT 受限读取失败，请选用标准 YOLOv8/11 Detect 生物权重") from exc
        model = checkpoint.get("ema") if isinstance(checkpoint, dict) else None
        if model is None and isinstance(checkpoint, dict):
            model = checkpoint.get("model")
        if type(model) is not DetectionModel or type(model.model[-1]) is not m.Detect:
            raise ValueError("需要完整的 YOLOv8/11 Detect 生物模型，不能只含参数字典")
        self.names = _biology_names(model.names)
        if model.model[-1].nc != len(self.names):
            raise ValueError("检测头类别数与生物类别表不匹配")
        model = model.float().eval()
        self.width = self.height = 640
        self.device = "CPU"
        self.fallback = "PyTorch 未检测到 CUDA"
        sample = np.zeros((640, 640, 3), np.uint8)
        if torch.cuda.is_available():
            try:
                self.model = model.cuda()
                self.device = "GPU"
                self(sample)
                self.fallback = ""
                return
            except RuntimeError as exc:
                self.fallback = str(exc)[:240]
                self.device = "CPU"
        self.model = model.cpu()
        self(sample)

    def _predict(self, blob):
        with self.torch.inference_mode():
            image = self.torch.from_numpy(blob)
            if self.device == "GPU":
                image = image.cuda()
            return self.model(image)[0].cpu().numpy()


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


def _cuda_main(pipe, path, trusted):
    """分开加载两套运行库，不改变主进程的图像增强运行库。"""
    try:
        if Path(path).suffix.lower() == ".pt":
            model = BiologyDetector(path, trusted)
        else:
            runtime = MODEL_DIR.parents[1] / ".runtime" / "onnx-gpu"
            if (runtime / "onnxruntime").is_dir():
                sys.path.insert(0, str(runtime))
            if sys.platform == "win32":
                default = Path(sys.prefix).parent / "yolov8/Lib/site-packages/torch/lib"
                dll_dir = Path(os.environ.get("GS_CUDA_DLL_DIR", default))
                if dll_dir.is_dir():
                    os.environ["PATH"] = str(dll_dir) + os.pathsep + os.environ["PATH"]
                    dll_handle = os.add_dll_directory(str(dll_dir))  # 保持到 CUDA 延迟加载完成
            model = YoloDetector(path, cuda=True)
        pipe.send({"device": model.device, "fallback": getattr(model, "fallback", ""),
                   "digest": getattr(model, "digest", None)})
        while True:
            frame = pipe.recv()
            if frame is None:
                return
            pipe.send({"boxes": model(frame)})
    except TrustRequired as exc:
        pipe.send({"confirm": str(exc)})
    except (BrokenPipeError, EOFError):
        pass
    except Exception as exc:
        pipe.send({"error": str(exc)[:300]})
    finally:
        pipe.close()


class CudaDetector:
    """阻塞通信只发生在识别工作线程，同一时刻最多传一张左图。"""

    def __init__(self, path, trusted=()):
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=_cuda_main, args=(child, path, trusted), daemon=True)
        try:
            self.process.start()
            child.close()
            ready = self._read(45)
            self.device = ready["device"]
            self.fallback = ready["fallback"]
            self.digest = ready["digest"]
        except Exception:
            child.close()
            self.close()
            raise

    def _read(self, timeout):
        if not self.pipe.poll(timeout):
            raise TimeoutError("CUDA 响应超时")
        result = self.pipe.recv()
        if "confirm" in result:
            raise TrustRequired(result["confirm"])
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def __call__(self, frame):
        self.pipe.send(frame)
        return self._read(5)["boxes"]

    def close(self):
        self.pipe.close()
        if self.process.pid:
            self.process.join(.5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(1)


def load_detector(path, trusted=()):
    """CUDA 初始化或预热失败才回退，预览仍可使用。"""
    if not Path(path).is_file():
        raise ValueError("找不到识别权重")
    if Path(path).suffix.lower() == ".pt":
        return CudaDetector(path, trusted)
    if Path(path).suffix.lower() != ".onnx":
        raise ValueError("权重格式不支持")
    try:
        return CudaDetector(path)
    except Exception as exc:
        model = YoloDetector(path)
        model.fallback = str(exc) or type(exc).__name__
        return model


class DetectionWorker:
    """单个后台线程；只留最新输入和最新结果，加载和释放模型也不在界面线程。"""

    def __init__(self, factory=load_detector):
        self.factory = factory
        self.condition = threading.Condition()
        self.closed = False
        self.generation = 0
        self.trusted = ()
        self.path = self.pending = self.output = None
        self.thread = threading.Thread(target=self._run, name="left-detection", daemon=True)
        self.thread.start()

    def configure(self, path, trusted=()):
        """切换模型、关闭或重置视频源；在途推理完成后检查版本。"""
        with self.condition:
            self.path = path
            self.trusted = tuple(trusted)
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
        next_start = 0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.path != loaded or self.pending)
                if self.closed:
                    break
                path, generation, trusted = self.path, self.generation, self.trusted
                loading = path != loaded
                if not loading:
                    delay = next_start - time.perf_counter()
                    if delay > 0:
                        self.condition.wait(delay)
                        continue
                    stamp, frame, fps = self.pending
                    self.pending = None
            try:
                if loading:
                    if isinstance(model, CudaDetector):
                        model.close()
                    model = None
                    loaded = None
                    if not path:
                        continue
                    model = self.factory(path, trusted) if trusted else self.factory(path)
                    loaded = path
                    next_start = 0
                    result = {"ready": True}
                else:
                    start = time.perf_counter()
                    if start - stamp > MAX_AGE:
                        continue
                    # 按绝对节拍限速，吸收定时器抖动；长停顿后不补跑遗漏帧。
                    next_start = max(next_start, start - .45/fps) + 1/fps
                    boxes = model(frame)
                    result = dict(stamp=stamp, boxes=boxes, finished=time.perf_counter())
                result.update(device=getattr(model, "device", "CPU"), fallback=getattr(model, "fallback", ""))
                if getattr(model, "digest", None):
                    result["digest"] = model.digest
            except TrustRequired as exc:
                result = {"confirm": str(exc), "path": path}
            except Exception as exc:
                result = {"error": str(exc)[:300] or type(exc).__name__}
            with self.condition:
                if not self.closed and generation == self.generation:
                    if "error" in result or "confirm" in result:
                        self.path = self.pending = None
                    self.output = result
        if isinstance(model, CudaDetector):
            model.close()
