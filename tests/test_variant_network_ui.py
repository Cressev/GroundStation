"""Verify fish-specific controls, sidebar defaults and network freshness offline."""
import time
from unittest.mock import Mock

import pytest
from PyQt5.QtWidgets import QGroupBox, QLabel
from controllers.xbox import XboxInputState
from test_last_connection import windows
from test_ui_state_machine import ensure_app


@pytest.fixture(autouse=True)
def no_hardware(monkeypatch, tmp_path):
    """Never enumerate a real Xbox or overwrite personal keyboard parameters."""
    monkeypatch.setattr('controllers.xbox.XInputBackend', lambda: Mock(
        available=False, poll=Mock(return_value=XboxInputState())))
    monkeypatch.setattr('controllers.base.PARAMS_FILE', str(tmp_path/'keyboard.json'))


@pytest.mark.parametrize('variant', ['single', 'dual'])
def test_variant_controls(windows, variant):
    """Single fish omits dual-only controls, while dual keeps them usable."""
    make, _, _ = windows
    controller = make(variant).controllers['keyboard']
    widget = controller.get_control_widget()
    groups = [group.title() for group in widget.findChildren(QGroupBox)]
    assert ('自动转弯实验' in groups) == (variant == 'dual')
    assert ('tail_phase_diff' in controller._param_inputs) == (variant == 'dual')
    assert ('相位差' in [label.text() for label in widget.findChildren(QLabel)]) == (variant == 'dual')
    controller._param_inputs['slow_frequency'].setValue(1.2)
    old_phase = controller._keyboard_params['tail_phase_diff']
    controller._apply_parameters_from_widget()
    assert controller._keyboard_params['slow_frequency'] == 1.2
    assert controller._keyboard_params['tail_phase_diff'] == old_phase


def test_single_has_no_programmatic_experiment_entry(windows):
    """An omitted experiment cannot be accidentally started through its old slot."""
    make, _, _ = windows
    controller = make('single').controllers['keyboard']
    controller._start_experiment_from_widget()
    assert controller._experiment is None


@pytest.mark.parametrize('legacy', [None, '420,650,280', '420,650,300'])
def test_dual_sidebar_defaults_and_legacy_migration(windows, legacy):
    """Fresh and old default layouts gain room without consuming the whole canvas."""
    make, settings, _ = windows
    if legacy:
        settings.setValue('layout/main_splitter/dual', legacy)
    window = make('dual')
    window.resize(1400, 900)
    window.show()
    ensure_app().processEvents()
    assert 345 <= window.main_splitter.sizes()[2] <= 365
    assert window.main_splitter.sizes()[1] >= 420
    window._restore_splitter_sizes()
    assert 345 <= window.main_splitter.sizes()[2] <= 365


def test_migration_does_not_repeat_after_manual_resize(windows):
    """A new explicit 300px choice survives even though it matched an old default."""
    make, _, _ = windows
    first = make('dual')
    first.resize(1400, 900)
    first.show()
    ensure_app().processEvents()
    first.main_splitter.setSizes([420, 650, 300])
    expected = first.main_splitter.sizes()[2]
    first.close()
    second = make('dual')
    second.resize(1400, 900)
    second.show()
    ensure_app().processEvents()
    assert abs(second.main_splitter.sizes()[2]-expected) <= 2


@pytest.mark.parametrize('variant', ['single', 'dual'])
def test_network_label_fresh_stale_wired_and_disconnected(windows, variant):
    """Synthetic feedback never becomes a fabricated live strength after expiry."""
    make, _, _ = windows
    window = make(variant)
    comm = Mock()
    window.communication = comm
    window._fish_connection_state = 'connected'
    now = time.monotonic()
    window._handle_board_state(comm, {'network': dict(
        kind='wifi', interface='wlan0', rssi_dbm=-58, age_s=0)}, now)
    window._refresh_telemetry_label()
    assert '-58 dBm' in window.network_label.text()
    window._last_network_received_at -= 4
    window._refresh_telemetry_label()
    assert '过期' in window.network_label.text()
    assert '-58' not in window.network_label.text()
    window._handle_board_state(comm, {'network': dict(
        kind='wired', interface='eth0', rssi_dbm=None, age_s=0)}, time.monotonic())
    window._refresh_telemetry_label()
    assert '有线' in window.network_label.text()
    window._fish_connection_state = 'disconnected'
    window._refresh_telemetry_label()
    assert '未连接' in window.network_label.text()
    assert 'wlan0' not in window.network_label.toolTip()
    assert comm.mock_calls == []


@pytest.mark.parametrize('network', [None, {}, {'kind': 'wifi', 'rssi_dbm': 0},
    {'kind': 'wifi', 'rssi_dbm': float('nan')},
    {'kind': 'wifi', 'rssi_dbm': -40, 'age_s': 9}])
def test_invalid_or_old_network_is_not_live(windows, network):
    """Old servers, invalid driver numbers and stale caches never show good bars."""
    make, _, _ = windows
    window = make()
    comm = Mock()
    window.communication = comm
    window._fish_connection_state = 'connected'
    window._handle_board_state(comm, {'network': network}, time.monotonic())
    window._refresh_telemetry_label()
    assert 'dBm' not in window.network_label.text()


def test_old_connection_cannot_replace_network_state(windows):
    """Late state from an obsolete socket is ignored like all other telemetry."""
    make, _, _ = windows
    window = make()
    window.communication = Mock()
    window._fish_connection_state = 'connected'
    window._handle_board_state(Mock(), {'network': dict(kind='wifi', rssi_dbm=-35)}, time.monotonic())
    window._refresh_telemetry_label()
    assert '-35' not in window.network_label.text()
