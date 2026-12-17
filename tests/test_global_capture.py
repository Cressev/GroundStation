"""Exercise the desktop page without running a camera or touching real settings."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPixmap, QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QFileDialog

from test_ui_state_machine import ensure_app
from ui.global_capture import GlobalCapturePage
from ui.main_window import MainWindow


DEVICES = [{"name": "LRCP 0G05B10", "id": f"test#{slot}#camera"} for slot in (1, 2)]
GX = dict(name="TestCamera", sn="123", id="Galaxy:123", driver="GalaxySDK")


@pytest.fixture
def page(tmp_path):
    ensure_app()
    widget = GlobalCapturePage(kit=tmp_path)
    widget.base.mkdir()
    widget._devices_found(DEVICES, False)
    widget._set_folder(tmp_path)
    widget._launch = Mock()
    widget._sync()
    return widget


@pytest.mark.parametrize("variant", ["dual", "single"])
def test_page_is_lazy_and_close_guard_precedes_teardown(variant, monkeypatch):
    ensure_app()
    monkeypatch.setattr("ui.video_display.VideoDisplayWidget._detect_cameras", lambda self: None)
    window = MainWindow(variant)
    page = window.global_capture
    tabs = window.center_tabs
    assert tabs.tabText(tabs.indexOf(page)) == "全局标定和录像"
    assert page.proc is None and not page.scanned
    page.mode = "record"
    assert not window.close()
    assert tabs.currentWidget() is page
    assert window.connection_timer.isActive()
    page.mode = None
    assert window.close()


def test_refresh_preserves_device_slots_and_rejects_duplicate(page):
    page._devices_found(DEVICES[::-1], False)
    page.devices[0].setCurrentIndex(page.devices[1].currentIndex())
    page.start.click()
    page._launch.assert_not_called()
    assert "同一设备" in page.status.text()
    page.devices[0].setCurrentIndex(0)
    page.start.click()
    mode, payload = page._launch.call_args.args
    assert mode == "record"
    assert payload["globals"] == [{"index": 1, "device": DEVICES[1]}]
    assert not payload["high"]


@pytest.mark.parametrize("choice,mm", [(1, 10), (2, 60)])
def test_calibration_releases_preview_before_starting(page, choice, mm):
    page.calibrate[1].click()
    page._launch.assert_not_called()
    page.mode = "preview"
    page.proc = Mock()
    page.buffer = bytearray()
    page.proc.readAllStandardOutput.return_value = b""
    page.board.setCurrentIndex(choice)
    page.calibrate[1].click()
    page.proc.closeWriteChannel.assert_called_once()
    page._launch.assert_not_called()
    page._finished(0)
    page._launch.assert_called_once_with("calibrate", dict(slot=2, device=DEVICES[1], square_mm=mm))


def test_record_survives_tab_switch_and_stop_sent_once(page):
    page.proc = Mock()
    page.mode = "record"
    page.show()
    page.hide()
    page.proc.closeWriteChannel.assert_not_called()
    assert not page.shutdown()
    page.stop_recording()
    page.stop_recording()
    page.proc.write.assert_called_once_with(b"stop\n")
    assert not page.shutdown()


def test_independent_zoom_windows_use_original_frames(page):
    page.resize(465, 625)
    page.show()
    QApplication.processEvents()
    for i, view in enumerate(page.views):
        # The offscreen Qt backend has different font metrics from Windows.
        assert view.button.geometry().right() <= view.geometry().right()
        assert view.button.geometry().left() >= view.geometry().left()
        assert view.button.isVisible() and not view.button.isEnabled()
        frame = QPixmap(960, 720)
        frame.fill(QColor(i * 60, 50, 100))
        view.set_frame(frame)
        view.button.click()
        assert view.dialog.isVisible()
        assert view.dialog.canvas.frame.cacheKey() == frame.cacheKey()
        assert view.pixmap().width() < frame.width()
    windows = [v.dialog for v in page.views]
    assert len(set(windows)) == 4
    gx = page.views[3]
    QTest.mouseDClick(gx, Qt.LeftButton)
    assert gx.dialog is windows[3]
    gx.dialog.canvas.zoom(2)
    gx.set_status("暂时断流")
    assert gx.dialog.canvas.frame is None and not gx.button.isEnabled()
    gx.set_frame(QPixmap(1292, 964))
    assert gx.dialog.canvas.frame.width() == 1292 and gx.dialog.canvas.factor == 2
    assert windows[0].canvas.frame.width() == 960 and windows[0].canvas.factor == 1
    windows[0].close()
    assert page.views[0].dialog is None and gx.dialog.isVisible()
    page.hide()
    assert all(v.dialog is None for v in page.views)
    page._launch.assert_not_called()


def test_zoom_gestures_and_fullscreen(page):
    view = page.views[3]
    view.set_frame(QPixmap(640, 480))
    QTest.mouseDClick(view, Qt.LeftButton)
    window = view.dialog
    canvas = window.canvas
    QApplication.processEvents()
    center = canvas.rect().center()
    wheel = QWheelEvent(QPointF(center), QPointF(canvas.mapToGlobal(center)), QPoint(),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(canvas, wheel)
    assert canvas.factor == 1.25
    QTest.mousePress(canvas, Qt.LeftButton, pos=center)
    move = QMouseEvent(QEvent.MouseMove, QPointF(center + QPoint(20, 20)),
                       Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(canvas, move)
    QTest.mouseRelease(canvas, Qt.LeftButton)
    assert canvas.offset.y() > 15
    canvas.zoom(100)
    assert canvas.factor == 8
    QTest.keyClick(window, Qt.Key_0)
    assert canvas.factor == 1 and canvas.offset.isNull()
    QTest.mouseDClick(canvas, Qt.LeftButton)
    assert window.isFullScreen()
    QTest.keyClick(window, Qt.Key_Escape)
    assert window.isVisible() and not window.isFullScreen()
    QTest.keyClick(window, Qt.Key_Escape)
    assert view.dialog is None


def test_preview_to_recording_keeps_zoom_but_stop_closes_it(page):
    page.show()
    view = page.views[0]
    view.set_frame(QPixmap(640, 480))
    view.button.click()
    dialog = view.dialog
    dialog.canvas.zoom(2)
    page.proc = Mock()
    page.mode = "preview"
    page.buffer = bytearray()
    page.proc.readAllStandardOutput.return_value = b""
    page.start_recording()
    page._finished(0)
    assert page._launch.call_args.args[0] == "record"
    assert view.dialog is dialog and dialog.canvas.frame is None
    view.set_frame(QPixmap(640, 480))
    assert dialog.canvas.factor == 2
    page.proc = Mock()
    page.proc.readAllStandardOutput.return_value = b""
    page.mode = "preview"
    page.toggle_preview()
    page._finished(0)
    assert view.dialog is None and not view.button.isEnabled()
    page.hide()


def test_station_uses_its_own_camera_kit(tmp_path, monkeypatch):
    ensure_app()
    monkeypatch.setenv("GROUNDSTATION_CAPTURE_DIR", str(tmp_path))
    widget = GlobalCapturePage()
    kit = Path(__file__).resolve().parents[1] / "相机采集"
    assert widget.kit == kit
    assert widget.config == kit / "程序" / "camera_config.json"
    assert widget.python == kit / "运行环境" / "python.exe"


def test_portable_first_scan_creates_only_missing_files(tmp_path):
    ensure_app()
    page = GlobalCapturePage(kit=tmp_path)
    page.base.mkdir()
    template = Path(__file__).resolve().parents[1] / "相机采集" / "程序" / "camera_config.example.json"
    page.config.with_name(template.name).write_bytes(template.read_bytes())
    page._launch = Mock()
    page.scan()
    page._launch.assert_called_once_with("scan", {})
    assert page.config.read_bytes() == template.read_bytes()
    assert Path(page.output.text()) == tmp_path / "录像"
    assert (tmp_path / "录像").is_dir() and (tmp_path / "标定结果").is_dir()
    custom = json.loads(page.config.read_text(encoding="utf-8"))
    custom["output_directory"] = "另存"
    custom["daheng_profiles"] = {"demo": {"gain_db": 10}}
    page.config.write_text(json.dumps(custom), encoding="utf-8")
    page.scan()
    assert json.loads(page.config.read_text(encoding="utf-8")) == custom
    assert page.output.text() == str(tmp_path / "另存")


def test_local_output_folder_preserves_settings(page, tmp_path, monkeypatch):
    page.config.write_text('{"global_fps": 30, "output_directory": "old"}', encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    page.choose_folder()
    assert json.loads(page.config.read_text(encoding="utf-8")) == {
        "global_fps": 30, "output_directory": str(tmp_path)}
    page.group.setText("试验一")
    page.start.click()
    request = page._launch.call_args.args[1]
    assert request["group_label"] == "试验一"
    assert request["output_directory"] == str(tmp_path)


def test_daheng_only_preview_and_record(page):
    page._devices_found([], False, [GX])
    page.preview.click()
    page._launch.assert_called_once_with("preview", dict(globals=[], high=False, daheng=GX))
    page.start.click()
    mode, request = page._launch.call_args.args
    assert mode == "record" and request["daheng"] == GX
    assert not request["globals"] and not request["high"]


def test_daheng_profile_survives_preview_restart_and_is_scoped_to_serial(page):
    camera = dict(GX, name="MER-132-43U3C", sn="DEMO_CAMERA_1")
    other = dict(camera, sn="other", id="Galaxy:other")
    page.config.write_text('{"global_fps":30}', encoding="utf-8")
    page._devices_found([], False, [camera])
    page.show()
    assert page.image_box.isVisible()
    page.mode = "preview"
    page.proc = Mock()
    page.buffer = bytearray()
    page.proc.readAllStandardOutput.return_value = b""
    page.image_fields["exposure_ms"].setValue(8)
    page.image_fields["blue"].setValue(2.05)
    page.apply_image.click()
    page.proc.closeWriteChannel.assert_called_once()
    page._finished(0)
    mode, request = page._launch.call_args.args
    assert mode == "preview"
    profile = request["daheng"]["station_image"]
    assert profile["exposure_ms"] == 8 and profile["blue"] == 2.05
    config = json.loads(page.config.read_text(encoding="utf-8"))
    assert config["global_fps"] == 30 and config["daheng_profiles"][camera["sn"]] == profile
    page.start_recording()
    assert page._launch.call_args.args[1]["daheng"]["station_image"] == profile
    page.mode = "record"
    page._sync()
    assert not page.apply_image.isEnabled()
    page.mode = None
    page._devices_found([], False, [camera, other])
    page.devices[3].setCurrentIndex(2)
    assert "station_image" not in page._selection()["daheng"]
    page.devices[3].setCurrentIndex(1)
    assert page.image_fields["exposure_ms"].value() == 8
    page.restore_image.click()
    assert page.image_fields["exposure_ms"].value() == 10
    page.hide()


def test_mer2_panel_profile_reload_and_restore(page):
    camera = dict(GX, name="MER2-502-79U3C", sn="DEMO_CAMERA_2", id="Galaxy:DEMO_CAMERA_2")
    old = dict(GX, name="MER-132-43U3C", sn="DEMO_CAMERA_1", id="Galaxy:DEMO_CAMERA_1")
    original = dict(exposure_ms=10., gain_db=18., red=2.984375, green=1., blue=2.453125)
    page.config.write_text(json.dumps({"daheng_profiles": {old["sn"]: original},
                                       "global_fps": 30}), encoding="utf-8")
    page._devices_found([], False, [camera])
    page.show()
    assert page.image_box.isVisible() and page.apply_image.isEnabled()
    assert camera["sn"] in page.image_box.title()
    baseline = dict(exposure_ms=10., gain_db=14., red=2.296875, green=1., blue=2.4375)
    assert page._selection()["daheng"]["station_image"] == baseline
    assert page.image_fields["gain_db"].maximum() == 24
    page.image_fields["gain_db"].setValue(15)
    page.image_fields["red"].setValue(2.25)
    page.apply_image.click()
    saved = dict(baseline, gain_db=15., red=2.25)
    config = json.loads(page.config.read_text(encoding="utf-8"))
    assert config["daheng_profiles"] == {old["sn"]: original, camera["sn"]: saved}
    assert config["global_fps"] == 30
    fresh = GlobalCapturePage(kit=page.kit)
    fresh._launch = Mock()
    config.update(global_devices=[], global_size=[2592, 1944], duration_seconds=10,
                  output_directory=str(page.kit), high_speed=dict(fps=200, max_record_seconds=16))
    page.config.write_text(json.dumps(config), encoding="utf-8")
    fresh.scan()
    fresh._devices_found([], False, [camera])
    assert fresh._image_values() == saved
    fresh.toggle_preview()
    assert fresh._launch.call_args.args[1]["daheng"]["station_image"] == saved
    fresh.start_recording()
    assert fresh._launch.call_args.args[1]["daheng"]["station_image"] == saved
    fresh.board.setCurrentIndex(2)
    fresh.start_calibration(3)
    assert fresh._launch.call_args.args[1]["device"]["station_image"] == saved
    fresh.restore_image.click()
    assert fresh._image_values() == baseline
    assert fresh._saved_settings() == saved
    fresh._devices_found([], False, [camera, old])
    fresh.devices[3].setCurrentIndex(2)
    assert fresh._image_values() == original
    fresh.devices[3].setCurrentIndex(1)
    assert fresh._image_values() == saved
    page.hide()
    fresh.close()


def test_daheng_selection_by_serial_and_separate_from_global_slots(page):
    other = dict(GX, sn="456", id="Galaxy:456")
    page._devices_found(DEVICES, True, [GX, other])
    assert not page.checks[3].isChecked()
    page.devices[3].setCurrentIndex(2)
    page._devices_found(DEVICES, True, [other, GX])
    selection = page._selection()
    assert selection["daheng"] == other and selection["high"]
    assert [it["device"] for it in selection["globals"]] == DEVICES
    page.checks[3].setChecked(False)
    assert page._selection()["daheng"] is None
    page._devices_found([], False, [GX])
    assert not page.checks[3].isChecked()
    assert not page.calibrate[3].isEnabled()


@pytest.mark.parametrize("choice,mm", [(1, 10), (2, 60)])
def test_daheng_calibration_and_graceful_stop(page, choice, mm):
    page._devices_found([], False, [GX])
    page.calibrate[3].click()
    page._launch.assert_not_called()
    page.board.setCurrentIndex(choice)
    page.calibrate[3].click()
    page._launch.assert_called_once_with("calibrate", dict(
        slot=4, device=GX, square_mm=mm, listen_stop=True))
    page.mode = "calibrate"
    page.proc = Mock()
    page.cancel_calibration()
    page.cancel_calibration()
    page.proc.write.assert_called_once_with(b"stop\n")
