"""Linux RSSI parsing, nonblocking cache and both board adapters without hardware."""
import ast
import importlib.util
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

SOURCE = Path(__file__).resolve().parents[1]/'catkin_ws_in_fish/single_fish_server/scripts/network_status.py'
spec = importlib.util.spec_from_file_location('network_status_under_test', SOURCE)
network = importlib.util.module_from_spec(spec)
spec.loader.exec_module(network)


@pytest.mark.parametrize('value', [None, 0, 75, True, float('nan'), float('-inf'), -128])
def test_invalid_rssi(value):
    """A driver quality percentage or invalid value is never labeled dBm."""
    assert not network.valid_rssi(value)


def test_proc_uses_level_not_quality():
    """The actual Orange Pi sample has quality 5 but signal -45dBm."""
    text = 'Inter-| sta-| Quality\nwlan0: 0000 5. -45. -89. 0 0\nwlan1: 0000 70. 89. 0.\n'
    assert network.parse_wireless(text) == dict(wlan0=-45., wlan1=None)


def test_snapshots_only_read_cache_and_preserve_sample_age():
    """Twenty-Hz feedback does not resample the driver or make old measurements new."""
    now = [10.]
    reader = Mock(return_value=dict(kind='wifi', interface='wlan0', rssi_dbm=-58))
    cache = network.NetworkLinkMonitor(reader, clock=lambda: now[0], start=False)
    assert cache.snapshot('10.0.0.2')['age_s'] is None
    reader.assert_not_called()
    cache.refresh()
    for _ in range(20):
        assert cache.snapshot('10.0.0.2')['rssi_dbm'] == -58
        cache.refresh()
    assert reader.call_count == 1
    now[0] += 4
    assert cache.snapshot('10.0.0.2')['age_s'] == 4
    cache.close()


def test_cache_is_per_actual_local_ip_and_recovers_from_reader_error():
    """A wired and Wi-Fi client can coexist without confusing default routes."""
    reader = Mock(side_effect=[dict(kind='wired', interface='eth0', rssi_dbm=None), OSError('driver')])
    cache = network.NetworkLinkMonitor(reader, start=False)
    cache.snapshot('192.168.137.2')
    cache.snapshot('10.0.0.2')
    cache.refresh()
    assert cache.snapshot('192.168.137.2')['kind'] == 'wired'
    assert cache.snapshot('10.0.0.2')['kind'] == 'unknown'
    json.dumps(cache.snapshot('10.0.0.2'), allow_nan=False)


def test_no_hardware_changing_commands():
    """Only iw link may execute; no scan, connection reset, ping or UART access."""
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    commands = [[part.value if isinstance(part, ast.Constant) else '<interface>'
                 for part in node.args[0].elts] for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'run']
    assert commands == [['iw', 'dev', '<interface>', 'link']]


@pytest.mark.parametrize('kind', ['wifi', 'wired'])
def test_sample_uses_tcp_interface_and_queries_only_link(monkeypatch, kind):
    """Synthetic sysfs and iw validate selection and RSSI fallback without Linux."""
    monkeypatch.setattr(network, 'interface_for_ip', lambda ip: 'wlan0' if kind == 'wifi' else 'eth0')
    monkeypatch.setattr(network.Path, 'exists', lambda path: path.as_posix().endswith('/device') or
        (kind == 'wifi' and path.as_posix().endswith('/wireless')))
    monkeypatch.setattr(network.Path, 'read_text', lambda path:
        'wlan0: 0000 5. -45. -89.' if path.as_posix().endswith('/net/wireless') else '1')
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout='signal: -44 dBm'))
    monkeypatch.setattr(network.subprocess, 'run', run)
    result = network.sample_link('10.0.0.2')
    assert result['kind'] == kind
    if kind == 'wifi':
        assert result['rssi_dbm'] == -44
        assert run.call_args.args[0] == ['iw', 'dev', 'wlan0', 'link']
        assert run.call_args.kwargs['timeout'] == .4
    else:
        run.assert_not_called()


def test_wireless_query_failure_keeps_valid_proc_level(monkeypatch):
    """Unavailable iw is not a reason to invent a percentage or discard valid WEXT."""
    monkeypatch.setattr(network, 'interface_for_ip', lambda ip: 'wlan0')
    monkeypatch.setattr(network.Path, 'exists', lambda path: True)
    monkeypatch.setattr(network.Path, 'read_text', lambda path: 'wlan0: 0000 5. -45. -89.')
    monkeypatch.setattr(network.subprocess, 'run', Mock(side_effect=OSError('no iw')))
    assert network.sample_link('10.0.0.2')['rssi_dbm'] == -45


def test_single_adapter_passes_actual_socket_ip(monkeypatch):
    """The single state packet calls only the cache, never the driver."""
    monkeypatch.setitem(sys.modules, 'rospy', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'network_status', network)
    monkeypatch.syspath_prepend(str(SOURCE.parent))
    source = SOURCE.with_name('single_status_server.py')
    spec = importlib.util.spec_from_file_location('single_network_test', source)
    node = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(node)
    cache = Mock()
    cache.snapshot.return_value = dict(kind='wifi', rssi_dbm=-44, age_s=0)
    packet = node.StatusState(network=cache).packet('10.0.0.2')
    assert packet['network']['rssi_dbm'] == -44
    cache.snapshot.assert_called_once_with('10.0.0.2')


def test_dual_adapter_adds_network_to_state_only():
    """Production dual sender enriches per socket, leaving actuator telemetry unchanged."""
    source = Path(__file__).resolve().parents[1]/'board_support/pico_control/gs_bridge_node.py'
    tree = ast.parse(source.read_text(encoding='utf-8-sig'))
    function = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                    and node.name == '_send_feedback')
    env = dict(json=json)
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), env)
    client = Mock()
    client.getsockname.return_value = ('10.0.0.2', 9999)
    monitor = Mock()
    monitor.snapshot.return_value = dict(kind='wifi', rssi_dbm=-44, age_s=0)
    sender = Mock()
    bridge = SimpleNamespace(_tcp_clients=[(client, sender)], _tcp_clients_lock=threading.Lock(),
        _network_monitor=monitor)
    state = dict(type='state', last_command=None)
    env['_send_feedback'](bridge, state)
    assert sender.offer.call_args.args[1]['network']['rssi_dbm'] == -44
    client.sendall.assert_not_called()
    assert 'network' not in state
    monitor.snapshot.assert_called_once_with('10.0.0.2')
    env['_send_feedback'](bridge, dict(type='imu', pitch=1))
    assert monitor.snapshot.call_count == 1


def test_delivered_network_modules_are_identical():
    """ROS1 and ROS2 receive the same parser and freshness contract."""
    mirror = Path(__file__).resolve().parents[1]/'board_support/pico_control/network_status.py'
    assert mirror.read_bytes() == SOURCE.read_bytes()
