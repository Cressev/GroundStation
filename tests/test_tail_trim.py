"""不连接实鱼，验证两路标定、传输和各模式共享。"""
import json
import time
from unittest.mock import Mock
from test_parameter_save import make_window, shortcut
from test_last_connection import windows
from communication.socket_client import SocketCommunication
from communication.base import ControlCommand
from controllers.xbox import XboxInputState


def setup_trim(make_window, values=None):
    w = make_window('dual2')
    link = w.communication
    link.send_tail_trim = Mock(return_value=True)
    panel = w.tail_trim
    w._handle_board_state(link, {'tail_trim': values}, time.monotonic())
    assert not panel.buttons[0].isEnabled()
    assert w._set_control_armed(True)
    assert all(btn.isEnabled() for btn in panel.buttons)
    link.commands.clear()
    return w, link, panel


def ack(w, link):
    values, req = link.send_tail_trim.call_args.args
    w._handle_board_state(link, dict(type='tail_trim_ack', ok=True, values=values,
                                     request_id=req), time.monotonic())


def test_trim_round_trip_and_modes(make_window):
    w, link, panel = setup_trim(make_window)
    bias = w.current_controller.get_base_bias()
    assert panel.baseline == [bias, bias]
    assert 'base_bias' not in w.current_controller._param_inputs
    assert panel.spins[0].parentWidget().title() == '开环控制参数'
    panel.spins[0].setValue(-.047)
    panel.spins[1].setValue(.032)
    w._handle_board_state(link, {'tail_trim': None}, time.monotonic())
    shortcut(panel.spins[1])
    link.send_tail_trim.assert_not_called()
    panel.buttons[0].click()
    link.send_tail_trim.assert_called_once()
    assert link.send_tail_trim.call_args.args[0] == [-.047, bias]
    assert not link.commands and not panel.buttons[1].isEnabled()
    ack(w, link)
    assert panel.spins[1].value() == .032
    assert '已保存' in w.status_bar.currentMessage()
    assert len(link.commands) == 1
    assert link.commands[-1].tail_frequency == link.commands[-1].tail_amplitude == 0
    assert link.commands[-1].tail_turn == 0.
    panel.buttons[1].click()
    ack(w, link)
    assert panel.confirmed == [-.047, .032]
    assert '尾2偏置' in w.info_text.toPlainText()
    k = w.current_controller
    k.handle_key_press('w')
    k._update_control()
    assert link.commands[-1].tail_turn == 0 and link.commands[-1].tail_amplitude > 0
    panel.buttons[0].click()
    assert link.send_tail_trim.call_count == 2
    k.stop_motion()
    w._set_control_armed(False)
    w.controllers['xbox']._backend.poll.return_value = XboxInputState(connected=True)
    for kind in ['xbox','autonomous','keyboard']:
        w._switch_controller(kind)
        assert panel.confirmed == [-.047,.032]
        assert w._set_control_armed(True)
        assert panel.buttons[0].isEnabled() == (kind == 'keyboard')
        control = ControlCommand(1., .1, w.current_controller.get_base_bias()+.1)
        w.axis_coordinator.receive_heading(kind, control)
        assert abs(link.commands[-1].tail_turn-.1) < 1e-7
        w._set_control_armed(False)
        assert link.commands[-1].tail_turn == 0.


def test_trim_legacy_and_readback(make_window):
    single = make_window('single')
    assert not hasattr(single, 'tail_trim') and 'base_bias' in single.current_controller._param_inputs
    w = make_window('dual2')
    panel, link = w.tail_trim, w.communication
    w._handle_board_state(link, {}, time.monotonic())
    assert all(not btn.isEnabled() for btn in panel.buttons)
    w._handle_board_state(link, {'tail_trim': [-.1,.25]}, time.monotonic())
    assert panel.baseline == [-.1,.25]
    panel.spins[0].setValue(.03)
    w._handle_board_state(link, {'tail_trim': [-.1,.25]}, time.monotonic())
    w._handle_board_state(object(), {'tail_trim': [.2,.25]}, time.monotonic())
    assert [spin.value() for spin in panel.spins] == [.03,.25]


def test_trim_rejected_no_motion(make_window):
    w, link, panel = setup_trim(make_window, [.03,.02])
    assert 'base=' not in w.controllers['keyboard']._param_label.text()
    panel.spins[0].setValue(.04)
    panel.buttons[0].click()
    assert not w._set_depth_control_armed(True)
    panel.acknowledge(link, dict(ok=True, values=[.04,.02], request_id='stale'))
    assert panel.pending and not panel.buttons[0].isEnabled()
    panel.acknowledge(link, dict(ok=False, error='拒绝', request_id=panel.pending[0]))
    assert panel.confirmed == [.03,.02] and not link.commands
    panel.buttons[0].click()
    assert w.enable_control_checkbox.isEnabled()
    w.all_stop_button.click()
    link.commands.clear()
    ack(w, link)
    assert not link.commands and not w._control_armed
    assert not panel.buttons[1].isEnabled()


def test_trim_depth_lock_and_disconnect(make_window):
    w, link, panel = setup_trim(make_window, [.01,.02])
    w._set_depth_control_armed(True)
    assert not panel.buttons[0].isEnabled()
    w._set_depth_control_armed(False)
    panel.buttons[1].click()
    assert panel.pending
    w._fish_connection_state = 'disconnected'
    w._apply_main_ui_state()
    link.commands.clear()
    ack(w, link)
    assert not link.commands and panel.source is None and not panel.pending


def test_profiles_select_and_isolate(make_window, tmp_path, monkeypatch):
    from ui.fish_variant_dialog import FishVariantDialog
    from ui.connection_store import ConnectionStore
    from PyQt5.QtWidgets import QApplication
    from PyQt5.QtGui import QFont
    path = tmp_path/'connections.json'
    monkeypatch.setattr('ui.connection_store.DEFAULT_PATH', path)
    monkeypatch.setattr('ui.depth_panel.ZERO_PATH', tmp_path/'depth_zero.json')
    old = ConnectionStore(path)
    old.add('双目鱼2-wifi', '192.0.2.2', 9999)
    old.add('双目鱼', '192.0.2.1', 9999)
    before = path.read_bytes()
    windows_by_id = []
    for i, key in enumerate(('dual1','dual2')):
        dialog = FishVariantDialog()
        dialog.dual_profile.setCurrentIndex(i)
        dialog.dual_button.click()
        assert dialog.selected_variant == key
        store = ConnectionStore(variant=key)
        assert len(store.entries) == 1 and store.entries[0]['ip'] == f'192.0.2.{i+1}'
        store.add('new', f'192.0.2.{i+5}', 9980+i)
        w = make_window(key)
        windows_by_id.append(w)
        assert f'双目鱼 {i+1}' in w.windowTitle()
        w._handle_board_state(w.communication, {'type':'state', **({'tail_trim':None} if not i else {})},
                              time.monotonic())
        assert not w._set_control_armed(True)
        assert not w._set_depth_control_armed(True)
        w._handle_board_state(w.communication, {'type':'state', **({'tail_trim':None} if i else {})},
                              time.monotonic())
        assert w._set_control_armed(True)
        assert hasattr(w.communication.commands[-1], 'tail_turn') == bool(i)
        k = w.controllers['keyboard']
        assert ('base_bias' in k._param_inputs) == (i==0)
        if i:
            w.setFont(QFont('Microsoft YaHei', 12))
            QApplication.processEvents()
            for label, spin, button in zip(w.tail_trim.labels, w.tail_trim.spins, w.tail_trim.buttons):
                assert not label.wordWrap() and label.isVisible()
                assert spin.geometry().right() < button.geometry().left()
                assert spin.geometry().left() == k._param_inputs['slow_frequency'].geometry().left()
        k._param_inputs['slow_frequency'].setValue(1.4 + i)
        k._apply_button.click()
        auto = w.controllers['autonomous']
        auto.get_control_widget()
        auto._inputs['frequency'].setValue(1.2 + i)
        auto._inputs['frequency'].editingFinished.emit()
        w._remember_last_connection(f'192.0.2.{i+5}', 9980+i)
    a,b = windows_by_id
    for mode in ('keyboard','xbox','depth','parallel_depth','autonomous'):
        assert a.controllers[mode]._params_path != b.controllers[mode]._params_path
    assert a.controllers['keyboard']._experiment_path != b.controllers['keyboard']._experiment_path
    assert a.depth_panel.zero_path != b.depth_panel.zero_path
    assert path.read_bytes() == before
    for i,key in enumerate(('dual1','dual2')):
        w = make_window(key)
        assert w.ip_input.text() == f'192.0.2.{i+5}' and w.port_input.text() == str(9980+i)
        assert w.controllers['keyboard']._keyboard_params['slow_frequency'] == 1.4+i
        auto = w.controllers['autonomous']
        auto.get_control_widget()
        assert auto._inputs['frequency'].value() == 1.2+i and auto._run is None
        assert ConnectionStore(variant=key).entries[0]['port'] == 9980+i


def test_driver_match_before_remembering_and_opening_services(make_window):
    w = make_window('dual2')
    w._fish_connection_state = 'connecting'
    w._apply_main_ui_state()
    w._remember_last_connection = Mock()
    w.video_widget.connect_stream = Mock()
    w.depth_panel.set_parent_connection_available = Mock()
    w._finish_fish_connection('192.0.2.2', 9999)
    w._handle_board_state(w.communication, {'type':'state'}, time.monotonic())
    assert '不匹配' in w.connection_status_label.text()
    assert w.restart.blocked() and not w.all_stop_button.isEnabled()
    w._remember_last_connection.assert_not_called()
    w.video_widget.connect_stream.assert_not_called()
    w.depth_panel.set_parent_connection_available.assert_not_called()
    for _ in range(3):
        w._handle_board_state(w.communication, {'type':'state', 'tail_trim':None}, time.monotonic())
    w._remember_last_connection.assert_called_once_with('192.0.2.2', 9999)
    w.video_widget.connect_stream.assert_called_once()
    w.depth_panel.set_parent_connection_available.assert_called_once_with(
        True, host='192.0.2.2', auto_connect=True)
    assert not w.communication.commands


def test_trim_protocol():
    sock = SocketCommunication.__new__(SocketCommunication)
    sock._connected = True
    sock.socket = Mock()
    from threading import Lock
    sock._send_lock = Lock()
    sock._state_callback = Mock()
    sock._parse_sensor_data('{"type":"tail_trim_ack","ok":true}')
    sock._state_callback.assert_called_once_with({'type': 'tail_trim_ack', 'ok': True})
    assert sock.send_tail_trim([-.1,.2], 'req')
    assert json.loads(sock.socket.sendall.call_args.args[0]) == {
        'type':'set_tail_trim','values':[-.1,.2],'request_id':'req'}
    cmd = ControlCommand(1., .2, .053)
    cmd.tail_turn = .1
    assert sock.send_control_command(cmd)
    sent = json.loads(sock.socket.sendall.call_args.args[0])
    assert sent['tail_turn'] == .1 and sent['tail_offset'] == .053
