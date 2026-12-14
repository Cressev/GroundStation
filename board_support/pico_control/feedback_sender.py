"""每个地面站连接独立发送，ROS回调只提交不可变快照。"""

from collections import OrderedDict
import json
import socket
import threading
import time


class ClientSender(threading.Thread):
    """唯一写线程：遥测按类型替换，定向回执有序且不静默丢弃。"""

    def __init__(self, conn):
        """套接字由接收线程最终关闭，双方均可用shutdown唤醒对端线程。"""
        super().__init__(name='gs-tcp-feedback', daemon=True)
        self.conn = conn
        self._ready = threading.Condition()
        self._pending = OrderedDict()
        self._replies = 0
        self.closed = False

    def offer(self, kind, payload):
        """None代表有序回复；合并同类广播时将新帧排在旧回执后面。"""
        with self._ready:
            if self.closed:
                return
            if kind is None and self._replies >= 32:
                self._stop_locked()
                return
            if kind is None:
                self._replies += 1
                key = object()
            else:
                key = kind
                self._pending.pop(key, None)
            self._pending[key] = (kind, payload, time.monotonic())
            self._ready.notify()

    def _stop_locked(self):
        """清空未发送帧，禁止超时后的半条JSON与下一帧拼接。"""
        self.closed = True
        self._pending.clear()
        self._ready.notify_all()

    def close(self):
        """停止本连接并唤醒阻塞在读写上的线程，允许重复调用。"""
        with self._ready:
            self._stop_locked()
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def run(self):
        """网络写和序列化都在锁外；超时可能已发送部分字节，必须断开。"""
        try:
            while True:
                with self._ready:
                    self._ready.wait_for(lambda: self.closed or self._pending)
                    if self.closed:
                        return
                    _, (kind, payload, queued) = self._pending.popitem(last=False)
                    if kind is None:
                        self._replies -= 1
                delay = time.monotonic() - queued
                if 'age_s' in payload:
                    payload = dict(payload, age_s=payload['age_s'] + delay)
                if payload.get('imu') and 'age_s' in payload['imu']:
                    payload = dict(payload, imu=dict(payload['imu'], age_s=payload['imu']['age_s'] + delay))
                line = json.dumps(payload, ensure_ascii=False, allow_nan=False) + '\n'
                self.conn.sendall(line.encode('utf-8'))
        except (OSError, ValueError, TypeError):
            pass
        finally:
            self.close()
