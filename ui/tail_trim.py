"""双尾键盘控制的两行机械中位：只提交点击行，回执后刷新静止目标。"""
import math
import uuid

from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton
from ui.numeric_inputs import NoWheelDoubleSpinBox


class TailTrim(QObject):
    """配置接口按对写入；未点击的另一行使用板端值，绝不提交其草稿。"""

    changed = pyqtSignal()
    saved = pyqtSignal(str, str)
    error = pyqtSignal(str)
    requested = pyqtSignal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.labels = [QLabel('尾1偏置'), QLabel('尾2偏置')]
        self.spins = [NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox()]
        self.buttons = [QPushButton('设定'), QPushButton('设定')]
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.fail('未收到确认，请核对板端状态'))
        self.reset()

    def attach(self, grid):
        """沿用胸鳍脉宽的网格、字号与间距。"""
        for i, (label, spin, button) in enumerate(zip(self.labels, self.spins, self.buttons)):
            title = ('前段，38 脚', '后段，40 脚')[i]
            label.setToolTip(title)
            spin.setDecimals(3)
            spin.setRange(-.5, .5)
            spin.setSingleStep(.001)
            spin.setSuffix(' rad')
            spin.setKeyboardTracking(False)
            spin.setToolTip(f'{title}；停止摆尾后点设定，立即调整并保存到当前鱼')
            button.setToolTip(spin.toolTip())
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, index=i: self.requested.emit(index))
            row = QHBoxLayout()
            row.addWidget(spin)
            row.addWidget(button)
            grid.addWidget(label, i+1, 0)
            grid.addLayout(row, i+1, 1)

    def reset(self):
        """断线不保留上一条鱼的临时输入或待处理请求。"""
        self.timeout.stop()
        self.source = self.pending = self.confirmed = None
        self.baseline = [0., 0.]
        for spin in self.spins:
            spin.setValue(0.)
        self.refresh(False)

    def refresh(self, active):
        for widget in self.labels + self.spins + self.buttons:
            widget.setEnabled(bool(active and self.source is not None and not self.pending))

    def owns(self, widget):
        return widget in self.buttons or any(widget is spin or spin.isAncestorOf(widget)
                                             for spin in self.spins)

    def readback(self, source, values, previous_bias):
        """周期回报相同值时，不打断正在编辑的内容。"""
        if self.pending or (self.source is source and self.confirmed == values):
            return
        if values is not None and not (isinstance(values, list) and len(values) == 2 and
                all(type(v) in (int, float) and math.isfinite(v) and -.5 <= v <= .5 for v in values)):
            return
        self.source, self.confirmed = source, values
        self.baseline = list(values) if values is not None else [previous_bias] * 2
        for spin, value in zip(self.spins, self.baseline):
            spin.setValue(value)
        self.changed.emit()

    def submit(self, index):
        """保留另一关节已生效的中位。"""
        spin = self.spins[index]
        if not spin.isEnabled() or self.source is None or self.pending:
            return
        spin.interpretText()
        values = self.baseline.copy()
        values[index] = spin.value()
        request_id = uuid.uuid4().hex
        self.pending = (request_id, index, values)
        self.timeout.start(3500)
        self.changed.emit()
        if not self.source.send_tail_trim(values, request_id):
            self.fail('配置发送失败')

    def fail(self, reason):
        self.timeout.stop()
        self.pending = None
        self.changed.emit()
        self.error.emit('尾关节偏置保存失败：' + reason)

    def acknowledge(self, source, data):
        if not self.pending or self.source is not source or self.pending[0] != data.get('request_id'):
            return
        _, index, values = self.pending
        if not data.get('ok') or data.get('values') != values:
            self.fail(str(data.get('error', '板端确认值不匹配')))
            return
        self.timeout.stop()
        self.pending = None
        old, new = self.baseline[index], values[index]
        first = self.confirmed is None
        self.baseline = self.confirmed = values
        self.changed.emit()
        detail = (f'尾{index+1}偏置 {old:+.3f} 改为 {new:+.3f} rad' if old != new else
                  f'尾{index+1}偏置标定为 {new:+.3f} rad' if first else '')
        self.saved.emit(f'尾{index+1}偏置', detail)
