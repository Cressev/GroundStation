"""双尾鱼机械零位：显式单节试位与两节持久保存相互独立。"""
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
    notice = pyqtSignal(str)

    def __init__(self):
        super().__init__('尾关节基础偏置')
        grid = QGridLayout(self)
        self.front, self.rear = NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox()
        self.preview_buttons = []
        for i, (spin, title) in enumerate(((self.front, '尾 1 · 前段 38'), (self.rear, '尾 2 · 后段 40'))):
            spin.setDecimals(3)
            spin.setRange(-.5, .5)
            spin.setSingleStep(.001)
            spin.setSuffix(' rad')
            spin.setKeyboardTracking(False)
            spin.setToolTip('每 0.001 rad 约为 0.637 µs，仅补偿机械中位')
            grid.addWidget(QLabel(title), i, 0)
            grid.addWidget(spin, i, 1)
            btn = QPushButton('设定')
            btn.setAutoDefault(False)
            btn.setToolTip(f'仅尾 {i+1} 短时输出 1 秒，不保存、不摆动')
            btn.clicked.connect(lambda checked=False, joint=i+1: self.preview(joint))
            grid.addWidget(btn, i, 2)
            self.preview_buttons.append(btn)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        grid.addWidget(self.hint, 2, 0, 1, 3)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.button = QPushButton('保存到鱼')
        grid.addWidget(self.status, 3, 0)
        grid.addWidget(self.button, 3, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.fail('未收到确认，请核对板端状态'))
        self.cooldown = QTimer(self)
        self.cooldown.setSingleShot(True)
        self.cooldown.timeout.connect(self._finish_preview)
        self.reset()
        for spin in (self.front, self.rear):
            spin.valueChanged.connect(self._edited)

    def _edited(self):
        """编辑时提示尚未写入，周期状态回传不重置输入。"""
        if self.isEnabled() and not self.pending:
            self.refresh(True)

    def reset(self):
        self.timeout.stop()
        self.cooldown.stop()
        self.joint = self.token = None
        self.source = self.pending = self.confirmed = None
        self.setEnabled(False)
        self.hide()

    def values(self):
        return [self.front.value(), self.rear.value()]

    def refresh(self, idle):
        self.setEnabled(self.source is not None and idle and not self.pending)
        for btn in self.preview_buttons:
            btn.setEnabled(bool(self.token))
        self.hint.setText('设定：仅该关节动作 1 秒，不保存' if self.token else
                          '当前服务不支持试位，仅可保存')
        if self.cooldown.isActive():
            text = f'尾 {self.joint} · 试位中'
        elif self.pending:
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

    def readback(self, source, values, previous_bias, token=None):
        """相同的周期状态不能抢走编辑焦点或改写输入值。"""
        supported = bool(self.token)
        self.token = token if isinstance(token, str) else None
        if supported != bool(self.token) and self.source is source:
            self.changed.emit()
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

    def preview(self, joint):
        """只有点击设定才触发；不提交另一行的草稿。"""
        if not self.isEnabled() or not self.token or self.pending or joint not in (1, 2):
            return
        spin = (self.front, self.rear)[joint-1]
        spin.interpretText()
        self.joint = joint
        self.pending = uuid.uuid4().hex
        self.timeout.start(3500)
        self.changed.emit()
        if not self.source.preview_tail_trim(joint, spin.value(), self.token, self.pending):
            self.fail('请求发送失败')

    def _finish_preview(self):
        """恢复编辑，不将试位误报为持久保存。"""
        self.joint = self.pending = None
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
        prefix = '尾关节试位失败：' if self.joint else '尾关节偏置保存失败：'
        self.timeout.stop()
        self.pending = self.joint = None
        self.changed.emit()
        self.error.emit(prefix + reason)

    def acknowledge(self, source, data):
        if not self.pending or self.source is not source or self.pending != data.get('request_id'):
            return
        if self.joint:
            if self.cooldown.isActive() or data.get('type') != 'tail_preview_ack':
                return
            if (not data.get('ok') or data.get('joint') != self.joint or
                    data.get('value') != self.values()[self.joint-1]):
                self.fail(str(data.get('error', '试位回执不匹配')))
                return
            self.timeout.stop()
            self.cooldown.start(1650)
            self.changed.emit()
            self.notice.emit(f"尾 {self.joint} 试位已受理：{data['value']:+.3f} rad，1 秒，不保存")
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
