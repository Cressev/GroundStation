"""Keep stereo NPZ preferences isolated from the user's real registry in every test."""

import pytest
from PyQt5.QtCore import QSettings


@pytest.fixture(autouse=True)
def isolated_keyboard_parameters(monkeypatch, tmp_path):
    """Never let UI construction migrate or edit real per-fish parameter files."""
    monkeypatch.setattr('controllers.base.PARAMS_FILE', str(tmp_path/'keyboard_params.json'))
    monkeypatch.setattr('ui.main_window.LOG_DIR', tmp_path/'logs')


@pytest.fixture(autouse=True)
def isolated_stereo_settings(monkeypatch, tmp_path):
    """Use one temporary INI per test, shared only by that test's widget instances."""
    monkeypatch.setattr('ui.save_paths.ROOT', tmp_path/'saved_data')
    path = str(tmp_path/'stereo-settings.ini')

    class IsolatedSettings(QSettings):
        """Retain Qt enum values while redirecting only the settings constructor."""

        def __init__(self, *args):
            """Always read/write this test's disposable INI instead of the registry."""
            super().__init__(path, QSettings.IniFormat)

    monkeypatch.setattr('ui.stereo_camera_widget.QSettings', IsolatedSettings)
    monkeypatch.setattr('ui.main_window.QSettings', IsolatedSettings)
    return path
