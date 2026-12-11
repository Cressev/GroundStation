"""Render both fish UIs with fake wireless states; never connect to any hardware."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'windows'
PROJECT = Path(__file__).resolve().parents[1]
OUTPUT = PROJECT.parents[1]/'docs/test-reports/pico/variant_network_20261212/assets'
sys.path.insert(0, str(PROJECT))
import stereo_runtime
from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication, QGroupBox
from controllers.xbox import XboxInputState
from ui.connection_store import ConnectionStore
from ui.main_window import MainWindow


def settle(app):
    """Finish queued startup layout passes without a timed or network wait."""
    for _ in range(10):
        app.processEvents()


def main():
    """Capture native widgets, migration, 1Hz label states and personal-file integrity."""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    original = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in PROJECT.glob('*.json')}
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 9))
    rows = []
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for variant in ('dual', 'single'):
            settings = QSettings(str(root/(variant+'.ini')), QSettings.IniFormat)
            if variant == 'dual':
                settings.setValue('layout/main_splitter/dual', '420,650,300')
            store = ConnectionStore(root/(variant+'.json'))
            with patch('ui.main_window.QSettings', return_value=settings), \
                 patch('ui.stereo_camera_widget.QSettings', return_value=settings), \
                 patch('ui.main_window.ConnectionStore', return_value=store), \
                 patch('controllers.base.PARAMS_FILE', str(root/'keyboard.json')), \
                 patch('controllers.xbox.PARAMS_FILE', str(root/'xbox.json')), \
                 patch('controllers.xbox.XInputBackend', return_value=Mock(
                     available=False, poll=Mock(return_value=XboxInputState()))), \
                 patch('ui.video_display.VideoDisplayWidget._detect_cameras'):
                window = MainWindow(variant)
            window.resize(1400, 900)
            window.setWindowTitle('GroundStation - offline verification - '+variant)
            window.show()
            settle(app)
            window.resize(1400, 900)
            settle(app)
            window._restore_splitter_sizes()
            settle(app)
            comm = Mock(connected=True)
            window.communication = comm
            window._fish_connection_state = 'connected'
            window._apply_main_ui_state()
            window.connection_status_label.setText('离线模拟：没有连接机器鱼')
            import time
            packet = {'network': dict(kind='wifi', interface='wlan0', rssi_dbm=-58, age_s=0)}
            window._handle_board_state(comm, packet, time.monotonic())
            window._refresh_telemetry_label()
            settle(app)
            controller = window.controllers['keyboard']
            groups = [group.title() for group in controller.get_control_widget().findChildren(QGroupBox)]
            assert ('自动转弯实验' in groups) == (variant == 'dual')
            assert ('tail_phase_diff' in controller._param_inputs) == (variant == 'dual')
            if variant == 'dual':
                assert 345 <= window.main_splitter.sizes()[2] <= 365
                assert window.right_sidebar_scroll.horizontalScrollBar().maximum() == 0
            assert '-58 dBm' in window.network_label.text()
            assert window.grab().save(str(OUTPUT/(variant+'-1400x900.png')))
            rows.append(dict(variant=variant, splitter=window.main_splitter.sizes(),
                             actual_size=[window.width(), window.height()],
                             network=window.network_label.text(), groups=groups))
            window._last_network_received_at -= 4
            window._refresh_telemetry_label()
            assert '过期' in window.network_label.text()
            window.network_label.grab().save(str(OUTPUT/(variant+'-stale.png')))
            short_height = 720 if variant == 'dual' else 800
            window.resize(1100, short_height)
            settle(app)
            window._restore_splitter_sizes()
            settle(app)
            assert window.height() <= short_height, dict(variant=variant,
                actual=[window.width(), window.height()],
                minimum=[window.minimumSizeHint().width(), window.minimumSizeHint().height()])
            window.grab().save(str(OUTPUT/(variant+f'-1100x{short_height}.png')))
            window._fish_connection_state = 'disconnected'
            window.communication = None
            window.close()
            settle(app)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p, value in original.items())
    result = dict(synthetic_only=True, sockets_opened=False, hardware_touched=False,
        personal_json_unchanged=True, python=sys.executable,
        dpi=app.primaryScreen().logicalDotsPerInch(),
        device_pixel_ratio=app.primaryScreen().devicePixelRatio(), windows=rows)
    (OUTPUT/'ui-metrics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
