#!/usr/bin/env python3
"""Fish_board binary protocol, exclusive UART and single-owner control safety."""
from decimal import Decimal, ROUND_HALF_UP
import math
import os
import threading
import time

LIMITS = {'tail_frequency': (0.0, 4.0), 'tail_amplitude': (0.0, .5),
          'tail_offset': (-1.0, 1.0), 'pec_angle': (500.0, 2500.0)}
CODES = {'tail_amplitude': 0xAA, 'tail_frequency': 0xBB,
         'tail_offset': 0xCC, 'pec_angle': 0xDD}


def validate(command):
    """Validate a complete atomic command before writing any bytes; reject non-finite data."""
    result = {}
    for field, (low, high) in LIMITS.items():
        value = command[field]
        if isinstance(value, bool):
            raise ValueError('Boolean control value')
        value = float(value)
        if not math.isfinite(value):
            raise ValueError('Non-finite '+field)
        result[field] = min(high, max(low, value))
    if result['tail_frequency'] == 0 or result['tail_amplitude'] == 0:
        result['tail_frequency'] = result['tail_amplitude'] = 0.0
    return result


def encode(field, value):
    """Encode exactly cmd+four numeric bytes+FF, matching Fish_board CMD_Handle."""
    scaled = int((Decimal(str(abs(value))) * 10000).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    whole, fraction = divmod(scaled, 10000)
    b1, b2 = divmod(whole, 100)
    if field == 'tail_offset':
        b1 = int(value < 0)
        b2 = whole
    b3, b4 = divmod(fraction, 100)
    return bytes((CODES[field], b1, b2, b3, b4, 0xFF))


class SerialTransport:
    """Open one Linux UART exclusively on explicit arm, never write during construction."""

    def __init__(self, path, byte_delay=.0001):
        """Keep lazy-open settings and no hardware side effects at boot."""
        self.path, self.byte_delay = path, byte_delay
        self.fd = None

    def open(self):
        """Claim flock/TIOCEXCL and configure raw 115200 8N1 without sending bytes."""
        if self.fd is not None:
            return
        import fcntl
        import termios
        import tty
        fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(fd, termios.TIOCEXCL)
            tty.setraw(fd)
            attrs = termios.tcgetattr(fd)
            attrs[2] = termios.CS8 | termios.CLOCAL | termios.CREAD
            attrs[4] = attrs[5] = termios.B115200
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            self.fd = fd
        except Exception:
            os.close(fd)
            raise

    def write(self, data):
        """Bound each write, retain inter-byte spacing and reject short/failed writes."""
        import select
        if self.fd is None:
            raise OSError('UART not open')
        for byte in data:
            if not select.select([], [self.fd], [], .2)[1]:
                raise OSError('UART write timeout')
            if os.write(self.fd, bytes((byte,))) != 1:
                raise OSError('Short UART write')
            if self.byte_delay:
                time.sleep(self.byte_delay)

    def close(self):
        """Release exclusive device after stopping, without issuing reset/motion commands."""
        if self.fd is not None:
            import fcntl
            import termios
            try:
                fcntl.ioctl(self.fd, termios.TIOCNXCL)
            finally:
                os.close(self.fd)
                self.fd = None


class ControlLink:
    """Serialize all writes and enforce explicit arming, ownership and heartbeat safety."""

    def __init__(self, transport, clock=time.monotonic, timeout=2.0):
        """Start unarmed and unwritten; no automatic PWM centering on service startup."""
        self.transport, self.clock, self.timeout = transport, clock, timeout
        self.lock = threading.RLock()
        self.owner, self.armed, self.last_ping = None, False, 0.0
        self.applied = {}
        self.sequence, self.frames = 0, 0
        self.error, self.reason = '', 'waiting_for_arm'

    def snapshot(self):
        """Report UART software state, not fabricated STM32/PWM acknowledgements."""
        with self.lock:
            return dict(control_available=not bool(self.error), control_armed=self.armed,
                        control_protocol='fish_board_binary_v1', serial_port=self.transport.path,
                        serial_open=self.transport.fd is not None, control_error=self.error,
                        control_reason=self.reason, command_sequence=self.sequence,
                        uart_frames_written=self.frames, applied_command=dict(self.applied),
                        actuator_feedback_available=False)

    def _write(self, field, value):
        """Write a complete binary frame while the caller holds the link mutex."""
        self.transport.write(encode(field, value))
        self.frames += 1

    def _stop(self, reason):
        """Immediately zero amplitude/frequency only; never unexpectedly recenter chest."""
        self.armed = False
        self.reason = reason
        if self.transport.fd is not None:
            try:
                self._write('tail_amplitude', 0)
                self._write('tail_frequency', 0)
                self.applied.update(tail_amplitude=0.0, tail_frequency=0.0)
            except OSError as error:
                self.error = str(error)
                self.transport.close()

    def handle(self, peer, command):
        """Process one request; latest values are applied synchronously, never queued."""
        with self.lock:
            kind = command.get('type')
            try:
                if kind == 'ping':
                    if peer == self.owner:
                        self.last_ping = self.clock()
                    return None
                if kind == 'control_arm':
                    if self.owner not in (None, peer):
                        raise ValueError('Control owned by another client')
                    self.transport.open()
                    if not self.armed:
                        self.applied = {}
                    self.owner, self.armed = peer, True
                    self.last_ping = self.clock()
                    self.error, self.reason = '', 'armed'
                    return self._reply('control_armed')
                if kind in ('stop', 'emergency_stop'):
                    # Any connected client may stop; only explicit arm resumes.
                    self._stop(kind)
                    return self._reply('control_stopped')
                if kind != 'control':
                    raise ValueError('Unsupported request: '+str(kind))
                if not self.armed or peer != self.owner:
                    raise ValueError('Explicit control_arm required')
                if self.clock()-self.last_ping > self.timeout:
                    self._stop('heartbeat_timeout')
                    raise ValueError('Heartbeat expired; re-arm required')
                values = validate(command)
                # Stop amplitude first; when starting, configure center/frequency before amplitude.
                order = (('tail_amplitude','tail_frequency','tail_offset','pec_angle')
                         if values['tail_amplitude'] == 0 else
                         ('tail_offset','pec_angle','tail_frequency','tail_amplitude'))
                for field in order:
                    if values[field] != self.applied.get(field):
                        self._write(field, values[field])
                self.applied = values
                self.sequence += 1
                return self._reply('control_applied')
            except (KeyError, ValueError, TypeError, OverflowError) as error:
                if kind == 'control' and peer == self.owner:
                    self._stop('invalid_command')
                return self._reply('control_rejected', str(error))
            except OSError as error:
                self.error = str(error)
                self._stop('serial_error')
                return self._reply('control_rejected', str(error))

    def _reply(self, event, message=''):
        """Return a state envelope consumed by the existing UI state callback."""
        return dict(self.snapshot(), type='state', event=event, message=message)

    def disconnect(self, peer):
        """Stop only when the controlling connection disconnects, not a passive observer."""
        with self.lock:
            if peer == self.owner:
                self._stop('client_disconnected')
                self.owner = None

    def watchdog(self):
        """Latch a stop independently of TCP receive when the owner's pings cease."""
        with self.lock:
            if self.armed and self.clock()-self.last_ping > self.timeout:
                self._stop('heartbeat_timeout')

    def shutdown(self):
        """Best-effort stop on normal ROS shutdown, then close the UART."""
        with self.lock:
            self._stop('service_shutdown')
            self.transport.close()
