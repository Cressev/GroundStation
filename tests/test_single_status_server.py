"""Offline safety tests for the read-only Orange Pi endpoint."""
import importlib.util
import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest
import xml.etree.ElementTree as ET


@pytest.fixture
def module(monkeypatch):
    """Load only this node with a temporary ROS stub, without any hardware."""
    monkeypatch.setitem(sys.modules, 'rospy', SimpleNamespace())
    source = Path(__file__).resolve().parents[1] / 'catkin_ws_in_fish/single_fish_server/scripts/single_status_server.py'
    monkeypatch.syspath_prepend(str(source.parent))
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


def test_no_legacy_publishers_or_pyserial(module):
    """No legacy actuator topics or pyserial; UART ownership stays in the dedicated module."""
    tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
    calls = [n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    assert 'Publisher' not in calls
    assert 'Serial' not in calls


def test_non_hi91_packet_does_not_fabricate_angles(module):
    """A 0x92-only composite message must not overwrite attitude with default zeros."""
    state = module.StatusState()
    state.imu_callback(SimpleNamespace(hi91_data=SimpleNamespace(tag=0, eul_r=0, eul_p=0, eul_y=0)))
    assert 'imu' not in state.packet()
    state.imu_callback(SimpleNamespace(hi91_data=SimpleNamespace(tag=0x91, eul_r=10, eul_p=20, eul_y=30)))
    state.imu_callback(SimpleNamespace(hi91_data=SimpleNamespace(tag=0, eul_r=0, eul_p=0, eul_y=0)))
    assert state.packet()['imu']['pitch'] == pytest.approx(0.34906585)


def test_imu_launch_matches_bridge_and_never_starts_servo():
    """Boot entry must enable only the IMU driver and the exact structured topic."""
    root = Path(__file__).resolve().parents[1]/'catkin_ws_in_fish/single_fish_server/launch'
    main = ET.parse(root/'groundstation.launch').getroot()
    assert main.find("arg[@name='enable_imu']").get('default') == 'true'
    imu = ET.parse(root/'imu.launch').getroot()
    assert imu.find("param[@name='imu_topic_costom']").get('value') == '/imu_0x91_package'
    assert [node.get('type') for node in imu.findall('node')] == ['serial_hipnuc_msg']
    assert 'flock' in imu.find('node').get('launch-prefix')
    assert all('servo' not in node.get('type') for node in main.findall('node'))


def test_uart_defaults_match_physical_pin_19():
    """UART3 TX on Orange Pi pin 19 must agree in launch and node fallback."""
    root = Path(__file__).resolve().parents[1]/'catkin_ws_in_fish/single_fish_server'
    launch = ET.parse(root/'launch/groundstation.launch').getroot()
    assert launch.find("arg[@name='serial_port']").get('default') == '/dev/ttyS3'
    tree = ast.parse((root/'scripts/single_status_server.py').read_text(encoding='utf-8'))
    defaults = [call.args[1].value for call in ast.walk(tree)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == 'get_param' and len(call.args) == 2
                and isinstance(call.args[0], ast.Constant)
                and call.args[0].value == '~serial_port']
    assert defaults == ['/dev/ttyS3']


def test_boot_entry_restores_ros_node_execute_permission():
    """Repair only explicit ROS entrypoints before launch, under the singleton lock."""
    root = Path(__file__).resolve().parents[1]/'catkin_ws_in_fish/single_fish_server'
    script = (root/'ref/start_server.sh').read_text(encoding='utf-8')
    expected = ('chmod u+x "$TASK_ROOT/single_fish_server/scripts/single_status_server.py" '
                '"$TASK_ROOT/single_fish_server/scripts/single_camera_stream.py"')
    assert expected in script
    assert script.index('flock -n 9') < script.index(expected)
    assert script.index(expected) < script.index('source /opt/ros/noetic/setup.bash')
    assert 'set -e' in script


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
