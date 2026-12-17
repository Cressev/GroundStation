"""双目鱼 2 的离线输入、控制桥状态及发送故障回归。"""
import time
from unittest.mock import Mock

from PyQt5.QtTest import QTest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication
from test_last_connection import windows
from test_parameter_save import make_window
from communication.socket_client import SocketCommunication


def report(w, count=0, epoch=0, source=None):
    data = dict(type='state', tail_trim=None, ack_count=count)
    if epoch is not None:
        data['tail_preview_token'] = f'{"a"*32}:{epoch}:987'
    w._handle_board_state(source or w.communication, data, time.monotonic())


def start(make_window, epoch=0):
    w = make_window('dual2')
    link = w.communication
    link.send_control_arm = Mock(return_value=True)
    link.send_control_stop = Mock(return_value=True)
    report(w, epoch=epoch)
    assert w._set_control_armed(True)
    return w, link


def test_lost_epoch_revokes_without_replaying(make_window):
    w, link = start(make_window)
    report(w, 1, 1)
    k = w.current_controller
    k.handle_key_press('w')
    k._update_control()
    assert link.commands[-1].tail_amplitude > 0
    report(w, 2, 1)
    report(w, 2, 2, object())
    assert w._control_armed
    before = len(link.commands)
    report(w, 2, 2)
    assert not w._control_armed and not k.active
    assert len(link.commands) == before and link.send_control_arm.call_count == 1
    assert w.communication is link and link.connected
    assert w._set_control_armed(True)
    report(w, 3, 3)
    assert w._control_armed and link.commands[-1].tail_amplitude == 0


def test_no_ack_and_repeated_sends_do_not_extend_timeout(make_window):
    w, link = start(make_window, None)
    start_at = time.monotonic()
    w.axis_coordinator._publish(force=True)
    w._handle_board_state(link, dict(type='state', tail_trim=None, ack_count=0), start_at+2.)
    w._check_direct_link(start_at+2.6)
    assert not w._control_armed and not w.enable_control_checkbox.isChecked()
    assert '控制桥发布计数未增加' in w.info_text.toPlainText()
    link.send_control_stop.assert_called_once()


def test_idle_needs_no_new_commands_but_requires_state(make_window):
    w, link = start(make_window)
    report(w, 1, 1)
    report(w, 1, 1)
    w._check_direct_link(time.monotonic()+1.)
    assert w._control_armed
    w._check_direct_link(time.monotonic()+3.)
    assert not w._control_armed
    link.send_control_arm.assert_called_once()


def test_heartbeat_failure_notifies_on_open_receive_side():
    link = SocketCommunication()
    link.socket = Mock()
    link.socket.sendall.side_effect = OSError('timeout')
    link._connected = True
    changed = Mock()
    link.set_connection_callback(changed)
    link._heartbeat_loop()
    assert not link.connected
    changed.assert_called_once_with(False)


def test_kappa_reverse_at_upper_bound(make_window):
    w, link = start(make_window)
    k = w.current_controller
    k._keyboard_params.update(tail_kappa=.9, turn_mode='kappa')
    for key in 'ad':
        k.handle_key_press(key)
        k._update_control()
    assert sorted(cmd.tail_kappa for cmd in link.commands[-2:]) == [.1, .9]


def test_numeric_focus_and_space(make_window):
    w, link = start(make_window)
    k = w.current_controller
    spin = k._param_inputs['slow_frequency']
    spin.setFocus()
    QApplication.processEvents()
    QTest.keyClicks(spin, 'w')
    k._update_control()
    assert link.commands[-1].tail_amplitude > 0
    QTest.keyClick(spin, Qt.Key_Space)
    k._update_control()
    assert not link.commands[-1].tail_amplitude


def test_fast_enable_stop_enable_and_second_axis(make_window):
    w, link = start(make_window)
    assert len(link.commands) == 1 and not link.commands[0].tail_amplitude
    assert w._set_control_armed(False)
    assert w._set_control_armed(True)
    report(w, 1, 1)
    report(w, 3, 2)
    assert w._control_armed
    assert w._set_depth_control_armed(True)
    assert w._set_control_armed(False)
    assert w._set_control_armed(True)
    assert link.send_control_arm.call_count == 2
    report(w, 4, 3)
    assert not w._control_armed and not w.axis_coordinator.depth_enabled


def test_missed_arm_not_hidden_by_another_clients_count(make_window):
    w, link = start(make_window)
    report(w, 20, 0)
    w._direct.arm_at -= 3.
    w._check_direct_link()
    assert not w._control_armed
    assert '未更新启控代数' in w.info_text.toPlainText()
    assert w._set_control_armed(True)
    report(w, 21, 1)
    assert w._control_armed


def test_send_failure_and_late_disconnect_notify_once():
    from communication.base import ControlCommand
    link = SocketCommunication()
    link.socket = Mock()
    link.socket.sendall.side_effect = OSError('test')
    link._connected = True
    changed = Mock()
    link.set_connection_callback(changed)
    assert not link.send_control_command(ControlCommand())
    link._transport_failed('late receive error')
    assert not link.send_control_arm() and not link.connected
    changed.assert_called_once_with(False)
    assert '控制发送失败' in link.failure_reason


def test_stale_state_blocks_rearm_until_fresh_report(make_window):
    w, link = start(make_window)
    report(w, 1, 1)
    w._direct.last_state -= 3.
    w._check_direct_link()
    assert not w._set_control_armed(True)
    assert not w._set_depth_control_armed(True)
    link.send_control_arm.assert_called_once()
    report(w, 1, 1)
    assert w._set_control_armed(True)
