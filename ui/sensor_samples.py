"""双目时间序列接收缓冲：只在网络线程入队，Qt定时批量消费。"""
from collections import deque
import threading
import time


class SensorSamples:
    """每条主连接独立计数；无ID的旧协议仅按实际收到的消息计数。"""

    timeout = {'imu': .5, 'depth': 1.}

    def __init__(self):
        """限定短期缓冲大小，不限制已绘制的全局历史。"""
        self._lock = threading.Lock()
        self._pending = deque(maxlen=512)
        self._recent = {kind: deque(maxlen=128) for kind in self.timeout}
        self._ids = {kind: deque(maxlen=128) for kind in self.timeout}
        self._last_direct = float('-inf')

    def receive(self, state):
        """接收主端独立包；state所含姿态只在独立包中断时作为后备。"""
        now = time.monotonic()
        kind = state.received_sensor
        with self._lock:
            if kind == 'state_imu':
                if now - self._last_direct < .25:
                    return
                kind = 'imu'
            elif kind == 'imu':
                self._last_direct = now
            meta = state.imu_sample if kind == 'imu' else state.depth_sample
            if meta is not None:
                if meta['id'] in self._ids[kind]:
                    return
                self._ids[kind].append(meta['id'])
                if now - meta['received_at'] + meta['age_s'] > self.timeout[kind]:
                    return
            self._recent[kind].append(now)
            self._pending.append((now, kind, state))

    def drain(self):
        """交换累计样本，避免GUI定时器与网络频率接近时漏包。"""
        with self._lock:
            result = list(self._pending)
            self._pending.clear()
            return result

    def rates(self):
        """按近两秒有效样本计算IMU/深度到达率；None等待，零超时。"""
        now = time.monotonic()
        result = []
        with self._lock:
            for kind, stamps in self._recent.items():
                if not stamps:
                    result.append(None)
                elif now - stamps[-1] > self.timeout[kind]:
                    result.append(0.)
                else:
                    while len(stamps) > 1 and stamps[0] < now - 2.:
                        stamps.popleft()
                    span = stamps[-1] - stamps[0]
                    result.append(round((len(stamps)-1)/span, 1) if span > .001 else None)
        return tuple(result)
