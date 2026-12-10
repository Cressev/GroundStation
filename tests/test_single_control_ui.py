"""Single-fish arm handshake and rejected-link feedback, without network or actuators."""
from unittest.mock import Mock
from test_last_connection import windows


def test_arm_precedes_first_control_and_is_idempotent(windows):
    """A single UI enable requests explicit arm before sending even its initial stop."""
    make,_,_ = windows
    window = make('single')
    events = []
    comm = Mock(connected=True)
    comm.send_control_arm.side_effect = lambda: events.append('arm') or True
    comm.send_control_command.side_effect = lambda command: events.append('control') or True
    window.communication = comm;window._fish_connection_state = 'connected'
    assert window._set_control_armed(True)
    assert events[:2] == ['arm','control']
    count = len(events)
    window._set_control_armed(True)
    assert len(events) == count
    window._set_control_armed(False)
    comm.send_control_stop.assert_called_once()


def test_failed_arm_does_not_activate_keyboard(windows):
    """Failed transport handshakes must leave the control UI disabled."""
    make,_,_ = windows;window = make('single')
    comm = Mock(connected=True);comm.send_control_arm.return_value = False
    window.communication = comm;window._fish_connection_state = 'connected'
    assert not window._set_control_armed(True)
    assert not window._control_armed and not window.current_controller.active
    comm.send_control_command.assert_not_called()


def test_remote_stop_clears_checkbox_without_sending_new_motion(windows):
    """Ignore pre-arm idle status but honor rejection or confirmed remote safety stop."""
    make,_,_ = windows;window = make('single')
    comm = Mock(connected=True);window.communication = comm
    window._fish_connection_state = 'connected';window._set_control_armed(True)
    base = dict(control_protocol='fish_board_binary_v1',control_armed=False)
    window._handle_board_state(comm,base,0)
    assert window._control_armed  # Initial idle status may already be queued before the arm ACK.
    window._handle_board_state(comm,dict(base,control_armed=True),0)
    comm.send_control_command.reset_mock()
    window._handle_board_state(comm,dict(base,control_reason='heartbeat_timeout'),0)
    assert not window._control_armed and not window.enable_control_checkbox.isChecked()
    comm.send_control_command.assert_not_called()
