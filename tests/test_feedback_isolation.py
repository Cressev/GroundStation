"""双目慢读、只读连接及有序回执测试，不连接硬件。"""
import json
import socket
import time
import ast
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock

from board_support.pico_control.feedback_sender import ClientSender


def test_two_stalled_peers_do_not_block():
    """两个不读取的端点不能干扰第三端的正常发送。"""
    pairs = [socket.socketpair() for _ in range(3)]
    senders = []
    try:
        for tx, rx in pairs:
            tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            tx.settimeout(.35)
            rx.settimeout(.4)
            worker = ClientSender(tx)
            worker.start()
            senders.append(worker)
        for sender in senders[:2]:
            sender.offer('state', dict(type='state', padding='a'*2000000))
        with pairs[2][1].makefile('rb') as stream:
            for n in range(15):
                begin = time.monotonic()
                for sender in senders:
                    sender.offer('imu', dict(type='imu', value=n))
                assert json.loads(stream.readline())['value'] == n
                assert time.monotonic()-begin < .3
                time.sleep(.05)
        assert all(s.closed for s in senders[:2])
        assert not senders[2].closed
    finally:
        for sender in senders:
            sender.close()
            sender.join(1)
            assert not sender.is_alive()
        for tx, rx in pairs:
            tx.close()
            rx.close()


def test_replace_telemetry_keep_replies():
    """即使启动前排队上千帧，仍仅保留两类最新遥测和有序回执。"""
    tx, rx = socket.socketpair()
    with tx, rx, rx.makefile('rb') as stream:
        rx.settimeout(1)
        worker = ClientSender(tx)
        for n in range(1000):
            worker.offer('imu', dict(n=n))
            worker.offer('depth', dict(depth=n))
            if n in (10, 70):
                worker.offer(None, dict(reply=n))
        worker.start()
        try:
            lines = [json.loads(stream.readline()) for _ in range(4)]
            assert [p['reply'] for p in lines if 'reply' in p] == [10, 70]
            assert dict(n=999) in lines and dict(depth=999) in lines
        finally:
            worker.close()
            worker.join(1)


def test_reply_overflow_fails_closed():
    """回执队列不可无限增长，也不能悄悄丢掉回执后继续控制。"""
    tx, rx = socket.socketpair()
    with tx, rx:
        worker = ClientSender(tx)
        for n in range(33):
            worker.offer(None, dict(reply=n))
        assert worker.closed


def test_read_only_peer_cannot_refresh_owner_or_keep_control_alive():
    """读取状态、旁路心跳、残留只读连接不得续期原控制连接。"""
    source = Path(__file__).resolve().parents[1] / 'board_support/pico_control/gs_bridge_node.py'
    methods = [n for n in ast.walk(ast.parse(source.read_text(encoding='utf-8-sig')))
               if isinstance(n, ast.FunctionDef) and n.name in ('_handle_json', '_serve_client')]
    env = dict(json=json, socket=socket, time=time)
    exec(compile(ast.Module(body=methods, type_ignores=[]), str(source), 'exec'), env)
    owner, viewer = Mock(), Mock()
    obj = SimpleNamespace(_tcp_clients=[(owner, None), (viewer, None)],
        _tcp_clients_lock=threading.Lock(), _depth_lock=threading.RLock(),
        _control_peer=owner, _last_rx_mono=0., _depth_control=Mock(),
        _send_state=Mock(), _publish_failsafe_stop=Mock(), _closing=threading.Event())
    for msg in ('get_state', 'ping'):
        env['_handle_json'](obj, json.dumps({'type': msg}), viewer)
    assert obj._last_rx_mono == 0.
    env['_handle_json'](obj, '{"type":"ping"}', owner)
    assert obj._last_rx_mono > 0.
    owner.recv.return_value = b''
    env['_serve_client'](obj, owner)
    obj._publish_failsafe_stop.assert_called_once()
    obj._depth_control.stop.assert_called_once()
    assert obj._control_peer is None and obj._tcp_clients == [(viewer, None)]
