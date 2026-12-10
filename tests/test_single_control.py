"""Binary protocol and fail-safe tests without opening any physical UART."""
import importlib.util
from pathlib import Path
import threading
import pytest

SOURCE = Path(__file__).resolve().parents[1]/'catkin_ws_in_fish/single_fish_server/scripts/single_control.py'
SPEC = importlib.util.spec_from_file_location('single_control_test', SOURCE)
NODE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NODE)


class MemoryUART:
    """Exclusive-open surrogate recording exact binary frames in memory."""

    def __init__(self):
        """Start unopened with no bytes written."""
        self.path, self.fd, self.data = 'memory-only', None, []

    def open(self):
        """Simulate the exclusive file descriptor only, without hardware."""
        self.fd = 42

    def write(self, data):
        """Record one frame, enforcing complete writes."""
        assert self.fd is not None
        self.data.append(data)

    def close(self):
        """Simulate closing the descriptor."""
        self.fd = None


def command(**updates):
    """Return a complete realistic GUI command with optional test overrides."""
    return dict(type='control', tail_frequency=1.5, tail_amplitude=.25,
                tail_offset=-.25, pec_angle=1500, **updates)


@pytest.mark.parametrize('field,value,expected', [
    ('tail_amplitude',.25,'aa00001900ff'), ('tail_frequency',1.5,'bb00013200ff'),
    ('tail_offset',-.25,'cc01001900ff'), ('tail_offset',.35,'cc00002300ff'),
    ('pec_angle',1500,'dd0f000000ff'), ('pec_angle',500,'dd05000000ff'),
    ('pec_angle',2500,'dd19000000ff')])
def test_golden_frames(field, value, expected):
    """Compare byte-for-byte against Fish_board's decimal-pair parser contract."""
    assert NODE.encode(field,value).hex() == expected


def test_arm_no_boot_write_and_dedup():
    """Boot and arm do not write PWM, changed commands do; duplicates do not queue."""
    uart = MemoryUART()
    link = NODE.ControlLink(uart)
    assert link.handle('a',command())['event'] == 'control_rejected'
    assert uart.fd is None and not uart.data
    assert link.handle('a',dict(type='control_arm'))['control_armed']
    assert not uart.data
    assert link.handle('a',command())['event'] == 'control_applied'
    assert len(uart.data) == 4
    link.handle('a',command())
    assert len(uart.data) == 4
    assert link.snapshot()['actuator_feedback_available'] is False


@pytest.mark.parametrize('field',list(NODE.LIMITS))
@pytest.mark.parametrize('invalid',[float('nan'),float('inf'),None,True,'bad'])
def test_invalid_values_stop_without_partial_command(field, invalid):
    """Malformed data latches stop; no partly validated settings reach the UART."""
    uart = MemoryUART();link = NODE.ControlLink(uart)
    link.handle('a',dict(type='control_arm'));link.handle('a',command())
    bad = command();bad[field] = invalid
    reply = link.handle('a',bad)
    assert reply['event'] == 'control_rejected' and not reply['control_armed']
    assert uart.data[-2:] == [bytes.fromhex('aa00000000ff'),bytes.fromhex('bb00000000ff')]


def test_timeout_disconnect_estop_and_other_owner():
    """Lost heartbeat/connection and emergency stop must latch and require new arm."""
    now = [0.0];uart = MemoryUART();link = NODE.ControlLink(uart,clock=lambda:now[0])
    link.handle('a',dict(type='control_arm'));link.handle('a',command())
    assert link.handle('b',dict(type='control_arm'))['event'] == 'control_rejected'
    link.disconnect('b');assert link.armed
    now[0] = 1.5;link.handle('a',dict(type='ping'));now[0] = 3.0
    link.watchdog();assert link.armed
    now[0] = 3.6;link.watchdog();assert not link.armed
    assert link.handle('a',command())['event'] == 'control_rejected'
    link.handle('a',dict(type='control_arm'));link.handle('a',command())
    link.handle('b',dict(type='emergency_stop'));assert not link.armed
    link.handle('a',dict(type='control_arm'));link.handle('a',command());link.disconnect('a')
    assert link.owner is None and not link.armed
    assert all(frame[0] != 0xDD for frame in uart.data[-2:])


def test_limits_and_supported_fields():
    """Clamp to declared single-fish limits; phase/kappa do not generate fake frames."""
    cmd = command();cmd.update(tail_frequency=999,tail_amplitude=999,tail_offset=-99,pec_angle=9999)
    assert NODE.validate(cmd) == dict(tail_frequency=4,tail_amplitude=.5,tail_offset=-1,pec_angle=2500)
    uart = MemoryUART();link = NODE.ControlLink(uart)
    link.handle('a',dict(type='control_arm'));cmd = command();cmd.update(tail_phase_diff=1.57,tail_kappa=.3)
    link.handle('a',cmd)
    assert {frame[0] for frame in uart.data} == {0xAA,0xBB,0xCC,0xDD}


def test_serial_error_latches_and_rearm_recovers():
    """A failed UART write cannot be reported as an applied command."""
    uart = MemoryUART();link = NODE.ControlLink(uart)
    link.handle('a',dict(type='control_arm'))
    normal = uart.write

    def fail(data):
        """Inject an I/O failure without touching a real device."""
        raise OSError('test UART disconnected')

    uart.write = fail
    reply = link.handle('a',command())
    assert reply['event'] == 'control_rejected' and not link.armed and uart.fd is None
    uart.write = normal
    link.handle('a',dict(type='control_arm'));link.handle('a',command())
    assert link.armed and len(uart.data) == 4


def test_concurrent_commands_not_interleaved():
    """Each request keeps its complete frame group under one lock."""
    uart = MemoryUART();link = NODE.ControlLink(uart)
    link.handle('a',dict(type='control_arm'))
    threads = [threading.Thread(target=link.handle,args=('a',command())) for _ in range(12)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert len(uart.data) == 4 and link.sequence == 12
