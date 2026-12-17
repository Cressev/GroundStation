#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
控制器基类和键盘控制器实现
Controller Base Class and Keyboard Controller Implementation
"""

from abc import ABC, abstractmethod
from PyQt5.QtCore import QObject, pyqtSignal, QTimer
from PyQt5.QtWidgets import QWidget, QComboBox
from typing import Dict, Any
import json
import math
import time
import tempfile
from pathlib import Path

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from communication.base import ControlCommand
from config import KEYBOARD_MAPPING, CONTROL_LIMITS, KEYBOARD_CONTROL_DEFAULTS

# 旧参数迁移来源；正式UI按variant使用独立文件，旧工具入口保持兼容。
PARAMS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "keyboard_params.json")


def write_control_parameters(path, parameters, create_only=False):
    """Atomically save one independent file; migration never replaces existing data."""
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                prefix=f'.{path.stem}_', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(parameters, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        if create_only:
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        else:
            os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ControllerBase(QObject):
    """控制器基类"""
    
    # 信号定义
    control_command_generated = pyqtSignal(ControlCommand)
    status_changed = pyqtSignal(str)
    parameters_saved = pyqtSignal(str, str)
    
    def __init__(self):
        super().__init__()
        self._active = False
        self._current_command = ControlCommand()

    def _track_parameters(self, title, fields):
        """以恢复后的显示值为基准，返回只在成功落盘后调用的通知函数。"""
        def snapshot():
            return {label: (field.currentText() if isinstance(field, QComboBox)
                            else f'{field.value():g}{field.suffix()}')
                    for label, field in fields.items()}

        previous = snapshot()

        def saved():
            nonlocal previous
            current = snapshot()
            changes = [f'{label} {previous[label]} 改为 {value}'
                       for label, value in current.items() if previous[label] != value]
            previous = current
            self.parameters_saved.emit(title, '；'.join(changes))

        return saved
        
    @property
    def active(self) -> bool:
        return self._active
        
    @abstractmethod
    def activate(self) -> bool:
        """激活控制器"""
        pass
        
    @abstractmethod
    def deactivate(self) -> bool:
        """停用控制器"""
        pass
        
    @abstractmethod
    def get_control_widget(self) -> QWidget:
        """获取控制界面组件"""
        pass
        
    def get_current_command(self) -> ControlCommand:
        """获取当前控制命令"""
        return self._current_command

class KeyboardController(ControllerBase):
    """键盘控制器"""
    
    def __init__(self, enable_kappa=True, turn_direction=1,
                 enable_phase=True, enable_experiments=True, variant=None):
        """按variant隔离存储；turn_direction仅校准手动左右，不改变实验语义。"""
        super().__init__()
        if variant not in (None, 'single', 'dual'):
            raise ValueError('variant must be single or dual')
        self._parameter_variant = variant
        self._legacy_params_path = Path(PARAMS_FILE)
        self._params_path = (self._legacy_params_path.with_name(
            f'{self._legacy_params_path.stem}_{variant}.json')
            if variant else self._legacy_params_path)
        self._parameter_storage_warning = None
        if variant:
            self._migrate_variant_parameters()
        if turn_direction not in (-1, 1):
            raise ValueError('turn_direction must be -1 or 1')
        self._turn_direction = turn_direction
        self._enable_kappa = bool(enable_kappa)
        self._enable_phase = bool(enable_phase)
        self._enable_experiments = bool(enable_experiments)
        self._key_states = {}
        self._experiment = None
        self._control_widget = None
        self._update_timer = QTimer()
        self._update_timer.timeout.connect(self._update_control)
        self._update_timer.setInterval(100)  # 10Hz

        self._keyboard_params = {}
        self.set_keyboard_parameters(**self._load_saved_parameters())

        # 运动状态（保持状态而非瞬时按键）
        self._motion_state = "stop"  # stop, slow_forward, slow_left, slow_right, fast_forward, fast_left, fast_right
        
        # 胸鳍脉宽控制 (500-2500 μs)
        self._pec_angle = CONTROL_LIMITS["pec_angle"]["default"]
        self._pec_angle_step = 10  # 每次增减10μs
        self._pectoral_override = None
        
        # 上次发送的命令，用于检测变化
        self._last_sent_command = None
        
    def activate(self) -> bool:
        """激活键盘控制"""
        try:
            self._active = True
            self._update_timer.start()
            self.status_changed.emit("键盘控制已激活")
            return True
        except Exception as e:
            self.status_changed.emit(f"键盘控制激活失败: {e}")
            return False
            
    def deactivate(self) -> bool:
        """停用键盘控制"""
        try:
            self._experiment = None
            self._active = False
            self._update_timer.stop()
            self._key_states.clear()
            self._motion_state = "stop"
            self.status_changed.emit("键盘控制已停用")
            return True
        except Exception as e:
            self.status_changed.emit(f"键盘控制停用失败: {e}")
            return False
    
    def get_control_widget(self) -> QWidget:
        """获取键盘控制界面"""
        if self._control_widget is None:
            self._control_widget = self._create_keyboard_widget()
        return self._control_widget
    
    def _create_keyboard_widget(self) -> QWidget:
        """创建键盘控制界面"""
        from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, 
                                     QLabel, QGroupBox, QGridLayout,
                                     QPushButton, QComboBox,
                                     QSizePolicy)
        from ui.numeric_inputs import NoWheelComboBox, NoWheelDoubleSpinBox, NoWheelSpinBox
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QFont
        
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)
        
        # 标题
        title = QLabel("键盘控制")
        title.setAlignment(Qt.AlignCenter)
        title.setFont(QFont("Arial", 16, QFont.Bold))
        layout.addWidget(title)
        
        # 控制说明
        control_group = QGroupBox("控制按键说明")
        control_layout = QGridLayout(control_group)
        control_layout.setHorizontalSpacing(8)
        control_layout.setVerticalSpacing(4)
        
        mappings = [
            ("慢速前进", "w"),
            ("慢速左转", "a"),
            ("慢速右转", "d"),
            ("快速前进", "W (=Shift+w)"),
            ("快速左转", "A (=Shift+a)"),
            ("快速右转", "D (=Shift+d)"),
            ("停止/归中", "s / Space"),
            ("胸鳍+", "Q"),
            ("胸鳍-", "E"),
            ("切换绘图", "P"),
            ("清空数据", "C")
        ]
        
        for i, (action, key) in enumerate(mappings):
            row, col = i // 2, (i % 2) * 2
            control_layout.addWidget(QLabel(f"{action}:"), row, col)
            control_layout.addWidget(QLabel(f"[{key}]"), row, col + 1)
        
        layout.addWidget(control_group)

        # 参数输入
        input_group = QGroupBox("开环控制参数")
        input_layout = QGridLayout(input_group)
        input_layout.setHorizontalSpacing(8)
        input_layout.setVerticalSpacing(6)
        input_layout.setColumnStretch(0, 0)
        input_layout.setColumnStretch(1, 1)
        self._param_inputs = {}
        fields = {}

        def add_spin(row, key, label, minimum, maximum, step, suffix, decimals=3):
            label_widget = QLabel(label)
            label_widget.setMinimumWidth(58)
            input_layout.addWidget(label_widget, row, 0)
            spin = NoWheelDoubleSpinBox()
            spin.setRange(minimum, maximum)
            spin.setSingleStep(step)
            spin.setDecimals(decimals)
            spin.setValue(self._keyboard_params[key])
            spin.setSuffix(suffix)
            spin.setMinimumWidth(112)
            spin.setMaximumWidth(140)
            spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self._param_inputs[key] = spin
            fields[label] = spin
            input_layout.addWidget(spin, row, 1)

        add_spin(0, "base_bias", "基础偏置", CONTROL_LIMITS["tail_offset"]["min"],
                 CONTROL_LIMITS["tail_offset"]["max"], 0.0001, " rad", decimals=4)
        add_spin(1, "slow_frequency", "慢频", CONTROL_LIMITS["tail_frequency"]["min"],
                 CONTROL_LIMITS["tail_frequency"]["max"], 0.1, " Hz")
        add_spin(2, "slow_amplitude", "慢幅", CONTROL_LIMITS["tail_amplitude"]["min"],
                 CONTROL_LIMITS["tail_amplitude"]["max"], 0.01, " rad")
        add_spin(3, "slow_turn_bias", "慢转", 0.0,
                 CONTROL_LIMITS["tail_offset"]["max"],
                 0.01, " rad")
        add_spin(4, "fast_frequency", "快频", CONTROL_LIMITS["tail_frequency"]["min"],
                 CONTROL_LIMITS["tail_frequency"]["max"], 0.1, " Hz")
        add_spin(5, "fast_amplitude", "快幅", CONTROL_LIMITS["tail_amplitude"]["min"],
                 CONTROL_LIMITS["tail_amplitude"]["max"], 0.01, " rad")
        add_spin(6, "fast_turn_bias", "快转", 0.0,
                 CONTROL_LIMITS["tail_offset"]["max"],
                 0.01, " rad")
        if self._enable_phase:
            add_spin(7, "tail_phase_diff", "相位差", -6.282, 6.282,
                     0.1, " rad")
        if self._enable_kappa:
            add_spin(8, "tail_kappa", "去程占比 κ", 0.1, 0.9, 0.01, "")
            self._param_inputs["tail_kappa"].setToolTip(
                "最小角度到最大角度占完整周期的比例；0.5对称，低于0.5去程快、回程慢。")

        if self._enable_kappa:
            input_layout.addWidget(QLabel("转弯模式"), 9, 0)
            self._turn_mode_input = QComboBox()
            for label, value in (("仅偏置", "bias"), ("仅 κ", "kappa"),
                                 ("偏置 + κ", "combined")):
                self._turn_mode_input.addItem(label, value)
            self._turn_mode_input.setCurrentIndex(
                self._turn_mode_input.findData(self._keyboard_params["turn_mode"]))
            self._turn_mode_input.setToolTip(
                "基础偏置始终保留；" +
                ("左转使用 1−κ，右转使用设定 κ。" if self._turn_direction < 0
                 else "左转使用设定 κ，右转使用 1−κ。") + "前进为 κ=0.5。")
            input_layout.addWidget(self._turn_mode_input, 9, 1)
            fields['转弯模式'] = self._turn_mode_input

        # 胸鳍脉宽直接设定：与 Q/E 增量调节共用同一个状态。
        input_layout.addWidget(QLabel("胸鳍脉宽"), 10, 0)
        pec_layout = QHBoxLayout()
        self._pec_pulse_input = NoWheelSpinBox()
        self._pec_pulse_input.setRange(
            int(CONTROL_LIMITS["pec_angle"]["min"]),
            int(CONTROL_LIMITS["pec_angle"]["max"]))
        self._pec_pulse_input.setSingleStep(10)
        self._pec_pulse_input.setValue(int(self._pec_angle))
        self._pec_pulse_input.setSuffix(" μs")
        self._pec_pulse_input.setMinimumWidth(112)
        self._pec_pulse_input.setMaximumWidth(140)
        set_pec_button = QPushButton("设定")
        self._set_pec_button = set_pec_button
        set_pec_button.clicked.connect(self._set_pec_from_widget)
        pec_layout.addWidget(self._pec_pulse_input)
        pec_layout.addWidget(set_pec_button)
        input_layout.addLayout(pec_layout, 10, 1)

        button_layout = QHBoxLayout()
        apply_button = QPushButton("应用参数")
        self._apply_button = apply_button
        self._keyboard_saved = self._track_parameters('键盘控制', fields)
        apply_button.clicked.connect(self._apply_parameters_from_widget)
        stop_button = QPushButton("停止/归中")
        stop_button.clicked.connect(self.stop_motion)
        button_layout.addWidget(apply_button)
        button_layout.addWidget(stop_button)
        input_layout.addLayout(button_layout, 11, 0, 1, 2)

        layout.addWidget(input_group)

        if self._enable_experiments:
            experiment_group = QGroupBox("自动转弯实验")
            self._experiment_group = experiment_group
            experiment_layout = QGridLayout(experiment_group)
            self._experiment_speed = NoWheelComboBox()
            self._experiment_speed.addItem("慢速", "slow")
            self._experiment_speed.addItem("快速", "fast")
            self._experiment_kind = NoWheelComboBox()
            self._experiment_kind.addItem("仅偏置", "bias")
            if self._enable_kappa:
                self._experiment_kind.addItem("仅 κ", "kappa")
                self._experiment_kind.addItem("偏置 + κ", "combined")
            self._experiment_direction = NoWheelComboBox()
            self._experiment_direction.addItem("左（负偏置）", -1)
            self._experiment_direction.addItem("右（正偏置）", 1)
            self._experiment_kappa_choice = NoWheelComboBox()
            self._experiment_kappa_choice.addItem("κ（上方设定值）", "kappa")
            self._experiment_kappa_choice.addItem("1−κ（互补值）", "complement")
            self._experiment_kappa_choice.setEnabled(False)
            self._experiment_kind.currentIndexChanged.connect(self._update_experiment_choices)
            self._experiment_straight = NoWheelDoubleSpinBox()
            self._experiment_straight.setRange(0.0, 300.0)
            self._experiment_straight.setToolTip("设为 0 秒时直接转弯")
            self._experiment_straight.setValue(5.0)
            self._experiment_straight.setSuffix(" s")
            self._experiment_turn = NoWheelDoubleSpinBox()
            self._experiment_turn.setRange(0.0, 300.0)
            self._experiment_turn.setToolTip("设为 0 秒时只直游，到时自动停止")
            self._experiment_turn.setValue(5.0)
            self._experiment_turn.setSuffix(" s")
            self._experiment_path = self._params_path.with_name(
                f'{self._params_path.stem}_experiment.json')
            self._restore_experiment_inputs()
            for combo in (self._experiment_speed, self._experiment_kind, self._experiment_direction,
                          self._experiment_kappa_choice):
                combo.currentIndexChanged.connect(self._save_experiment_inputs)
            for spin in (self._experiment_straight, self._experiment_turn):
                spin.setKeyboardTracking(False)
                spin.valueChanged.connect(self._save_experiment_inputs)
            experiment_fields = {"速度": self._experiment_speed, "实验类型": self._experiment_kind,
                                 "偏置方向": self._experiment_direction, "κ选择": self._experiment_kappa_choice,
                                 "直游时长": self._experiment_straight,
                                 "转弯时长": self._experiment_turn}
            self._experiment_saved = self._track_parameters('自动转弯实验', experiment_fields)
            for row, (label, control) in enumerate(experiment_fields.items()):
                experiment_layout.addWidget(QLabel(label), row, 0)
                experiment_layout.addWidget(control, row, 1)
            start_experiment = QPushButton("开始自动实验")
            start_experiment.clicked.connect(self._start_experiment_from_widget)
            stop_experiment = QPushButton("停止实验")
            stop_experiment.clicked.connect(self.stop_motion)
            self._experiment_plan = QLabel()
            self._experiment_plan.setWordWrap(True)
            experiment_layout.addWidget(self._experiment_plan, 6, 0, 1, 2)
            self._refresh_experiment_plan()
            experiment_layout.addWidget(start_experiment, 7, 0)
            experiment_layout.addWidget(stop_experiment, 7, 1)
            self._experiment_label = QLabel("实验状态：未运行")
            self._experiment_label.setWordWrap(True)
            experiment_layout.addWidget(self._experiment_label, 8, 0, 1, 2)
            experiment_hint = QLabel("实验按“实验类型”执行，与手动转弯模式独立。慢转、快转和 κ 需在上方应用。实验中修改的参数下次生效。")
            experiment_hint.setWordWrap(True)
            experiment_layout.addWidget(experiment_hint, 9, 0, 1, 2)
            layout.addWidget(experiment_group)
        
        # 当前参数显示
        params_group = QGroupBox("当前控制参数")
        params_layout = QVBoxLayout(params_group)
        
        self._motion_label = QLabel(f"运动状态: 停止")
        self._freq_label = QLabel(f"摆尾频率: {self._current_command.tail_frequency:.2f} Hz")
        self._amp_label = QLabel(f"摆尾幅度: {self._current_command.tail_amplitude:.2f} rad")
        self._offset_label = QLabel(f"偏移角度: {self._current_command.tail_offset:.4f} rad")
        self._pec_label = QLabel(f"胸鳍脉宽: {self._pec_angle} μs")
        self._kappa_label = QLabel("去程占比 κ: 0.500（停止）")
        self._param_label = QLabel(self._format_parameter_summary())
        self._param_label.setWordWrap(True)
        
        params_layout.addWidget(self._motion_label)
        params_layout.addWidget(self._freq_label)
        params_layout.addWidget(self._amp_label)
        params_layout.addWidget(self._offset_label)
        params_layout.addWidget(self._pec_label)
        if self._enable_kappa:
            params_layout.addWidget(self._kappa_label)
        params_layout.addWidget(self._param_label)
        
        layout.addWidget(params_group)
        
        layout.addStretch()
        
        return widget

    def _clamp(self, value, minimum, maximum):
        return max(minimum, min(float(value), maximum))

    def _clamp_frequency(self, value):
        return self._clamp(
            value,
            CONTROL_LIMITS["tail_frequency"]["min"],
            CONTROL_LIMITS["tail_frequency"]["max"]
        )

    def _clamp_amplitude(self, value):
        return self._clamp(
            value,
            CONTROL_LIMITS["tail_amplitude"]["min"],
            CONTROL_LIMITS["tail_amplitude"]["max"]
        )

    def _clamp_offset(self, value):
        return self._clamp(
            value,
            CONTROL_LIMITS["tail_offset"]["min"],
            CONTROL_LIMITS["tail_offset"]["max"]
        )

    def set_keyboard_parameters(self, base_bias, slow_frequency, slow_amplitude,
                                slow_turn_bias, fast_frequency, fast_amplitude,
                                fast_turn_bias, tail_phase_diff=1.57, tail_kappa=0.5,
                                turn_mode="combined"):
        """应用键盘开环控制参数，所有输入在控制器层再次限幅。"""
        # 转向量以基础偏置为中心, 单侧范围受tail_offset.max限制
        turn_max = CONTROL_LIMITS["tail_offset"]["max"]
        tail_kappa = float(tail_kappa)
        tail_kappa = self._clamp(tail_kappa, 0.1, 0.9) if math.isfinite(tail_kappa) else 0.5
        self._keyboard_params = {
            "base_bias": self._clamp_offset(base_bias),
            "slow_frequency": self._clamp_frequency(slow_frequency),
            "slow_amplitude": self._clamp_amplitude(slow_amplitude),
            "slow_turn_bias": self._clamp(slow_turn_bias, 0.0, turn_max),
            "fast_frequency": self._clamp_frequency(fast_frequency),
            "fast_amplitude": self._clamp_amplitude(fast_amplitude),
            "fast_turn_bias": self._clamp(fast_turn_bias, 0.0, turn_max),
            "tail_phase_diff": self._clamp(tail_phase_diff, -6.282, 6.282),
            "tail_kappa": tail_kappa,
            "turn_mode": turn_mode if turn_mode in ("bias", "kappa", "combined") else "combined",
        }
        if hasattr(self, "_param_label"):
            self._param_label.setText(self._format_parameter_summary())
        if hasattr(self, "_experiment_plan"):
            self._refresh_experiment_plan()

    def _apply_parameters_from_widget(self):
        """从界面读取参数，点击应用后才生效。"""
        if not hasattr(self, "_param_inputs"):
            return
        self.set_keyboard_parameters(
            base_bias=self._param_inputs["base_bias"].value(),
            slow_frequency=self._param_inputs["slow_frequency"].value(),
            slow_amplitude=self._param_inputs["slow_amplitude"].value(),
            slow_turn_bias=self._param_inputs["slow_turn_bias"].value(),
            fast_frequency=self._param_inputs["fast_frequency"].value(),
            fast_amplitude=self._param_inputs["fast_amplitude"].value(),
            fast_turn_bias=self._param_inputs["fast_turn_bias"].value(),
            tail_phase_diff=(self._param_inputs["tail_phase_diff"].value()
                             if self._enable_phase else self._keyboard_params["tail_phase_diff"]),
            tail_kappa=(self._param_inputs["tail_kappa"].value() if self._enable_kappa
                        else self._keyboard_params["tail_kappa"]),
            turn_mode=(self._turn_mode_input.currentData() if self._enable_kappa
                       else self._keyboard_params["turn_mode"]),
        )
        saved = self._save_parameters()
        self._last_sent_command = None
        self._update_control()
        if saved:
            self._keyboard_saved()

    def set_pec_pulse(self, pulse_width):
        """设定胸鳍 PWM 脉宽并立即生成一条包含该值的控制命令。"""
        if self._pectoral_override is not None:
            self.status_changed.emit('胸鳍由深度控制占用，请先停止深度控制')
            return False
        minimum = int(CONTROL_LIMITS["pec_angle"]["min"])
        maximum = int(CONTROL_LIMITS["pec_angle"]["max"])
        self._pec_angle = max(minimum, min(int(pulse_width), maximum))
        if hasattr(self, "_pec_pulse_input"):
            self._pec_pulse_input.setValue(self._pec_angle)
        if hasattr(self, "_pec_label"):
            self._pec_label.setText(f"胸鳍脉宽: {self._pec_angle} μs")
        self._last_sent_command = None
        self._update_control()
        self.status_changed.emit(f"胸鳍脉宽已设定为 {self._pec_angle} μs")

    def set_pectoral_override(self, pulse_width):
        """Transfer pectoral ownership without emitting a complete stale tail command."""
        self._pectoral_override = pulse_width
        if pulse_width is not None:
            self._pec_angle = max(500, min(2500, int(pulse_width)))
            if hasattr(self, '_pec_pulse_input'):
                self._pec_pulse_input.setValue(self._pec_angle)
        for name in ('_pec_pulse_input', '_set_pec_button'):
            if hasattr(self, name):
                getattr(self, name).setEnabled(pulse_width is None)
        if hasattr(self, '_pec_label'):
            owner = '（深度控制）' if pulse_width is not None else ''
            self._pec_label.setText(f'胸鳍脉宽: {self._pec_angle} μs{owner}')

    def _set_pec_from_widget(self):
        """读取胸鳍脉宽输入框，并通过控制器现有信号链发送。"""
        self.set_pec_pulse(self._pec_pulse_input.value())

    def _format_parameter_summary(self):
        p = self._keyboard_params
        return (
            "参数: "
            f"base={p['base_bias']:.4f}, "
            f"慢速 f={p['slow_frequency']:.2f} A={p['slow_amplitude']:.3f} turn={p['slow_turn_bias']:.3f}, "
            f"快速 f={p['fast_frequency']:.2f} A={p['fast_amplitude']:.3f} turn={p['fast_turn_bias']:.3f}"
            + (f", κ={p['tail_kappa']:.3f}, 模式="
               f"{dict(bias='仅偏置', kappa='仅 κ', combined='偏置 + κ')[p['turn_mode']]}" if self._enable_kappa else "")
        )

    def get_base_bias(self):
        return self._keyboard_params["base_bias"]

    def _migrate_variant_parameters(self):
        """Freeze the legacy seed into separate files; never overwrite either fish."""
        targets = [self._legacy_params_path.with_name(
            f'{self._legacy_params_path.stem}_{variant}.json') for variant in ('single', 'dual')]
        if all(path.exists() for path in targets):
            return
        seed = dict(KEYBOARD_CONTROL_DEFAULTS, turn_mode='combined')
        try:
            if self._legacy_params_path.exists():
                loaded = json.loads(self._legacy_params_path.read_text(encoding='utf-8-sig'))
                if not isinstance(loaded, dict):
                    raise ValueError('legacy parameters must be an object')
                seed = loaded
        except (OSError, ValueError, UnicodeError) as error:
            self._parameter_storage_warning = f'旧键盘参数无法读取，独立文件使用默认值：{error}'
        for path in targets:
            if not path.exists():
                try:
                    write_control_parameters(path, seed, create_only=True)
                except (OSError, ValueError) as error:
                    self._parameter_storage_warning = f'创建鱼型独立参数文件失败：{error}'

    def _load_saved_parameters(self):
        """Load only this fish's file after migration; corruption never borrows another fish."""
        params = dict(KEYBOARD_CONTROL_DEFAULTS)
        params["turn_mode"] = "combined"
        try:
            with open(self._params_path, "r", encoding="utf-8-sig") as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                raise ValueError('parameters must be an object')
            for k in params:
                if k in saved:
                    params[k] = saved[k] if k == "turn_mode" else float(saved[k])
        except (OSError, ValueError, TypeError, UnicodeError) as error:
            self._parameter_storage_warning = f'键盘参数无法读取，使用默认值：{error}'
        return params

    def _save_parameters(self):
        """Save this fish atomically without touching the legacy or other variant file."""
        try:
            write_control_parameters(self._params_path, self._keyboard_params)
            return True
        except (OSError, ValueError) as e:
            self.status_changed.emit(f"键盘参数已应用，但保存失败: {e}")
            return False

    def _restore_experiment_inputs(self):
        """只恢复已知输入，忽略无效字段；绝不恢复运动、计时器或运行阶段。"""
        try:
            saved = json.loads(self._experiment_path.read_text(encoding='utf-8-sig'))
            if not isinstance(saved, dict):
                raise ValueError('格式应为 JSON 对象')
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            self.status_changed.emit(f'自动转弯实验参数读取失败，使用默认值：{error}')
            return
        for key, combo in (('speed', self._experiment_speed), ('kind', self._experiment_kind),
                           ('direction', self._experiment_direction),
                           ('kappa_choice', self._experiment_kappa_choice)):
            value = saved.get(key)
            for index in range(combo.count()):
                option = combo.itemData(index)
                if type(value) is type(option) and value == option:
                    combo.setCurrentIndex(index)
                    break
        for key, spin in (('straight', self._experiment_straight), ('turn', self._experiment_turn)):
            value = saved.get(key)
            if type(value) in (int, float) and spin.minimum() <= value <= spin.maximum():
                spin.setValue(value)

    def _experiment_inputs(self):
        """读取下一次实验使用的输入，不包含运行状态和开环参数。"""
        return dict(speed=self._experiment_speed.currentData(),
                    kind=self._experiment_kind.currentData(),
                    direction=self._experiment_direction.currentData(),
                    kappa_choice=self._experiment_kappa_choice.currentData(),
                    straight=self._experiment_straight.value(),
                    turn=self._experiment_turn.value())

    def _save_experiment_inputs(self):
        """实验设置独立写入，不触发应用键盘参数、重新计时或发送命令。"""
        self._refresh_experiment_plan()
        try:
            write_control_parameters(self._experiment_path, self._experiment_inputs())
            self._experiment_saved()
        except (OSError, ValueError) as error:
            self.status_changed.emit(f'自动转弯实验参数保存失败：{error}')

    @staticmethod
    def _experiment_turn_values(inputs, params):
        """实验预览与实际命令共用同一套转向规则，返回附加偏置和 κ。"""
        kind = inputs["kind"]
        bias = 0.0
        kappa = 0.5
        if kind in ("bias", "combined"):
            bias = inputs["direction"] * params[inputs["speed"] + "_turn_bias"]
        if kind in ("kappa", "combined"):
            complement = (inputs["direction"] > 0 if kind == "combined"
                          else inputs.get("kappa_choice") == "complement")
            kappa = params["tail_kappa"]
            if complement:
                kappa = round(1.0 - kappa, 12)
        return bias or 0.0, kappa

    def _refresh_experiment_plan(self):
        inputs = self._experiment_inputs()
        bias, kappa = self._experiment_turn_values(inputs, self._keyboard_params)
        straight, turn = inputs["straight"], inputs["turn"]
        warning = False
        if not turn:
            text = f"下次启动将直游 {straight:g} 秒后停止" if straight else "直游和转弯时长不能同时为 0 秒"
            warning = not straight
        else:
            text = f"下次启动的转弯段　附加偏置 {bias:+.3f} rad，κ={kappa:.3f}"
            if bias == 0 and kappa == 0.5:
                warning = True
                field = "慢转" if inputs["speed"] == "slow" else "快转"
                if inputs["kind"] == "bias":
                    reason = f"仅偏置且{field}为 0"
                    if self._enable_kappa and self._keyboard_params["tail_kappa"] != 0.5:
                        reason += "。如需按 κ 转弯，请将实验类型选为“仅 κ”"
                elif inputs["kind"] == "kappa":
                    reason = "仅 κ 且 κ 为 0.500"
                else:
                    reason = f"{field}为 0 且 κ 为 0.500"
                text = f"转弯段仍会直游。{reason}。"
        self._experiment_plan.setText(text)
        self._experiment_plan.setStyleSheet("color: #b64909; font-weight: bold" if warning else "")

    def _update_experiment_choices(self):
        kind = self._experiment_kind.currentData()
        self._experiment_direction.setEnabled(kind in ('bias', 'combined'))
        self._experiment_kappa_choice.setEnabled(kind == 'kappa')

    def _start_experiment_from_widget(self):
        """仅在鱼型支持且控制已启动时开启定时实验。"""
        if not self._enable_experiments:
            self.status_changed.emit("当前鱼型不提供自动转弯实验")
            return
        if not self._active:
            self.status_changed.emit("请先连接机器鱼并启动键盘航向控制")
            return
        self._experiment_straight.interpretText()
        self._experiment_turn.interpretText()
        params = dict(self._keyboard_params)
        inputs = self._experiment_inputs()
        if inputs["straight"] == 0 and inputs["turn"] == 0:
            message = "直游和转弯时长不能同时为 0 秒"
            if self._experiment is None:
                self._experiment_label.setText(message)
            self.status_changed.emit(message)
            return
        speed = inputs['speed']
        if params[speed + "_frequency"] <= 0 or params[speed + "_amplitude"] <= 0:
            self.status_changed.emit("实验频率和幅度必须大于零，请先应用参数")
            return
        straight_first = inputs["straight"] > 0
        self._experiment = dict(params=params, **inputs, started=time.monotonic(),
                                stage="straight" if straight_first else "turn")
        if straight_first:
            self._motion_state = speed + "_forward"
        else:
            self._motion_state = speed + ("_left" if inputs["direction"] < 0 else "_right")
        self._last_sent_command = None
        stage_label = "直游" if straight_first else "转弯"
        self.status_changed.emit(f"自动实验开始：{stage_label}，地面站时间 {time.time():.3f}")
        self._update_control()

    def stop_motion(self):
        self._experiment = None
        if hasattr(self, "_experiment_label"):
            self._experiment_label.setText("实验状态：已停止")
        self._motion_state = "stop"
        self._last_sent_command = None
        self._update_control()
    
    def handle_key_press(self, key: str):
        """处理按键按下 - 切换运动状态
        方向键用大小写区分快慢: 小写w/a/d=慢速, 大写W/A/D(Shift或大写锁产生)=快速
        """
        self._key_states[key] = True
        if key in ("w", "a", "d", "W", "A", "D", "Shift+W", "Shift+A", "Shift+D", "s", "S", "Space"):
            if self._experiment is not None:
                self._experiment = None
                if hasattr(self, "_experiment_label"):
                    self._experiment_label.setText("实验状态：键盘接管")
                self.status_changed.emit("自动实验已由键盘接管")

        # 方向控制 - 按一次切换状态并保持
        if key == "w":
            self._motion_state = "slow_forward"
        elif key == "a":
            self._motion_state = "slow_left"
        elif key == "d":
            self._motion_state = "slow_right"
        elif key in ("W", "Shift+W"):
            self._motion_state = "fast_forward"
        elif key in ("A", "Shift+A"):
            self._motion_state = "fast_left"
        elif key in ("D", "Shift+D"):
            self._motion_state = "fast_right"
        elif key in (KEYBOARD_MAPPING["backward"], "s", "S", "Space"):
            self._motion_state = "stop"
        
    def handle_key_release(self, key: str):
        """处理按键释放"""
        self._key_states[key] = False

    def _update_pectoral_control(self) -> bool:
        """按 Q/E 更新胸鳍脉宽，返回本周期是否需要同步输入框。"""
        if self._pectoral_override is not None:
            self._pec_angle = int(self._pectoral_override)
            return False
        if self._key_states.get(KEYBOARD_MAPPING["increase_pec"], False):  # Q键
            self._pec_angle = min(
                self._pec_angle + self._pec_angle_step,
                CONTROL_LIMITS["pec_angle"]["max"]
            )
            return True
        if self._key_states.get(KEYBOARD_MAPPING["decrease_pec"], False):  # E键
            self._pec_angle = max(
                self._pec_angle - self._pec_angle_step,
                CONTROL_LIMITS["pec_angle"]["min"]
            )
            return True
        return False

    def _update_control(self):
        """更新控制命令"""
        if not self._active:
            return

        experiment = self._experiment
        if experiment is not None:
            elapsed = time.monotonic() - experiment["started"]
            if elapsed >= experiment["straight"] + experiment["turn"]:
                self._experiment = None
                self._motion_state = "stop"
                self.status_changed.emit(f"自动实验完成，地面站时间 {time.time():.3f}")
                if hasattr(self, "_experiment_label"):
                    self._experiment_label.setText("实验状态：完成并停止")
                experiment = None
            elif elapsed >= experiment["straight"] and experiment["stage"] == "straight":
                experiment["stage"] = "turn"
                self._motion_state = experiment["speed"] + ("_left" if experiment["direction"] < 0 else "_right")
                bias, kappa = self._experiment_turn_values(experiment, experiment["params"])
                if bias or kappa != 0.5:
                    # A small change may otherwise be hidden by command deduplication.
                    self._last_sent_command = None
                self.status_changed.emit(
                    f"自动实验切换转弯，地面站时间 {time.time():.3f}，附加偏置 {bias:+.3f} rad，κ={kappa:.3f}")
            if experiment is not None and hasattr(self, "_experiment_label"):
                deadline = experiment["straight"]
                stage = "直游"
                if experiment["stage"] == "turn":
                    deadline += experiment["turn"]
                    values = self._experiment_turn_values(experiment, experiment["params"])
                    stage = "转弯段（仍为直游）" if values == (0, 0.5) else "转弯"
                remaining = math.ceil((deadline - elapsed) * 10) / 10
                self._experiment_label.setText(f"实验状态：{stage}，剩余 {remaining:.1f} s")

        # Q/E 控制胸鳍脉宽（增量式，长按生效）。仅按键调节时才回写输入框，
        # 避免 100 ms 控制定时器覆盖用户尚未提交的手动输入。
        pec_adjusted_by_key = self._update_pectoral_control()
        
        # 基于运动状态设置参数
        p = experiment["params"] if experiment is not None else self._keyboard_params
        # 只校正手动左右；自动实验的正/负偏置和直接κ仍按用户指定的原数值。
        turn_direction = self._turn_direction if experiment is None else 1
        motion_label_text = "停止"
        self._current_command.tail_phase_diff = p.get("tail_phase_diff", 1.57)
        self._current_command.tail_kappa = 0.5
        
        if self._motion_state == "stop":
            self._current_command.tail_frequency = 0.0
            self._current_command.tail_amplitude = 0.0
            self._current_command.tail_offset = p["base_bias"]
            motion_label_text = "停止"
        elif self._motion_state == "slow_forward":
            self._current_command.tail_frequency = p["slow_frequency"]
            self._current_command.tail_amplitude = p["slow_amplitude"]
            self._current_command.tail_offset = p["base_bias"]
            motion_label_text = "慢速前进"
        elif self._motion_state == "slow_left":
            self._current_command.tail_frequency = p["slow_frequency"]
            self._current_command.tail_amplitude = p["slow_amplitude"]
            self._current_command.tail_offset = p["base_bias"] - turn_direction * p["slow_turn_bias"]
            motion_label_text = "慢速左转"
        elif self._motion_state == "slow_right":
            self._current_command.tail_frequency = p["slow_frequency"]
            self._current_command.tail_amplitude = p["slow_amplitude"]
            self._current_command.tail_offset = p["base_bias"] + turn_direction * p["slow_turn_bias"]
            motion_label_text = "慢速右转"
        elif self._motion_state == "fast_forward":
            self._current_command.tail_frequency = p["fast_frequency"]
            self._current_command.tail_amplitude = p["fast_amplitude"]
            self._current_command.tail_offset = p["base_bias"]
            motion_label_text = "快速前进"
        elif self._motion_state == "fast_left":
            self._current_command.tail_frequency = p["fast_frequency"]
            self._current_command.tail_amplitude = p["fast_amplitude"]
            self._current_command.tail_offset = p["base_bias"] - turn_direction * p["fast_turn_bias"]
            motion_label_text = "快速左转"
        elif self._motion_state == "fast_right":
            self._current_command.tail_frequency = p["fast_frequency"]
            self._current_command.tail_amplitude = p["fast_amplitude"]
            self._current_command.tail_offset = p["base_bias"] + turn_direction * p["fast_turn_bias"]
            motion_label_text = "快速右转"
        
        # 模式只作用于转弯；基础偏置用于机械校准，前进保持对称波形。
        turning = self._motion_state in ("slow_left", "slow_right", "fast_left", "fast_right")
        mode = p["turn_mode"] if self._enable_kappa else "bias"
        if turning and mode == "kappa":
            self._current_command.tail_offset = p["base_bias"]
        if turning and mode in ("kappa", "combined"):
            kappa = p["tail_kappa"]
            use_set_kappa = self._motion_state.endswith("left")
            if turn_direction < 0:
                use_set_kappa = not use_set_kappa
            self._current_command.tail_kappa = kappa if use_set_kappa else round(1.0 - kappa, 12)

        if experiment is not None and experiment["stage"] == "turn":
            bias, kappa = self._experiment_turn_values(experiment, p)
            self._current_command.tail_offset = p["base_bias"] + bias
            self._current_command.tail_kappa = kappa
            if bias == 0 and kappa == 0.5:
                motion_label_text = "转弯段仍为直游"
            elif experiment["kind"] != "bias":
                motion_label_text = "自动偏置 + κ 转弯" if experiment["kind"] == "combined" else "自动 κ 转弯"

        # 偏置限幅: ±0.5的转向范围以基础偏置为中位, 而不是绝对零位
        # (舵机摆幅围绕偏置中心, 因此合成偏置允许越过绝对±0.5, 最大到±1.0)
        turn_range = CONTROL_LIMITS["tail_offset"]["max"]
        self._current_command.tail_offset = max(
            p["base_bias"] - turn_range,
            min(self._current_command.tail_offset, p["base_bias"] + turn_range)
        )
        self._current_command.timestamp = time.time()
        self._current_command.pec_angle = self._pec_angle
        
        # 更新界面显示
        if hasattr(self, '_motion_label'):
            self._motion_label.setText(f"运动状态: {motion_label_text}")
        if hasattr(self, '_freq_label'):
            self._freq_label.setText(f"摆尾频率: {self._current_command.tail_frequency:.2f} Hz")
            self._amp_label.setText(f"摆尾幅度: {self._current_command.tail_amplitude:.2f} rad")
            self._offset_label.setText(f"偏移角度: {self._current_command.tail_offset:.4f} rad")
            self._pec_label.setText(f"胸鳍脉宽: {self._pec_angle} μs")
            freq = self._current_command.tail_frequency
            kappa = self._current_command.tail_kappa
            timing = (f"去程 {kappa/freq:.3f} s / 回程 {(1-kappa)/freq:.3f} s"
                      if freq > 0 else "停止")
            self._kappa_label.setText(f"去程占比 κ: {kappa:.3f}（{timing}）")
        if (pec_adjusted_by_key and hasattr(self, '_pec_pulse_input') and
                self._pec_pulse_input.value() != self._pec_angle):
            self._pec_pulse_input.setValue(self._pec_angle)
        
        # 只在命令变化时发送（避免静止时持续发送）
        current_cmd_tuple = (
            round(self._current_command.tail_frequency, 2),
            round(self._current_command.tail_amplitude, 2), 
            round(self._current_command.tail_offset, 4),
            round(self._current_command.tail_phase_diff, 3),
            round(self._current_command.tail_kappa, 3),
            self._pec_angle
        )
        
        if self._last_sent_command != current_cmd_tuple:
            self._last_sent_command = current_cmd_tuple
            self.control_command_generated.emit(self._current_command)
