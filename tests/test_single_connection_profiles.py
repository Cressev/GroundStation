"""Isolated monocular connection-profile regression; never connect to hardware."""
from unittest.mock import patch
from pathlib import Path
import json
import pytest
from test_last_connection import windows
from ui.connection_store import ConnectionStore


def test_default_profiles_are_variant_specific(tmp_path, monkeypatch):
    """Keep existing dual profiles while giving single fish its own file."""
    dual = tmp_path/'connections.json'
    single = tmp_path/'connections_single.json'
    monkeypatch.setattr('ui.connection_store.DEFAULT_PATH', dual)
    monkeypatch.setattr('ui.connection_store.SINGLE_PATH', single)
    ConnectionStore(variant='dual').add('双目', '10.0.0.2', 9999)
    ConnectionStore(variant='single').add('单目', '10.0.0.3', 8888)
    assert json.loads(dual.read_text(encoding='utf-8'))[0]['ip'] == '10.0.0.2'
    assert ConnectionStore(variant='single').entries[0]['ip'] == '10.0.0.3'
    assert ConnectionStore().entries[0]['ip'] == '10.0.0.2'


def test_single_has_full_profile_ui_and_persists(windows):
    """Save, recreate and delete using the same controls as the dual variant."""
    make, _, profiles = windows
    first = make('single')
    assert first.saved_combo is not None
    first.ip_input.setText('10.213.149.196')
    first.port_input.setText('9999')
    first.remark_input.setText('拉线单目鱼-wmd')
    first.save_conn_button.click()
    second = make('single')
    assert second.saved_combo.currentData()['remark'] == '拉线单目鱼-wmd'
    assert second.remark_input.text() == '拉线单目鱼-wmd'
    assert second.ip_input.text() == '10.213.149.196'
    assert not second._control_armed
    assert second._fish_connection_state == 'disconnected'
    second.del_conn_button.click()
    assert all(e['ip'] != '10.213.149.196' for e in profiles.entries)


@pytest.mark.parametrize('port', ['', 'bad', '0', '65536', '-5'])
def test_invalid_port_does_not_write(windows, port):
    """Invalid edited ports show a warning instead of raising or saving."""
    make, _, profiles = windows
    window = make('single')
    original = Path(profiles.path).read_bytes()
    window.port_input.setText(port)
    with patch('ui.main_window.QMessageBox.warning') as warning:
        window.save_conn_button.click()
    warning.assert_called_once()
    assert Path(profiles.path).read_bytes() == original


def test_single_profile_controls_follow_connection_state(windows):
    """Profiles cannot be switched while connected, and recover idempotently."""
    make, _, _ = windows
    window = make('single')
    controls = (window.saved_combo, window.remark_input, window.save_conn_button,
                window.del_conn_button, window.ip_input, window.port_input)
    for _ in range(2):
        window._fish_connection_state = 'connected'
        window._apply_main_ui_state()
        assert all(not control.isEnabled() for control in controls)
        window._fish_connection_state = 'disconnected'
        window._apply_main_ui_state()
        assert all(control.isEnabled() for control in controls)


def test_last_success_selects_matching_single_remark(windows):
    """Startup restores successful endpoint and its matching remark, not first profile."""
    make, _, profiles = windows
    profiles.add('成功连接', '10.0.0.5', 12345)
    profiles.add('档案首条', '10.0.0.6', 9999)
    make('single')._remember_last_connection('10.0.0.5', 12345)
    restored = make('single')
    assert restored.ip_input.text() == '10.0.0.5'
    assert restored.port_input.text() == '12345'
    assert restored.remark_input.text() == '成功连接'
