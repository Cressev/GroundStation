"""模拟 SSH 和套接字，绝不重启真实设备。"""
from unittest.mock import Mock, patch
import time

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from test_last_connection import windows
from test_ui_state_machine import FakeCommunication
from board_support import restart_fish as agent
from ui.restart import ssh_args


@pytest.fixture
def ready(windows):
    def make(variant='dual'):
        w = windows[0](variant)
        w.show()
        source = FakeCommunication()
        source.socket = Mock()
        source.socket.getpeername.return_value = ('192.0.2.7', 9999)
        source.socket.getsockname.return_value = ('192.0.2.9', 40100)
        w.communication = source
        w._fish_connection_state = 'connected'
        w._apply_main_ui_state()
        w._handle_board_state(source, dict(depth_control={'enabled': False},
            last_command=None, control_armed=False), time.monotonic())
        QApplication.processEvents()
        w.restart.run = Mock()
        return w
    return make


@pytest.mark.parametrize('variant', ['dual','single'])
def test_layout_and_guards(ready, variant):
    w = ready(variant)
    r = w.restart
    assert r.button.isEnabled()
    assert r.button.geometry().right() < w.connection_button.geometry().left()
    assert r.button.geometry().top() == w.connection_button.geometry().top()
    w.enable_control_checkbox.setChecked(True)
    assert not r.button.isEnabled()
    w.enable_control_checkbox.setChecked(False)
    camera = w.top_camera_widget if variant == 'dual' else w.video_widget.fish_camera_widget
    camera.recording = True
    r.refresh()
    assert not r.button.isEnabled()
    camera.recording = False
    if variant == 'dual':
        w.video_widget.recording = True
        r.refresh()
        assert not r.button.isEnabled()
        w.video_widget.recording = False
        w.depth_enable_checkbox.setChecked(True)
        assert not r.button.isEnabled()
        w.depth_enable_checkbox.setChecked(False)
    w._handle_board_state(w.communication, dict(control_armed=True,
        depth_control={'enabled': True}), time.monotonic())
    assert not r.button.isEnabled()
    w._handle_connection_changed(w.communication, False)
    assert not r.button.isEnabled()
    r.run.assert_not_called()


def test_confirmation_rechecks_original_connection(ready):
    w = ready()
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.No):
        w.restart.request('board')
    def change(*args):
        w.communication = FakeCommunication()
        return QMessageBox.Yes
    with patch.object(QMessageBox, 'question', side_effect=change):
        w.restart.request('service')
    w.restart.run.assert_not_called()


@pytest.mark.parametrize('mode', ['service', 'board'])
def test_reconnect_requires_new_identity_and_does_not_rearm(ready, mode):
    w = ready()
    r = w.restart
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
        r.request(mode)
        r.request(mode)
    assert r.run.call_count == 1
    r.result('boot1:876:130', '')
    assert r.run.call_count == 2
    r.result('boot1:876:130', '')
    assert w.communication is None and not r.button.isEnabled()
    with patch.object(w, '_connect_to_fish') as connect:
        r.result('boot1:876:130', '')
        if mode == 'board':
            r.result('boot1:998:300', '')
        connect.assert_not_called()
        r.result('boot2:999:130' if mode == 'board' else 'boot1:999:140', '')
        connect.assert_called_once()
    assert w.ip_input.text() == '192.0.2.7'
    assert not w._control_armed and not w.axis_coordinator.depth_enabled
    assert not r.busy


def test_ssh_failure_no_disconnect_or_resend(ready):
    w = ready()
    r = w.restart
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
        r.request('board')
    r.result('', 'SSH 认证失败')
    assert w.communication.connected and not r.busy and r.run.call_count == 1
    assert '认证失败' in w.info_text.toPlainText()


@pytest.mark.parametrize('cancel', [True, False])
def test_cancel_or_timeout_never_resubmits(ready, cancel):
    w = ready()
    r = w.restart
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
        r.request('board')
    r.result('boot1:10:100', '')
    r.result('', 'SSH channel closed')
    r.probe()
    assert [call.args[0] for call in r.run.call_args_list] == ['check', 'board', 'probe']
    if cancel:
        r.cancel.click()
    else:
        r.deadline = 0
        r.result('', 'SSH timeout')
    r.result('boot2:11:110', '')
    assert not r.busy and not r.poll.isActive() and w.communication is None
    assert w.connection_button.isEnabled()


def test_peer_guard():
    rows = ('0 0 192.0.2.7:9999 192.0.2.9:40100 users:pid=876,fd=1\n'
            '0 0 192.0.2.7:9999 192.0.2.9:40102 users:pid=876,fd=2\n')
    peers = ['192.0.2.9:40100', '192.0.2.9:40102']
    with patch.object(agent.subprocess, 'check_output', return_value=rows):
        agent.check_clients(876, peers)
        with pytest.raises(RuntimeError):
            agent.check_clients(876, peers[:1])
        with pytest.raises(RuntimeError):
            agent.check_clients(876, ['192.0.2.9:40101'])


def test_management_arguments_and_identity():
    with pytest.raises(ValueError):
        ssh_args('192.0.2.7;exit', 'dual', 'check')
    with pytest.raises(ValueError):
        ssh_args('192.0.2.7', 'dual', 'board', identity='not-confirmed')
    with patch.object(agent, 'listener', return_value=(10, 'new:10:100')):
        with pytest.raises(RuntimeError):
            agent.execute('dual', 'service', ['old:10:100'])
    for variant, user in [('single', 'orangepi'), ('dual', 'root')]:
        args = ssh_args('192.0.2.7', variant, 'probe')
        assert user+'@192.0.2.7' in args and 'StrictHostKeyChecking=yes' in args


@pytest.mark.parametrize('variant', ['single','dual'])
def test_restart_dispatch_is_scoped_and_detached(variant, tmp_path):
    with patch.object(agent, 'listener', return_value=(500, 'id')), \
            patch.object(agent, 'check_clients'), \
            patch.object(agent, 'service_plan', return_value=(
                400, 2, ['simulated-launch'], None, str(tmp_path), tmp_path/'out.log')), \
            patch.object(agent.os, 'kill') as stop, patch.object(agent.subprocess, 'Popen') as start, \
            patch.object(agent.subprocess, 'run') as reboot, \
            patch.object(agent.os, 'geteuid', create=True, return_value=0 if variant == 'dual' else 1000), \
            patch.object(agent.Path, 'exists', return_value=False):
        assert agent.execute(variant, 'check', ['peer']) == 'id'
        assert not stop.called and not start.called and not reboot.called
        agent.execute(variant, 'service', ['id','peer'])
        stop.assert_called_once_with(400, 2)
        assert start.call_count == 1 and start.call_args.kwargs['start_new_session']
        agent.execute(variant, 'board', ['id','peer'])
        assert reboot.call_count == 1
        assert reboot.call_args.args[0] == (['/sbin/reboot'] if variant == 'dual' else
                                             ['sudo', '-n', '/sbin/reboot'])
