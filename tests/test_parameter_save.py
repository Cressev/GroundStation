"""用隔离窗口、模拟通信和临时目录验证参数保存。"""

import json
from unittest.mock import Mock, patch

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from controllers.xbox import XboxInputState
from test_last_connection import windows
from test_ui_state_machine import FakeCommunication


@pytest.fixture
def make_window(windows, monkeypatch, tmp_path):
    monkeypatch.setattr('controllers.xbox.PARAMS_FILE', tmp_path/'xbox.json')
    monkeypatch.setattr('controllers.depth.DEFAULT_PARAMS_PATH', tmp_path/'depth.json')
    monkeypatch.setattr('controllers.parallel_depth.PARAMS_PATH', tmp_path/'parallel.json')
    monkeypatch.setattr('controllers.xbox.XInputBackend', lambda: Mock(
        available=False, poll=Mock(return_value=XboxInputState())))

    def make(variant='dual'):
        w = windows[0](variant)
        w.communication = FakeCommunication()
        w._fish_connection_state = 'connected'
        w._apply_main_ui_state()
        w.show()
        w.activateWindow()
        QApplication.processEvents()
        return w
    return make


def shortcut(widget):
    widget.setFocus()
    QApplication.processEvents()
    QTest.keyClick(widget, Qt.Key_S, Qt.ControlModifier)
    QApplication.processEvents()


@pytest.mark.parametrize('variant', ['single', 'dual'])
def test_shortcut_and_button_report_only_changes(make_window, tmp_path, variant):
    w = make_window(variant)
    k = w.controllers['keyboard']
    w.enable_control_checkbox.setChecked(True)
    spin = k._param_inputs['slow_frequency']
    old = spin.value()
    spin.setKeyboardTracking(False)
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, '2.37')
    with patch.object(k, 'handle_key_press') as pressed, patch.object(k, 'handle_key_release') as released:
        shortcut(spin)
        assert not pressed.called and not released.called
    assert json.loads(k._params_path.read_text(encoding='utf-8'))['slow_frequency'] == 2.37
    change = f'慢频 {old:g} Hz 改为 2.37 Hz'
    assert change in w.info_text.toPlainText()
    assert '已保存' in w.status_bar.currentMessage()
    with patch.object(k, 'handle_key_press') as pressed:
        QTest.keyClick(w, Qt.Key_S)
        pressed.assert_called_once_with('S')
    k._apply_button.click()
    assert '无变化' in w.status_bar.currentMessage()
    spin.setValue(1.5)
    k._apply_button.click()
    log = (tmp_path/'logs'/f'groundstation_{variant}.log').read_text(encoding='utf-8')
    assert log.count(change) == 1 and '慢频 2.37 Hz 改为 1.5 Hz' in log
    assert '慢幅' not in log and '基础偏置' not in log
    if variant == 'dual':
        QTest.qWait(3300)
        assert '已保存' not in w.status_bar.currentMessage()


def test_experiment_and_disabled_shortcut(make_window, tmp_path):
    w = make_window()
    k = w.current_controller
    before = k._params_path.read_bytes()
    shortcut(w.info_text)
    assert not w.communication.commands and not k.active
    w.enable_control_checkbox.setChecked(True)
    k._param_inputs['slow_frequency'].setValue(2.37)
    k._experiment_speed.setCurrentIndex(1)
    spin = k._experiment_turn
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, '82')
    shortcut(spin)
    assert k._params_path.read_bytes() == before and k._experiment is None
    assert json.loads(k._experiment_path.read_text(encoding='utf-8'))['turn'] == 82
    k.status_changed.emit('自动实验完成（模拟）')
    log = (tmp_path/'logs'/'groundstation_dual.log').read_text(encoding='utf-8')
    assert '速度 慢速 改为 快速' in log and log.count('转弯时长 5 s 改为 82 s') == 1
    assert '自动实验完成（模拟）' in log


def test_failure_does_not_advance_baseline(make_window):
    w = make_window()
    w.enable_control_checkbox.setChecked(True)
    k = w.current_controller
    spin = k._param_inputs['base_bias']
    old = spin.value()
    spin.setValue(.13)
    with patch('controllers.base.os.replace', side_effect=OSError('locked')):
        shortcut(spin)
    assert '保存失败' in w.status_bar.currentMessage()
    assert '改为' not in w.info_text.toPlainText()
    shortcut(spin)
    assert f'基础偏置 {old:g} rad 改为 0.13 rad' in w.info_text.toPlainText()


@pytest.mark.parametrize('parallel', [False, True])
def test_depth_focus_never_saves_heading(make_window, parallel):
    w = make_window()
    w.depth_controller_combo.setCurrentIndex(int(parallel))
    w.enable_control_checkbox.setChecked(True)
    w.depth_enable_checkbox.setChecked(True)
    k = w.current_controller
    before = k._params_path.read_bytes()
    k._param_inputs['slow_frequency'].setValue(2.37)
    depth = w.axis_coordinator.depth
    spin = depth._loop_inputs['pitch']['kp'] if parallel else depth._period_input
    spin.setValue(3.5 if parallel else 250)
    shortcut(w.info_text)
    assert '选择' in w.status_bar.currentMessage()
    shortcut(spin)
    assert depth._params_path.exists() and k._params_path.read_bytes() == before
    assert [r['action'] for r in w.communication.depth_requests] == ['start', 'configure']
    assert ('俯仰 PID Kp' if parallel else '控制周期') in w.info_text.toPlainText()
    if not parallel:
        assert json.loads(depth._params_path.read_text(encoding='utf-8'))['period_ms'] == 250


def test_xbox_shortcut_and_button(make_window):
    w = make_window()
    w._switch_controller('xbox')
    xbox = w.current_controller
    xbox._backend.poll.return_value = XboxInputState(connected=True, controller_index=0)
    w.enable_control_checkbox.setChecked(True)
    spin = xbox._parameter_inputs['base_bias']
    spin.setValue(.13)
    shortcut(spin)
    assert '基础偏置' in w.info_text.toPlainText() and '已保存' in w.status_bar.currentMessage()
    spin.setValue(.14)
    xbox._apply_button.click()
    assert '基础偏置 0.13 rad 改为 0.14 rad' in w.info_text.toPlainText()


def test_log_rotation_and_error_recovery(make_window, tmp_path):
    w = make_window()
    log = tmp_path/'logs'/'groundstation_dual.log'
    w._system_log.maxBytes = 1
    w._log_message('第二卷')
    w._log_message('第三卷')
    assert '第二卷' in log.with_suffix('.log.1').read_text(encoding='utf-8')
    assert '第三卷' in log.read_text(encoding='utf-8')
    with patch.object(w._system_log, 'shouldRollover', side_effect=PermissionError('locked')):
        w._log_message('无法写入')
        w._log_message('仍无法写入')
    assert w.info_text.toPlainText().count('系统日志写入失败') == 1
    w._log_message('写入恢复')
    assert '写入恢复' in log.read_text(encoding='utf-8')


def test_depth_failed_save_does_not_send_configuration(make_window):
    w = make_window()
    w.depth_enable_checkbox.setChecked(True)
    depth = w.axis_coordinator.depth
    depth._period_input.setValue(250)
    with patch('controllers.base.os.replace', side_effect=OSError('locked')):
        shortcut(depth._period_input)
    assert '保存失败' in w.status_bar.currentMessage()
    assert [r['action'] for r in w.communication.depth_requests] == ['start']
    assert depth._depth_params['period_ms'] == 100
    assert not depth._params_path.exists()
