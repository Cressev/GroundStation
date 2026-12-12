"""Verify two native fish UIs restart with independent parameters and no hardware."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'windows'
PROJECT = Path(__file__).resolve().parents[1]
OUTPUT = PROJECT.parents[1]/'docs/test-reports/pico/keyboard_variants_20261212/assets'
sys.path.insert(0, str(PROJECT))
import stereo_runtime
from PyQt5.QtCore import QSettings
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication
from controllers.xbox import XboxInputState
from ui.connection_store import ConnectionStore
from ui.main_window import MainWindow
from config import KEYBOARD_CONTROL_DEFAULTS


def main():
    """Use disposable settings and fake devices; leave all real JSON files unchanged."""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    original = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in PROJECT.glob('*.json')}
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 9))
    observations = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        legacy = root/'keyboard_params.json'
        legacy.write_text(json.dumps(dict(KEYBOARD_CONTROL_DEFAULTS, slow_frequency=1.23)), encoding='utf-8')
        before = legacy.read_bytes()
        for stage in ('apply', 'restart'):
            for variant, frequency in (('single', 1.7), ('dual', 2.7)):
                settings = QSettings(str(root/(variant+'.ini')), QSettings.IniFormat)
                store = ConnectionStore(root/(variant+'.json'))
                with patch('ui.main_window.QSettings', return_value=settings), \
                     patch('ui.stereo_camera_widget.QSettings', return_value=settings), \
                     patch('ui.main_window.ConnectionStore', return_value=store), \
                     patch('controllers.base.PARAMS_FILE', str(legacy)), \
                     patch('controllers.xbox.XInputBackend', return_value=Mock(
                         available=False, poll=Mock(return_value=XboxInputState()))), \
                     patch('ui.video_display.VideoDisplayWidget._detect_cameras'):
                    window = MainWindow(variant)
                controller = window.controllers['keyboard']
                if stage == 'apply':
                    controller._param_inputs['slow_frequency'].setValue(frequency)
                    controller._apply_parameters_from_widget()
                else:
                    assert controller._param_inputs['slow_frequency'].value() == frequency
                    window.show()
                    for _ in range(8):
                        app.processEvents()
                    window.resize(1400, 900)
                    for _ in range(8):
                        app.processEvents()
                    # Preview the form without activating either actuator channel.
                    window.controller_widget_container.grab().save(str(OUTPUT/(variant+'-parameters.png')))
                    window.grab().save(str(OUTPUT/(variant+'-restart.png')))
                assert not controller.active and not window._control_armed
                assert window.communication is None
                observations.append(dict(stage=stage, variant=variant,
                    slow_frequency=controller._keyboard_params['slow_frequency'],
                    filename=controller._params_path.name))
                window.close()
                app.processEvents()
        assert legacy.read_bytes() == before
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == value for p, value in original.items())
    result = dict(synthetic_only=True, sockets_opened=False, personal_json_unchanged=True,
                  legacy_unchanged=True, python=sys.executable, observations=observations)
    (OUTPUT/'verification.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
