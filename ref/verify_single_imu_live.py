#!/usr/bin/env python3
"""Verify real single-fish IMU through the existing TCP client and native Qt plots."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'windows'
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import stereo_runtime
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.connection_store import ConnectionStore
from communication.socket_client import SocketCommunication

FISH_IP = '10.213.149.196'
SOURCE_IP = '10.213.149.126'
SECONDS = 15
OUTPUT = PROJECT / 'saved_data/single_imu_verification'
WIRE_TYPES = []


class PingOnlySocket(socket.socket):
    """Bind to the actual adapter and block all actuator requests on this test socket."""

    def connect(self, address):
        """Mark only this real fish connection for the strict outbound guard."""
        self.fish_test = address == (FISH_IP, 9999)
        if self.fish_test:
            self.bind((SOURCE_IP, 0))
        return super().connect(address)

    def sendall(self, data, *args, **kwargs):
        """Permit heartbeat only, failing before a control packet could reach the board."""
        if getattr(self, 'fish_test', False):
            kind = json.loads(data.decode('utf-8').strip()).get('type')
            assert kind == 'ping', 'Blocked non-ping request: '+str(kind)
            WIRE_TYPES.append(kind)
        return super().sendall(data, *args, **kwargs)


def main():
    """Receive live samples into an isolated MainWindow and save actual plotted curves."""
    personal = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in PROJECT.glob('*.json')}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    packets = []
    with tempfile.TemporaryDirectory() as directory:
        settings = QSettings(str(Path(directory)/'settings.ini'), QSettings.IniFormat)
        store = ConnectionStore(Path(directory)/'profiles.json')
        with patch('ui.main_window.QSettings', return_value=settings), \
                patch('ui.stereo_camera_widget.QSettings', return_value=settings), \
                patch('ui.main_window.ConnectionStore', return_value=store), \
                patch('ui.video_display.VideoDisplayWidget._detect_cameras'), \
                patch('socket.socket', PingOnlySocket):
            window = MainWindow('single')
            comm = SocketCommunication(FISH_IP, 9999)
            comm.set_state_callback(lambda data: packets.append((time.monotonic(), data)))
            window.communication = comm
            try:
                assert comm.connect(), 'Board TCP connection failed'
                window._finish_fish_connection(FISH_IP, 9999)
                window.ip_input.setText(FISH_IP)
                window.resize(1400, 900)
                window.setWindowTitle('真实单目IMU接收验证（控制禁用）')
                window.show()
                start = time.monotonic()
                while time.monotonic()-start < SECONDS:
                    app.processEvents()
                    time.sleep(.005)
                view = window.visualization_widget
                view._update_plots()
                fresh = [(t, p['imu']) for t, p in packets if p.get('imu_available') and p.get('imu')]
                assert len(fresh) > 100, 'Insufficient fresh real IMU packets'
                assert len({p['sample_id'] for _, p in fresh}) > 100
                assert max(abs(v) for key in ('roll', 'pitch', 'yaw') for v in view.data_history[key]) > .01
                assert not window._control_armed
                assert WIRE_TYPES and set(WIRE_TYPES) == {'ping'}
                view.rpy_plot.grab().save(str(OUTPUT/'rpy-live.png'))
                window.grab().save(str(OUTPUT/'window-live.png'))
                result = dict(real_hardware=True, seconds=SECONDS, fresh_packets=len(fresh),
                              tcp_fps=(len(fresh)-1)/(fresh[-1][0]-fresh[0][0]),
                              first_sample=fresh[0][1], last_sample=fresh[-1][1],
                              last_angles_deg={k: math.degrees(fresh[-1][1][k]) for k in ('roll','pitch','yaw')},
                              plotted_samples=len(view.data_history['time']),
                              last_plot_rad={k: view.data_history[k][-1] for k in ('roll','pitch','yaw')},
                              heartbeat_count=len(WIRE_TYPES), actuator_requests=0)
                with (OUTPUT/'imu.csv').open('w', newline='', encoding='utf-8') as output:
                    writer = csv.writer(output)
                    writer.writerow(['receive_monotonic_s','sample_id','roll_rad','pitch_rad','yaw_rad','age_s'])
                    writer.writerows([t,p['sample_id'],p['roll'],p['pitch'],p['yaw'],p['age_s']] for t,p in fresh)
            finally:
                window._fish_connection_state = 'disconnected'
                window.communication = None
                window.data_timer.stop()
                comm.disconnect()
                window.close()
                app.processEvents()
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p,value in personal.items())
    result['personal_json_unchanged'] = True
    (OUTPUT/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
