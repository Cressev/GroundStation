"""Read-only Linux link sampling; all slow driver queries stay off control threads."""
import math
from pathlib import Path
import re
import socket
import struct
import subprocess
import threading
import time


def valid_rssi(value):
    """Reject missing, nonfinite, positive quality percentages and Boolean values."""
    return (isinstance(value, (float, int)) and not isinstance(value, bool)
            and math.isfinite(value) and -127 <= value < 0)


def parse_wireless(text):
    """Read WEXT signal level, never confuse its link quality with dBm."""
    values = {}
    for line in text.splitlines():
        if ':' not in line:
            continue
        name, fields = line.split(':', 1)
        try:
            level = float(fields.split()[2].rstrip('.'))
            values[name.strip()] = level if valid_rssi(level) else None
        except (ValueError, IndexError):
            continue
    return values


def interface_for_ip(local_ip):
    """Resolve the accepted TCP socket's actual local IPv4 interface, not default route."""
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as query:
        for _, name in socket.if_nameindex():
            try:
                request = struct.pack('256s', name.encode()[:15])
                result = fcntl.ioctl(query.fileno(), 0x8915, request)
                if socket.inet_ntoa(result[20:24]) == local_ip:
                    return name
            except OSError:
                continue
    return None


def sample_link(local_ip):
    """Read the current link only: no scan, ping, reassociation or network mutation."""
    result = dict(kind='unknown', interface=None, rssi_dbm=None)
    try:
        interface = interface_for_ip(local_ip)
        result['interface'] = interface
        if interface is None:
            return result
        node = Path('/sys/class/net')/interface
        try:
            wireless = parse_wireless(Path('/proc/net/wireless').read_text())
        except OSError:
            wireless = {}
        if not (node/'wireless').exists() and interface not in wireless:
            if (node/'device').exists() and (node/'type').read_text().strip() == '1':
                result['kind'] = 'wired'
            return result
        result['kind'] = 'wifi'
        result['rssi_dbm'] = wireless.get(interface)
        try:
            response = subprocess.run(['iw', 'dev', interface, 'link'],
                capture_output=True, text=True, timeout=.4, check=False)
            if response.returncode == 0:
                if 'Not connected' in response.stdout:
                    result['rssi_dbm'] = None
                else:
                    match = re.search(r'signal:\s*(-?\d+(?:\.\d+)?)\s*dBm', response.stdout)
                    level = float(match.group(1)) if match else None
                    if valid_rssi(level):
                        result['rssi_dbm'] = level
        except (OSError, subprocess.TimeoutExpired):
            pass
    except (OSError, ImportError, ValueError):
        pass
    return result


class NetworkLinkMonitor:
    """Cache one sample per second and per local address in a single daemon worker."""

    def __init__(self, reader=sample_link, clock=time.monotonic, interval=1., start=True):
        """Keep sampling isolated from socket writers, ROS callbacks and UART control."""
        self._reader = reader
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._cache = {}
        self._requested = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        if start:
            self._thread = threading.Thread(target=self._run, daemon=True, name='network-link-sampler')
            self._thread.start()

    def snapshot(self, local_ip):
        """Return a cheap copy plus monotonic age; never query a driver in the caller."""
        now = self._clock()
        with self._lock:
            new = local_ip not in self._requested
            self._requested[local_ip] = now
            cached = self._cache.get(local_ip)
        if new:
            self._wake.set()
        if cached is None:
            return dict(kind='unknown', interface=None, rssi_dbm=None, age_s=None)
        data, sampled = cached
        return dict(data, age_s=max(0., now-sampled))

    def refresh(self):
        """Sample requested addresses outside the lock and retire unused clients."""
        now = self._clock()
        with self._lock:
            active = [key for key, seen in self._requested.items() if now-seen <= 5.]
            self._requested = {key: self._requested[key] for key in active}
            self._cache = {key: value for key, value in self._cache.items() if key in self._requested}
        for key in active:
            with self._lock:
                previous = self._cache.get(key)
            if previous and now-previous[1] < self._interval:
                continue
            try:
                sample = dict(self._reader(key))
            except Exception:
                sample = dict(kind='unknown', interface=None, rssi_dbm=None)
            with self._lock:
                self._cache[key] = (sample, self._clock())

    def _run(self):
        """Wake for first connections, then enforce the per-address sample interval."""
        while not self._stop.is_set():
            self._wake.wait(self._interval)
            self._wake.clear()
            if not self._stop.is_set():
                self.refresh()

    def close(self):
        """Stop this worker only; never alter connections, services or control state."""
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=.6)
