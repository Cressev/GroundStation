"""双目预览的本地识别工具条。仅将左目归一化检测框送到绘制层。"""

from collections import deque
from pathlib import Path
import time

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QBoxLayout, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                             QMessageBox, QSizePolicy, QWidget)

from stereo.detection import DetectionWorker, MAX_AGE, MODEL_DIR
from ui.numeric_inputs import NoWheelComboBox


class DetectionBar(QWidget):
    """每次启动保持关闭，只记住选择的权重，不控制视频服务。"""

    KEY = "stereo/detection_weights"
    TRUST_KEY = "stereo/trusted_biology_sha256"
    message = pyqtSignal(str)

    def __init__(self, settings, label):
        super().__init__()
        self.settings = settings
        self.label = label
        self.worker = None
        self.approved = None
        self.trusted = set(settings.value(self.TRUST_KEY, "", type=str).split())
        self.device = None
        self.timestamps = deque()
        self.last_frame = self.last_stamp = self.shape = None
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self.poll)
        self.enabled_box = QCheckBox("左目识别")
        self.enabled_box.setToolTip("仅本机预览叠框，截图、录像、右目和增强页不叠框")
        self.models = NoWheelComboBox()
        self.models.setAccessibleName("目标识别权重")
        self.models.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.models.setMinimumWidth(80)
        for path in sorted(MODEL_DIR.glob("*.onnx")) + sorted(MODEL_DIR.glob("*.pt")):
            self._select_path(path, select=False)
        saved = settings.value(self.KEY, "", type=str) or settings.value("stereo/detection_onnx", "", type=str)
        if saved:
            self._select_path(Path(saved))
        self.choose = QPushButton("选权重…")
        self.choose.setToolTip("选择 ONNX 或可信的 YOLOv8/11 水下生物检测 PT")
        self.choose.clicked.connect(self._browse)
        self.rate = NoWheelComboBox()
        self.rate.setToolTip("识别上限，与相机采集、录像和显示帧率相互独立")
        for fps in (5, 10, 15, 20, 30):
            self.rate.addItem(f"{fps} FPS", fps)
        self.rate.setCurrentIndex(self.rate.findData(30))
        self.status = QLabel("识别已关")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setMinimumWidth(90)
        self.rows = QBoxLayout(QBoxLayout.TopToBottom, self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        model_row = QHBoxLayout()
        model_row.addWidget(self.enabled_box)
        model_row.addWidget(self.models, 1)
        model_row.addWidget(self.choose)
        rate_row = QHBoxLayout()
        rate_row.addWidget(QLabel("上限"))
        rate_row.addWidget(self.rate)
        rate_row.addWidget(self.status, 1)
        self.rows.addLayout(model_row, 1)
        self.rows.addLayout(rate_row, 1)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)
        self.models.currentIndexChanged.connect(self._changed)
        self.enabled_box.toggled.connect(self._toggle)
        self._refresh_path()

    def resizeEvent(self, event):
        """窄页分两行，不让权重和状态挤出横向滚动条。"""
        super().resizeEvent(event)
        direction = QBoxLayout.TopToBottom if event.size().width() < 650 else QBoxLayout.LeftToRight
        if direction != self.rows.direction():
            self.rows.setDirection(direction)

    def _select_path(self, path, select=True):
        index = self.models.findData(str(path))
        if index < 0:
            index = self.models.count()
            self.models.addItem(path.name, str(path))
            self.models.setItemData(index, str(path), Qt.ToolTipRole)
        if select:
            self.models.setCurrentIndex(index)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 YOLO 检测权重",
                    self.models.currentData() or str(MODEL_DIR),
                    "检测权重 (*.onnx *.pt);;ONNX (*.onnx);;水下生物检测 (*.pt)")
        if path:
            self._select_path(Path(path))

    def _refresh_path(self):
        self.models.setToolTip(self.models.currentData() or "先选择 ONNX 或水下生物 PT 权重")
        self.enabled_box.setEnabled(bool(self.models.currentData()))

    def _changed(self):
        self._refresh_path()
        self.settings.setValue(self.KEY, self.models.currentData())
        self._toggle(self.enabled_box.isChecked())

    def _toggle(self, enabled):
        self.device = None
        self.approved = None
        if enabled and self.worker is None:
            self.worker = DetectionWorker()
        self.reset_source()
        if enabled:
            self.timer.start()
            self.status.setText("加载中…")
        else:
            self.timer.stop()
            self.status.setText("识别已关")
        self.status.setToolTip("")

    def reset_source(self):
        """阻止上次连接、分辨率或标定的框跨画面显示。"""
        self.last_frame = self.last_stamp = self.shape = None
        self.timestamps.clear()
        self.label.set_boxes([])
        if self.worker:
            path = self.models.currentData() if self.enabled_box.isChecked() else None
            trusted = self.trusted.copy() if path and Path(path).suffix.lower() == ".pt" else set()
            if self.approved:
                trusted.add(self.approved)
            self.worker.configure(path, trusted)
            if path:
                self.status.setText("等待左目")

    def submit(self, frame):
        if not self.enabled_box.isChecked():
            return
        if self.shape != frame.shape:
            if self.shape is not None:
                self.reset_source()
            self.shape = frame.shape
        self.last_frame = time.perf_counter()
        self.worker.submit(frame, self.rate.currentData())

    def _confirm_pt(self, result):
        """来源由用户确认；仅在子进程核验和预热通过后持久化。"""
        path = result["path"]
        generation = self.worker.generation
        self.timer.stop()
        dialog = QMessageBox(QMessageBox.Warning, "确认水下生物模型来源", "",
                             QMessageBox.Yes | QMessageBox.No, self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(f"是否信任并加载这份水下生物检测权重？\n{path}\n"
                       "PT 文件存在执行代码的风险。只加载自己训练或来源可信的文件。\n"
                       "加载成功后记住此文件；内容变化会再次询问。")
        dialog.setDetailedText("SHA256: " + result["confirm"])
        dialog.setDefaultButton(QMessageBox.No)
        answer = dialog.exec_()
        dialog.deleteLater()
        if not self.worker or not self.enabled_box.isChecked():
            return
        self.timer.start()
        if generation != self.worker.generation or path != self.models.currentData():
            return
        if answer != QMessageBox.Yes:
            self.enabled_box.setChecked(False)
            self.status.setText("已取消加载")
            return
        self.approved = result["confirm"]
        self.reset_source()
        self.status.setText("加载中…")

    def poll(self):
        result = self.worker.take_latest()
        now = time.perf_counter()
        if result and "confirm" in result:
            self._confirm_pt(result)
            return
        if result and "error" in result:
            self.enabled_box.setChecked(False)
            self.status.setText("识别失败 · 悬停查看")
            self.status.setToolTip(result["error"])
            self.message.emit(f"左目识别失败（{self.models.currentText()}）：{result['error']}")
            return
        if result and self.approved and result.get("digest") == self.approved:
            self.trusted.add(self.approved)
            self.settings.setValue(self.TRUST_KEY, " ".join(sorted(self.trusted)))
            self.approved = None
        if result and "device" in result:
            self.device = result["device"]
            if result["fallback"]:
                self.status.setToolTip("CUDA 不可用，已回退 CPU：" + result["fallback"])
        if result and "ready" in result:
            self.status.setText(self.device + (" 等待左目" if not self.last_frame else " 识别中…"))
        if result and "boxes" in result:
            self.timestamps.append(result["finished"])
            while len(self.timestamps) > 2 and now - self.timestamps[0] > 1.5:
                self.timestamps.popleft()
            if now - result["stamp"] <= MAX_AGE:
                self.last_stamp = result["stamp"]
                self.label.set_boxes(result["boxes"])
                fps = "—"
                if len(self.timestamps) > 1 and self.timestamps[-1] > self.timestamps[0]:
                    fps = f"{(len(self.timestamps)-1)/(self.timestamps[-1]-self.timestamps[0]):.1f}"
                self.status.setText(f"{self.device} {fps} FPS · {len(result['boxes'])} 个")
            else:
                self.status.setText("推理过慢 · 已丢弃")
        if self.last_stamp and now - self.last_stamp > MAX_AGE:
            self.last_stamp = None
            self.label.set_boxes([])
            self.status.setText("等待新结果")
        if self.last_frame and now - self.last_frame > 1:
            self.last_frame = None
            self.timestamps.clear()
            self.status.setText("等待左目")

    def shutdown(self):
        self.enabled_box.setChecked(False)
        if self.worker:
            self.worker.close()
            self.worker = None
