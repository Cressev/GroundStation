#!/usr/bin/env python3
"""Render monocular connection profiles in native Qt using isolated settings only."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'windows'
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import stereo_runtime
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.connection_store import ConnectionStore
from controllers.xbox import XboxInputState

OUTPUT = PROJECT / 'saved_data/single_connection_profiles_verification'


def settle(app):
    """Process native layout events without connecting to any device."""
    for _ in range(6):
        app.processEvents()


def main():
    """Verify profile CRUD and startup reconstruction without changing personal data."""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    personal = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in PROJECT.glob('*.json')}
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        settings = QSettings(str(root/'settings.ini'), QSettings.IniFormat)

        def store(path=None, variant='dual'):
            """Retain real per-variant persistence, redirecting files to temporary storage."""
            return ConnectionStore(path or root/f'{variant}.json', variant=variant)

        with patch('ui.main_window.QSettings', return_value=settings), \
                patch('ui.stereo_camera_widget.QSettings', return_value=settings), \
                patch('ui.main_window.ConnectionStore', side_effect=store), \
                patch('ui.main_window.SocketCommunication') as network, \
                patch('ui.video_display.VideoDisplayWidget._detect_cameras'), \
                patch('controllers.xbox.XInputBackend', return_value=Mock(
                    available=False, poll=Mock(return_value=XboxInputState()))):
            first = MainWindow('single')
            first.ip_input.setText('10.213.149.196')
            first.port_input.setText('9999')
            first.remark_input.setText('拉线单目鱼-wmd')
            first.save_conn_button.click()
            # Simulate only the success transition to exercise the actual settings write.
            first._finish_fish_connection('10.213.149.196', 9999)
            first._fish_connection_state = 'disconnected'
            first.close()
            restored = MainWindow('single')
            try:
                restored.setWindowTitle('单目连接档案验证（离线，不连接机器鱼）')
                restored.resize(1280, 800)
                restored.show()
                settle(app)
                assert restored.saved_combo.currentData()['remark'] == '拉线单目鱼-wmd'
                assert restored.remark_input.text() == '拉线单目鱼-wmd'
                assert restored.ip_input.text() == '10.213.149.196'
                assert restored.port_input.text() == '9999'
                assert not restored._control_armed
                assert restored._fish_connection_state == 'disconnected'
                restored.grab().save(str(OUTPUT/'single-window.png'))
                group = restored.ip_input.parentWidget()
                group.grab().save(str(OUTPUT/'single-connection.png'))
                for control in (restored.saved_combo, restored.remark_input):
                    assert control.isVisible()
                    assert control.width() >= control.minimumSizeHint().width()
                for button in (restored.save_conn_button, restored.del_conn_button):
                    assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 12
                restored.resize(1024, 720)
                settle(app)
                group.grab().save(str(OUTPUT/'single-connection-narrow.png'))
                restored.del_conn_button.click()
                assert not store(variant='single').entries
                assert not store(variant='dual').entries
                network.assert_not_called()
            finally:
                restored.close()
                settle(app)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value
               for p, value in personal.items())
    assert {p.name for p in PROJECT.glob('*.json')} == {p.name for p in personal}
    summary = dict(native_qt=True, synthetic_success_only=True, sockets_opened=False,
                   personal_json_unchanged=True, profile_crud=True,
                   startup_restored=True, control_disabled=True)
    (OUTPUT/'result.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
