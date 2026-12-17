"""双尾鱼机械零位：读回当前 Pico 的设置，不向运动通道发送命令。"""
import math
import uuid

from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import QGridLayout, QGroupBox, QLabel, QPushButton
from ui.numeric_inputs import NoWheelDoubleSpinBox


class TailTrim(QGroupBox):
    """仅显式保存时提交一对偏置，连接切换时丢弃临时编辑。"""

    changed = pyqtSignal()
    saved = pyqtSignal(str, str)
    error = pyqtSignal(str)

    def __init__(self):
        super().__init__('尾关节基础偏置')
        grid = QGridLayout(self)
        self.front, self.rear = NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox()
        for i, (spin, title) in enumerate(((self.front, '尾 1 · 前段 38'), (self.rear, '尾 2 · 后段 40'))):
            spin.setDecimals(3)
            spin.setRange(-.5, .5)
            spin.setSingleStep(.001)
            spin.setSuffix(' rad')
            spin.setKeyboardTracking(False)
            spin.setToolTip('每 0.001 rad 约为 0.637 µs，仅补偿机械中位')
            grid.addWidget(QLabel(title), i, 0)
            grid.addWidget(spin, i, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.button = QPushButton('保存到鱼')
        grid.addWidget(self.status, 2, 0)
        grid.addWidget(self.button, 2, 1)
        grid.setColumnStretch(1, 1)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.fail('未收到确认，请核对板端读回值'))
        self.reset()
        for spin in (self.front, self.rear):
            spin.valueChanged.connect(self._edited)

    def _edited(self):
        """编辑时提示尚未写入，周期状态回传不重置输入。"""
        if self.isEnabled() and not self.pending:
            self.refresh(True)

    def reset(self):
        self.timeout.stop()
        self.source = self.pending = self.confirmed = None
        self.setEnabled(False)
        self.hide()

    def values(self):
        return [self.front.value(), self.rear.value()]

    def refresh(self, idle):
        self.setEnabled(self.source is not None and idle and not self.pending)
        if self.pending:
            text = '等待板端确认'
        elif not idle:
            text = '停控后可标定'
        elif self.confirmed is None:
            text = '未保存 · 沿用旧值'
        elif self.values() != self.confirmed:
            text = '已修改 · 未保存'
        else:
            text = '已读回 · 全模式共用'
        self.status.setText(text)

    def readback(self, source, values, previous_bias):
        """相同的周期状态不能抢走编辑焦点或改写输入值。"""
        if self.pending or (self.source is source and self.confirmed == values):
            return
        if values is not None and not (isinstance(values, list) and len(values) == 2 and
                all(type(v) in (int, float) and math.isfinite(v) and -.5 <= v <= .5 for v in values)):
            return
        self.source, self.confirmed = source, values
        front, rear = values if values is not None else (previous_bias, previous_bias)
        self.front.setValue(front)
        self.rear.setValue(rear)
        self.show()
        self.changed.emit()

    def submit(self):
        """只在用户点击或快捷键触发时发配置请求。"""
        if not self.isEnabled() or self.source is None or self.pending:
            return
        for spin in (self.front, self.rear):
            spin.interpretText()
        self.pending = uuid.uuid4().hex
        self.timeout.start(3500)
        self.changed.emit()
        if not self.source.send_tail_trim(self.values(), self.pending):
            self.fail('配置发送失败')

    def fail(self, reason):
        self.timeout.stop()
        self.pending = None
        self.changed.emit()
        self.error.emit('尾关节偏置保存失败：' + reason)

    def acknowledge(self, source, data):
        if not self.pending or self.source is not source or self.pending != data.get('request_id'):
            return
        if not data.get('ok') or data.get('values') != self.values():
            self.fail(str(data.get('error', '板端确认值不匹配')))
            return
        self.timeout.stop()
        self.pending = None
        old, new = self.confirmed, self.values()
        self.confirmed = new
        self.changed.emit()
        changes = '；'.join(
            f'尾 {i+1} {old[i]:+.3f} 改为 {value:+.3f} rad' if old else
            f'尾 {i+1} 标定为 {value:+.3f} rad'
            for i, value in enumerate(new) if old is None or value != old[i])
        self.saved.emit('尾关节基础偏置', changes)
