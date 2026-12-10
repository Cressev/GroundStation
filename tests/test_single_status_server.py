"""Offline safety tests for the read-only Orange Pi endpoint."""
import importlib.util
import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest


@pytest.fixture
def module(monkeypatch):
    """Load only this node with a temporary ROS stub, without any hardware."""
    monkeypatch.setitem(sys.modules, 'rospy', SimpleNamespace())
    source = Path(__file__).resolve().parents[1] / 'catkin_ws_in_fish/single_fish_server/scripts/single_status_server.py'
    spec = importlib.util.spec_from_file_location('single_status_test', source)
    node = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(node)
    return node


@pytest.mark.parametrize('kind', ['control', 'control_arm', 'emergency_stop', 'stop', 'depth_control'])
def test_all_actuator_requests_rejected(module, kind):
    """No command may silently report an armed or motion-capable service."""
    result = module.command_reply({'type': kind, 'tail_amplitude': 0.5})
    assert result['control_available'] is False
    assert result['control_armed'] is False
    assert result['command_rejected'] == kind


def test_missing_sensor_not_zero(module):
    """An unavailable sensor is omitted, not represented as a measured zero."""
    packet = module.StatusState().packet()
    assert not packet['imu_available']
    assert 'imu' not in packet
    assert 'depth' not in packet
    assert module.command_reply({'type': 'ping'}) is None


def test_imu_conversion_and_staleness(module):
    """Use only fresh actual samples and convert degrees once."""
    state = module.StatusState()
    state.imu_callback(SimpleNamespace(hi91_data=SimpleNamespace(eul_r=0, eul_p=45, eul_y=90)))
    packet = state.packet()
    assert packet['imu']['pitch'] == pytest.approx(0.785398163)
    assert packet['imu_available']
    state.received -= 3
    assert not state.packet()['imu_available']
    assert 'imu' not in state.packet()


def test_no_actuator_api(module):
    """The deployed node cannot publish servo commands or import serial APIs."""
    tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
    calls = [n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    assert 'Publisher' not in calls
    assert 'Serial' not in calls


def test_log_bounds_and_root_guard(tmp_path, monkeypatch):
    """Exercise pruning only under a temporary dedicated service log root."""
    source = Path(__file__).resolve().parents[1] / 'catkin_ws_in_fish/single_fish_server/ref/run_service.py'
    spec = importlib.util.spec_from_file_location('service_runner_test', source)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(runner.Path, 'home', staticmethod(lambda: tmp_path))
    root = tmp_path / 'groundstation_data/logs/ros'
    for index in range(5):
        directory = root / str(index)
        directory.mkdir(parents=True)
        (directory / 'test.log').write_bytes(b'x' * (2*1024*1024+1))
    runner.bound_ros_logs(root)
    assert len(list(root.iterdir())) == 3
    assert all(path.stat().st_size == 0 for path in root.rglob('*.log'))
    with pytest.raises(ValueError):
        runner.bound_ros_logs(tmp_path)
