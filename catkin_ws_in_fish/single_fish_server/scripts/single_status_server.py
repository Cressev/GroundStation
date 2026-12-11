#!/usr/bin/env python3
"""Single-fish ROS endpoint: real IMU and optional Fish_board binary UART control."""
import json
import math
import socket
import socketserver
import threading
import time
import rospy
from single_control import ControlLink, SerialTransport
from network_status import NetworkLinkMonitor


def command_reply(command):
    """Explicitly reject motion rather than silently accepting incompatible control."""
    if command.get('type') == 'ping':
        return None
    return {'type': 'state', 'control_available': False, 'control_armed': False,
            'command_rejected': command.get('type'),
            'message': '单尾串口链路尚未核对；当前只提供相机和只读状态，不执行控制'}


class StatusState:
    """Cache only actual received sensor samples and their monotonic age."""

    def __init__(self, control=None, network=None):
        """Start with no sensor samples, not synthetic zero readings."""
        self.lock = threading.Lock()
        self.imu = None
        self.received = None
        self.sequence = 0
        self.control = control
        self.network = network

    def imu_callback(self, msg):
        """Convert existing HIPNUC Euler degrees to ground station radians."""
        if getattr(msg.hi91_data, 'tag', 0x91) != 0x91:
            return
        values = [math.radians(getattr(msg.hi91_data, key))
                  for key in ('eul_r', 'eul_p', 'eul_y')]
        if not all(math.isfinite(value) for value in values):
            return
        with self.lock:
            self.sequence += 1
            self.received = time.monotonic()
            self.imu = dict(zip(('roll', 'pitch', 'yaw'), values))
            self.imu.update(sample_id=self.sequence, sample_timestamp=time.time())

    def packet(self, local_ip=None):
        """Expose service capability and fresh IMU only; omit absent depth/UWB."""
        result = {'type': 'state', 'timestamp': time.time(),
                  'server': 'single_fish_server', 'control_available': False,
                  'control_armed': False, 'depth_available': False,
                  'uwb_available': False, 'imu_available': False,
                  'message': '只读模式：相机可用；单尾控制与传感器硬件待核对'}
        with self.lock:
            if self.received is not None:
                age = time.monotonic() - self.received
                result['imu_available'] = age < 2.0
                if age < 2.0:
                    result['imu'] = dict(self.imu, age_s=age)
        if self.control is not None:
            result.update(self.control.snapshot())
            result['message'] = '单关节Fish_board控制：回执仅证明UART写入，不是STM32反馈'
        if self.network is not None and local_ip:
            result['network'] = self.network.snapshot(local_ip)
        return result


class Handler(socketserver.StreamRequestHandler):
    """Serve bounded newline JSON with timeout and serialized socket writes."""

    def handle(self):
        """Serve one client, always stopping its owned control when it disconnects."""
        try:
            self.serve_client()
        finally:
            if self.server.control is not None:
                self.server.control.disconnect(self)

    def serve_client(self):
        """Bound input and dispatch one complete request under the UART control lock."""
        self.request.settimeout(.05)  # ~20Hz status even when GUI ping is only 2Hz.
        pending = b''
        deadline = time.monotonic() + 5
        while not rospy.is_shutdown() and time.monotonic() < deadline:
            try:
                self.request.sendall((json.dumps(self.server.state.packet(
                    self.request.getsockname()[0])) + '\n').encode())
                chunk = self.request.recv(4096)
                if not chunk:
                    return
                deadline = time.monotonic() + 5
                pending += chunk
                if len(pending) > 65536:
                    return
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    try:
                        command = json.loads(line)
                        if not isinstance(command, dict):
                            raise ValueError('Expected JSON object')
                        reply = (self.server.control.handle(self, command) if self.server.control
                                 else command_reply(command))
                    except (ValueError, TypeError):
                        if self.server.control:
                            self.server.control.disconnect(self)
                        continue
                    if reply:
                        self.request.sendall((json.dumps(reply) + '\n').encode())
            except socket.timeout:
                pass
            except (ConnectionError, OSError):
                return


class Server(socketserver.ThreadingTCPServer):
    """Reusable TCP listener with daemon client threads."""
    allow_reuse_address = True
    daemon_threads = True


def main():
    """Start ROS subscribers if the optional message module exists, then TCP."""
    rospy.init_node('single_status_server')
    control = (ControlLink(SerialTransport(rospy.get_param('~serial_port', '/dev/ttyS3')))
               if rospy.get_param('~enable_control', True) else None)
    network = NetworkLinkMonitor()
    rospy.on_shutdown(network.close)
    state = StatusState(control, network)
    try:
        from hipnuc_imu.msg import hipnuc_imu_msg
        rospy.Subscriber('/imu_0x91_package', hipnuc_imu_msg,
                         state.imu_callback, queue_size=1)
    except ImportError:
        rospy.logwarn('HIPNUC message module absent; IMU marked unavailable')
    with Server((rospy.get_param('~bind_host', '0.0.0.0'),
                 int(rospy.get_param('~server_port', 9999))), Handler) as server:
        server.state = state
        server.control = control
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        rospy.on_shutdown(server.shutdown)
        if control:
            def watchdog(event):
                """Run fail-safe independently of network status/client threads."""
                control.watchdog()
            rospy.Timer(rospy.Duration(.05), watchdog)
            rospy.on_shutdown(control.shutdown)
        rospy.loginfo('Single fish server ready; binary_control=%s; UART lazy-open on explicit arm', bool(control))
        rospy.spin()


if __name__ == '__main__':
    main()
