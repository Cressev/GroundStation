"""One independent zoom window for each camera's live preview stream."""
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                             QToolButton, QVBoxLayout, QWidget)


class ZoomCanvas(QWidget):
    factorChanged = pyqtSignal(float)
    fullscreenRequested = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.frame = None
        self.message = ""
        self.factor = 1.0
        self.offset = QPointF()
        self.drag = None
        self.setAttribute(Qt.WA_OpaquePaintEvent)

    def set_frame(self, frame, message=""):
        self.frame, self.message = frame, message
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#12181f"))
        if self.frame is None:
            painter.setPen(Qt.white)
            painter.drawText(self.rect().adjusted(20, 10, -20, -10),
                             Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        w, h = self.frame.width(), self.frame.height()
        scale = min(self.width() / w, self.height() / h) * self.factor
        dx = (w * scale - self.width()) / 2
        dy = (h * scale - self.height()) / 2
        # Keep the picture centered on any axis that fits entirely inside the window.
        self.offset.setX(max(-dx, min(dx, self.offset.x())) if dx > 0 else 0)
        self.offset.setY(max(-dy, min(dy, self.offset.y())) if dy > 0 else 0)
        target = QRectF(-dx, -dy, w * scale, h * scale).translated(self.offset)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(target, self.frame, QRectF(self.frame.rect()))

    def zoom(self, step, anchor=None):
        factor = min(8., max(1., self.factor * step))
        if anchor is None:
            anchor = QPointF()
        else:
            anchor = anchor - QRectF(self.rect()).center()
        self.offset = anchor + (self.offset - anchor) * (factor / self.factor)
        self.factor = factor
        if factor == 1:
            self.offset = QPointF()
        self.setCursor(Qt.OpenHandCursor if factor > 1 else Qt.ArrowCursor)
        self.factorChanged.emit(factor)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.zoom(1.25 if delta > 0 else .8, event.posF())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.factor > 1:
            self.drag = event.localPos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag is not None and event.buttons() & Qt.LeftButton:
            self.offset += event.localPos() - self.drag
            self.drag = event.localPos()
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.setCursor(Qt.OpenHandCursor if self.factor > 1 else Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fullscreenRequested.emit()


class ZoomWindow(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(title + " · 放大预览")
        self.was_maximized = False
        area = parent.screen().availableGeometry()
        self.resize(min(1040, int(area.width() * .78)), min(800, int(area.height() * .8)))
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.canvas = ZoomCanvas(self)
        layout.addWidget(self.canvas, 1)
        bar.addWidget(QLabel(title), 1)
        self.percent = QLabel("100%", alignment=Qt.AlignCenter)
        self.percent.setMinimumWidth(48)
        self.canvas.factorChanged.connect(lambda n: self.percent.setText(f"{n:.0%}"))

        def button(text, action):
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.clicked.connect(action)
            bar.addWidget(btn)
            return btn

        button("－", lambda: self.canvas.zoom(.8)).setFixedWidth(36)
        bar.addWidget(self.percent)
        button("＋", lambda: self.canvas.zoom(1.25)).setFixedWidth(36)
        button("适应窗口", self.fit)
        self.full = button("全屏", self.toggle_fullscreen)
        self.canvas.fullscreenRequested.connect(self.toggle_fullscreen)
        layout.addWidget(QLabel("滚轮缩放    拖动画面平移    双击或 F11 切换全屏    Esc 返回",
                                alignment=Qt.AlignCenter))

    def fit(self):
        self.canvas.zoom(0)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            if self.was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
            self.full.setText("全屏")
        else:
            self.was_maximized = self.isMaximized()
            self.showFullScreen()
            self.full.setText("退出全屏")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11 or (event.key() == Qt.Key_Escape and self.isFullScreen()):
            self.toggle_fullscreen()
        elif event.key() == Qt.Key_0:
            self.fit()
        else:
            super().keyPressEvent(event)


class PreviewLabel(QLabel):
    """Keep the latest full preview frame, independent of the thumbnail size."""
    def __init__(self, title):
        super().__init__("未预览", alignment=Qt.AlignCenter)
        self.title = title
        self.frame = self.dialog = None
        self.setToolTip("双击放大实时画面")
        self.button = QToolButton()
        self.button.setText("放大")
        self.button.setToolTip(f"放大{title}的实时画面")
        self.button.setAccessibleName(f"放大{title}")
        self.button.setEnabled(False)
        self.button.clicked.connect(self.open_zoom)

    def set_frame(self, frame):
        self.frame = frame
        self.button.setEnabled(True)
        self.setPixmap(frame.scaled(self.contentsRect().size(), Qt.KeepAspectRatio,
                                    Qt.SmoothTransformation))
        if self.dialog:
            self.dialog.canvas.set_frame(frame)

    def set_status(self, text):
        self.frame = None
        self.button.setEnabled(False)
        self.setText(text)
        if self.dialog:
            self.dialog.canvas.set_frame(None, text)

    def open_zoom(self):
        if self.frame is None:
            return
        if self.dialog is None:
            self.dialog = ZoomWindow(self, self.title)
            self.dialog.finished.connect(self._closed)
            self.dialog.canvas.set_frame(self.frame)
        if self.dialog.isMinimized():
            self.dialog.showNormal()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _closed(self):
        if self.dialog is not None:
            self.dialog.deleteLater()
            self.dialog = None

    def close_zoom(self):
        if self.dialog:
            self.dialog.close()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.open_zoom()
        else:
            super().mouseDoubleClickEvent(event)
