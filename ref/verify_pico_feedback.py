"""Pico只读ROS订阅及真实发送器压测：不创建控制桥节点、发布者或外部监听端口。"""
import json
import socket
import threading
import time
from types import SimpleNamespace

import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Imu
from gs_bridge.gs_bridge_node import GroundStationBridgeNode
from gs_bridge.feedback_sender import ClientSender


def loopback_pair():
    """通过仅本机可用的临时TCP端口建立一对连接，立即关闭监听端。"""
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        rx = socket.socket()
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2048)
        rx.connect(listener.getsockname())
        tx, peer = listener.accept()
        assert peer == rx.getsockname()
    return tx, rx


class Probe:
    """复用正式四元数转换、定时回传和队列分发；仅替换控制器为无操作接收者。"""

    _on_imu = GroundStationBridgeNode._on_imu
    _sample_stamp = GroundStationBridgeNode._sample_stamp
    _feedback_payload = GroundStationBridgeNode._feedback_payload
    _send_feedback = GroundStationBridgeNode._send_feedback
    _push_imu = GroundStationBridgeNode._push_imu

    def __init__(self):
        """两个不读数据的慢端排在正常端之前。"""
        self._imu_cache = None
        self._sensor_sequences = dict(imu=0)
        self._sensor_epoch = 'probe'
        self._depth_lock = threading.RLock()
        self._depth_control = SimpleNamespace(update=lambda *args: None)
        self._tcp_clients_lock = threading.Lock()
        self.pairs = [loopback_pair() for _ in range(3)]
        self._tcp_clients = []
        for tx, _ in self.pairs:
            tx.settimeout(1)
            tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            sender = ClientSender(tx)
            sender.start()
            self._tcp_clients.append((tx, sender))
        self.frames = []

    def read(self):
        """记录接收时刻和真实样本编号，不保存姿态内容。"""
        with self.pairs[-1][1].makefile('rb') as stream:
            for line in stream:
                packet = json.loads(line)
                self.frames.append((time.monotonic(), packet['sample_id']))

    def run(self, node):
        """采样12秒并报告慢连接退出、正常帧率及最长间隔。"""
        node.create_subscription(Imu, '/IMU_data', self._on_imu, qos_profile_sensor_data)
        node.create_timer(.05, self._push_imu)
        reader = threading.Thread(target=self.read, daemon=True)
        reader.start()
        begin = time.monotonic()
        try:
            while time.monotonic() - begin < 12:
                rclpy.spin_once(node, timeout_sec=.1)
            closed = [sender.closed for _, sender in self._tcp_clients]
        finally:
            for _, sender in self._tcp_clients:
                sender.close()
                sender.join(1)
            reader.join(1)
            for tx, rx in self.pairs:
                tx.close()
                rx.close()
        frames = self.frames
        intervals = [b[0]-a[0] for a, b in zip(frames, frames[1:])]
        result = dict(transport='TCP loopback', samples=self._sensor_sequences['imu'], frames=len(frames),
                      unique=len(set(v for _, v in frames)), closed=closed,
                      hz=len(intervals)/sum(intervals) if intervals else 0,
                      max_gap=max(intervals, default=None))
        print('FEEDBACK_RESULT', json.dumps(result), flush=True)
        assert closed == [True, True, False] and 19 <= result['hz'] <= 21
        assert result['unique'] > 200 and result['max_gap'] < .2


def main():
    """只订阅已有IMU；关闭自有节点，不操作其他进程。"""
    rclpy.init()
    node = rclpy.create_node('gs_feedback_probe', enable_rosout=False, start_parameter_services=False)
    try:
        Probe().run(node)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
