#!/usr/bin/env python3
"""Verify native GUI keyboard control against the isolated Orange Pi PTY service only."""
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'windows'
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
import stereo_runtime
from PyQt5.QtCore import QSettings, Qt, QEvent
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.connection_store import ConnectionStore
from communication.socket_client import SocketCommunication

FISH_IP = '10.213.149.196'
SOURCE_IP = '10.213.149.126'
TEST_PORT = 19999  # Never use production port 9999 for this motion-valued test.
OUTPUT = PROJECT/'saved_data/single_control_verification'


class BoundSocket(socket.socket):
    """Keep actual board connections on the physical WLAN adapter."""

    def connect(self,address):
        """Bind only the isolated board test connection, not Qt's internal sockets."""
        if address == (FISH_IP,TEST_PORT):
            self.bind((SOURCE_IP,0))
        return super().connect(address)


def wait(app,predicate,timeout=5):
    """Process real GUI events until a board acknowledgement, without simulating results."""
    start = time.monotonic()
    while time.monotonic()-start < timeout:
        app.processEvents()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for board response')


def main():
    """Drive real MainWindow controls only after verifying server declares a PTY path."""
    assert TEST_PORT != 9999
    personal = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in PROJECT.glob('*.json')}
    OUTPUT.mkdir(parents=True,exist_ok=True)
    app = QApplication.instance() or QApplication([])
    replies, commands, stages = [], [], []
    with tempfile.TemporaryDirectory() as directory, patch('socket.socket',BoundSocket):
        settings = QSettings(str(Path(directory)/'settings.ini'),QSettings.IniFormat)
        with patch('ui.main_window.QSettings',return_value=settings), \
                patch('ui.stereo_camera_widget.QSettings',return_value=settings), \
                patch('ui.main_window.ConnectionStore',return_value=ConnectionStore(Path(directory)/'profiles.json')), \
                patch('ui.video_display.VideoDisplayWidget._detect_cameras'):
            window = MainWindow('single')
            comm = SocketCommunication(FISH_IP,TEST_PORT)
            comm.set_state_callback(replies.append)
            original_send = comm.send_control_command

            def send(command):
                """Retain the real GUI-generated values, then use its unchanged JSON encoder."""
                commands.append(dict(frequency=command.tail_frequency,amplitude=command.tail_amplitude,
                                     bias=command.tail_offset,chest=command.pec_angle))
                return original_send(command)

            comm.send_control_command = send
            try:
                assert comm.connect()
                wait(app,lambda:bool(replies))
                assert replies[-1]['serial_port'].startswith('/dev/pts/'), 'Refuse real UART'
                assert not replies[-1]['control_armed']
                assert replies[-1]['uart_frames_written'] == 0, 'Unexpected startup PWM write'
                window.communication = comm
                window._finish_fish_connection(FISH_IP,TEST_PORT)
                window.show()
                window.enable_control_checkbox.click()
                wait(app,lambda:any(r.get('event')=='control_applied' for r in replies))
                window.current_controller._update_timer.stop()
                for raw in ('w','a','d','W','A','D','q','e','s','w'):
                    count = sum(r.get('event')=='control_applied' for r in replies)
                    key = getattr(Qt,'Key_'+raw.upper())
                    window.keyPressEvent(QKeyEvent(QEvent.KeyPress,key,
                        Qt.ShiftModifier if raw.isupper() else Qt.NoModifier,raw))
                    window.current_controller._update_control()
                    window.keyReleaseEvent(QKeyEvent(QEvent.KeyRelease,key,Qt.NoModifier,raw))
                    wait(app,lambda:sum(r.get('event')=='control_applied' for r in replies)>count)
                    applied = [r for r in replies if r.get('event')=='control_applied'][-1]
                    expected = commands[-1]
                    actual = applied['applied_command']
                    assert (actual['tail_frequency'],actual['tail_amplitude'],actual['tail_offset'],actual['pec_angle']) == (
                        expected['frequency'],expected['amplitude'],expected['bias'],expected['chest'])
                    stages.append(dict(key=raw,expected=expected,ack=applied))
                # Exercise timeout while TCP remains connected; no fake stop acknowledgements.
                comm._stop_event.set()  # Stop heartbeat thread; receiver will also leave.
                time.sleep(2.5)
                comm.disconnect()
                comm._stop_event.clear()
                assert comm.connect()
                wait(app,lambda:bool(replies) and replies[-1].get('control_reason')=='client_disconnected')
                assert not replies[-1]['control_armed']
                window.grab().save(str(OUTPUT/'keyboard-pty.png'))
            finally:
                window.communication = None
                window._fish_connection_state = 'disconnected'
                window._control_armed = False
                comm.disconnect()
                window.close()
                app.processEvents()
    assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in personal.items())
    result = dict(real_board=True,real_uart=False,stages=stages,commands=commands,
                  replies=replies,personal_json_unchanged=True)
    (OUTPUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(stages=len(stages),real_uart=False,personal_json_unchanged=True)))


if __name__ == '__main__':
    main()
