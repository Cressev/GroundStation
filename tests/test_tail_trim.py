"""不连接实鱼，验证两路标定、传输和各模式共享。"""
import json
import time
from unittest.mock import Mock
from test_parameter_save import make_window, shortcut
from test_last_connection import windows
from communication.socket_client import SocketCommunication
from communication.base import ControlCommand
from controllers.xbox import XboxInputState


def test_trim_round_trip_and_modes(make_window):
    w = make_window()
    link = w.communication
    link.send_tail_trim = Mock(return_value=True)
    panel = w.tail_trim
    assert panel.isHidden()
    w._handle_board_state(link, {'tail_trim': None}, time.monotonic())
    assert not panel.isHidden() and panel.isEnabled()
    assert panel.values() == [w.current_controller.get_base_bias()] * 2
    panel.front.setValue(-.047)
    panel.rear.setValue(.032)
    w._handle_board_state(link, {'tail_trim': None}, time.monotonic())
    assert panel.values() == [-.047, .032]
    shortcut(panel.rear)
    link.send_tail_trim.assert_called_once()
    values, req = link.send_tail_trim.call_args.args
    assert values == [-.047, .032] and not link.commands
    assert not panel.isEnabled()
    w._handle_board_state(link, dict(type='tail_trim_ack', ok=True, values=values,
                                     request_id=req), time.monotonic())
    assert '已保存' in w.status_bar.currentMessage()
    assert '尾 2' in w.info_text.toPlainText()
    w.controllers['xbox']._backend.poll.return_value = XboxInputState(connected=True)
    for kind in ['keyboard','xbox','autonomous','keyboard']:
        w._switch_controller(kind)
        assert w.tail_trim.values() == values
        assert w.current_controller.legacy_bias_widgets[1].isHidden()
        assert w._set_control_armed(True)
        assert not panel.isEnabled()
        control = ControlCommand(1., .1, w.current_controller.get_base_bias()+.1)
        w.axis_coordinator.receive_heading(kind, control)
        assert abs(link.commands[-1].tail_turn-.1) < 1e-7
        w._set_control_armed(False)
        assert link.commands[-1].tail_turn == 0.
    w._fish_connection_state = 'disconnected'
    w._apply_main_ui_state()
    assert panel.isHidden() and not panel.isEnabled()
    assert not w.current_controller.legacy_bias_widgets[1].isHidden()


def test_trim_legacy_and_readback(make_window):
    assert not hasattr(make_window('single'), 'tail_trim')
    w = make_window()
    link = w.communication
    w._handle_board_state(link, {}, time.monotonic())
    assert w.tail_trim.isHidden()
    w._handle_board_state(link, {'tail_trim': [-.1,.25]}, time.monotonic())
    assert w.tail_trim.values() == [-.1,.25]
    w.tail_trim.front.setValue(.03)
    w._handle_board_state(link, {'tail_trim': [-.1,.25]}, time.monotonic())
    assert w.tail_trim.values() == [.03,.25]
    w._handle_board_state(object(), {'tail_trim': [.2,.25]}, time.monotonic())
    assert w.tail_trim.values() == [.03,.25]


def test_trim_rejected_no_motion(make_window):
    w = make_window()
    link = w.communication
    link.send_tail_trim = Mock(return_value=True)
    panel = w.tail_trim
    w._handle_board_state(link, {'tail_trim': [.03, .02]}, time.monotonic())
    assert 'base=' not in w.controllers['keyboard']._param_label.text()
    panel.front.setValue(.04)
    assert '未保存' in panel.status.text()
    panel.button.click()
    assert not w._set_control_armed(True)
    assert not w._set_depth_control_armed(True)
    panel.acknowledge(link, dict(ok=True, values=panel.values(), request_id='stale'))
    assert panel.pending and not panel.isEnabled()
    panel.acknowledge(link, dict(ok=False, error='拒绝', request_id=panel.pending))
    assert panel.isEnabled() and panel.confirmed == [.03, .02]
    assert not link.commands
    w.axis_coordinator.depth_enabled = True
    w._sync_tail_trim()
    assert not panel.isEnabled()
    w.axis_coordinator.depth_enabled = False


def test_preview_only_clicked_tail(make_window):
    w = make_window()
    panel, link = w.tail_trim, w.communication
    link.preview_tail_trim = Mock(return_value=True)
    link.send_tail_trim = Mock(return_value=True)
    link.send_emergency_stop = Mock(return_value=True)
    state = {'tail_trim': [-.1,.25]}
    w._handle_board_state(link, state, time.monotonic())
    assert not any(btn.isEnabled() for btn in panel.preview_buttons)
    for joint, angle in [(1, -.047), (2, .032)]:
        w._handle_board_state(link, dict(state, tail_preview_token='old'), time.monotonic())
        (panel.front, panel.rear)[joint-1].setValue(angle)
        w._handle_board_state(link, dict(state, tail_preview_token='new'), time.monotonic())
        panel.preview_buttons[joint-1].click()
        link.preview_tail_trim.assert_called_with(joint, angle, 'new', panel.pending)
        panel.button.click()
        assert not w._set_control_armed(True)
        assert not w._set_depth_control_armed(True)
        ack = dict(type='tail_preview_ack', ok=True, request_id=panel.pending,
                   joint=joint, value=angle)
        w._handle_board_state(link, ack, time.monotonic())
        assert panel.cooldown.isActive() and not panel.isEnabled()
        assert panel.confirmed == state['tail_trim']
        if joint == 2:
            w.all_stop_button.click()
            link.send_emergency_stop.assert_called_once()
        panel.cooldown.stop()
        panel._finish_preview()
        assert panel.isEnabled() and not panel.pending
    link.send_tail_trim.assert_not_called()
    assert not link.commands and link.preview_tail_trim.call_count == 2


def test_trim_protocol():
    sock = SocketCommunication.__new__(SocketCommunication)
    sock._connected = True
    sock.socket = Mock()
    from threading import Lock
    sock._send_lock = Lock()
    sock._state_callback = Mock()
    sock._parse_sensor_data('{"type":"tail_trim_ack","ok":true}')
    sock._state_callback.assert_called_once_with({'type': 'tail_trim_ack', 'ok': True})
    assert sock.preview_tail_trim(2, .15, 'token', 'p')
    assert json.loads(sock.socket.sendall.call_args.args[0]) == {
        'type':'preview_tail_trim','joint':2,'value':.15,'token':'token','request_id':'p'}
    sock._parse_sensor_data('{"type":"tail_preview_ack","ok":true}')
    sock._state_callback.assert_called_with({'type': 'tail_preview_ack', 'ok': True})
    assert sock.send_tail_trim([-.1,.2], 'req')
    assert json.loads(sock.socket.sendall.call_args.args[0]) == {
        'type':'set_tail_trim','values':[-.1,.2],'request_id':'req'}
    cmd = ControlCommand(1., .2, .053)
    cmd.tail_turn = .1
    assert sock.send_control_command(cmd)
    sent = json.loads(sock.socket.sendall.call_args.args[0])
    assert sent['tail_turn'] == .1 and sent['tail_offset'] == .053
