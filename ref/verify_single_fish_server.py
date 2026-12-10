#!/usr/bin/env python3
"""Opt-in live test of the actual groundstation clients, without movement commands."""
import json
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import stereo_runtime  # Select the project's known Qt/OpenCV runtime before imports.
import cv2
from PyQt5.QtCore import QCoreApplication
from communication.socket_client import SocketCommunication
from ui.fish_camera_widget import CameraStreamClient

FISH_IP = '10.213.149.196'
SOURCE_IP = '10.213.149.126'
OUTPUT_DIR = ROOT / 'saved_data/single_server_verification'
SECONDS = 10


class BoundSocket(socket.socket):
    """Bind actual board connections to the physical wmd adapter, not Meta proxy."""

    def connect(self, address):
        """Bind only this fish's IPv4 sockets, leaving Qt local sockets untouched."""
        if address[0] == FISH_IP:
            self.bind((SOURCE_IP, 0))
        return super().connect(address)


def main():
    """Receive real video and status, save evidence, and reconnect twice safely."""
    socket.socket = BoundSocket
    app = QCoreApplication([])
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    outcomes = []
    for trial in range(2):
        states, frames, timestamps = [], [], []
        comm = SocketCommunication(FISH_IP, 9999)
        comm._state_callback = states.append
        if not comm.connect():
            raise RuntimeError('9999 connection failed')
        video = CameraStreamClient()
        video.set_connection(FISH_IP)

        def on_frame(frame):
            """Retain only a representative frame while timing all decoded frames."""
            timestamps.append(time.monotonic())
            frames[:] = [frame.copy()]

        video.frame_received.connect(on_frame)
        video.start()
        start = time.monotonic()
        while time.monotonic() - start < SECONDS:
            app.processEvents()
            time.sleep(.005)
        video.stop()
        video.wait(7000)
        comm.disconnect()
        if video.isRunning() or len(timestamps) < 5 or not states:
            raise RuntimeError('Video/status test incomplete')
        assert all(s.get('control_available') is False for s in states)
        frame = frames[-1]
        cv2.imwrite(str(OUTPUT_DIR / f'preview_{trial+1}.jpg'), frame)
        outcomes.append(dict(trial=trial+1, frames=len(timestamps),
                             fps=(len(timestamps)-1)/(timestamps[-1]-timestamps[0]),
                             shape=list(frame.shape), mean_brightness=float(frame.mean()),
                             state_count=len(states), last_state=states[-1]))
        time.sleep(1)
    (OUTPUT_DIR / 'result.json').write_text(json.dumps(outcomes, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(outcomes, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
