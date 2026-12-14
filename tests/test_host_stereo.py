"""Bounded stereo transport and calibrated single-view regression tests."""

import hashlib
import io
import socket
import struct
import time

import cv2
import numpy as np
import pytest

from stereo.transport import encode_packet, decode_blob, encode_blob, receive_exact
from stereo.calculation import StereoCalculator, display_to_rectified, measure_depth


def calibration():
    """Build a small valid calibration without depending on the fish hardware."""
    y, x = np.mgrid[:48, :256].astype(np.float32)
    stream = io.BytesIO()
    np.savez(stream, map1x=x, map1y=y, map2x=x, map2y=y,
             image_size=np.array([256, 48]), Q=np.eye(4))
    return stream.getvalue()


def test_packet_limits_and_blob():
    """Reject malformed payloads before allocating unbounded memory."""
    payload = encode_blob({'frame_id': 3}, b'jpeg')
    assert decode_blob(payload) == ({'frame_id': 3}, b'jpeg')
    assert struct.unpack('!I', encode_packet(0xFD, payload)[:4])[0] == len(payload) + 1
    with pytest.raises(ValueError):
        decode_blob(b'\xff\xffshort')
    with pytest.raises(ValueError):
        encode_packet(0xFD, b'x' * (16 * 1024 * 1024))


def test_partial_timeout_keeps_bytes():
    """A timeout in the middle of a header must not reset its framing."""
    class Source:
        """Return fragments with a timeout between them."""
        def __init__(self):
            """Prepare a deterministic fake socket."""
            self.parts = iter([b'ab', socket.timeout(), b'cd'])

        def recv(self, size):
            """Return or raise the next fragment."""
            value = next(self.parts)
            if isinstance(value, Exception):
                raise value
            return value
    assert receive_exact(Source(), 4, lambda: False) == b'abcd'


def test_calibration_hash_and_size():
    """Never compute using a different calibration or a native mono frame."""
    data = calibration()
    digest = hashlib.sha256(data).hexdigest()
    with pytest.raises(ValueError):
        StereoCalculator(data, '0' * 64)
    model = StereoCalculator(data, digest)
    with pytest.raises(ValueError):
        model.process(np.zeros((48, 256, 3), np.uint8), {'calibration_sha256': digest})


def test_click_mapping_direct_and_invalid_measurement():
    """Map clicks straight onto image pixels (no display rotation); ignore letterboxing."""
    assert display_to_rectified(10, 20, (10, 20, 480, 640), 640, 480) == (0, 0)
    assert display_to_rectified(489, 659, (10, 20, 480, 640), 640, 480) == (639, 479)
    assert display_to_rectified(9, 20, (10, 20, 480, 640), 640, 480) is None
    disp = np.zeros((4, 5), np.float32)
    points = np.ones((4, 5, 3), np.float32)
    assert measure_depth(disp, points, 2, 2) is None
    disp[:] = 10
    value = measure_depth(disp, points, 2, 2)
    assert value['D'] == pytest.approx(3 ** .5)


def test_latest_worker_discards_inflight_generation():
    """Camera closure invalidates even a computation already in progress."""
    import threading
    from stereo.worker import StereoWorker
    entered, release = threading.Event(), threading.Event()

    class Model:
        """Hold one computation until the camera has been reset."""
        def process_jpeg(self, data, metadata, enabled):
            """Return an obsolete result after the test releases it."""
            entered.set()
            release.wait(2)
            return {'frame_id': metadata['frame_id']}
    worker = StereoWorker()
    worker.set_model(Model())
    worker.submit({'frame_id': 1}, b'x')
    assert entered.wait(2)
    worker.invalidate()
    release.set()
    time.sleep(.05)
    assert worker.take_latest() is None
    worker.close()


def test_preview_default_and_explicit_ranging_only():
    """首次、切换、关相机、断开后都要实际检查后台匹配次数。"""
    from unittest.mock import Mock
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    ensure_app()
    w = StereoFishCameraWidget()
    w._result_timer.stop()
    try:
        assert not w._local_enabled and not w.worker.enabled
        w._stream_state, w._camera_state = 'connected', 'on'
        data = calibration()
        digest = hashlib.sha256(data).hexdigest()
        model = StereoCalculator(data, digest)
        model.left = Mock(wraps=model.left)
        model.right = Mock(wraps=model.right)
        model.wls = Mock(wraps=model.wls)
        w._source_descriptor = dict(width=512, height=48, sha256=digest)
        w._install_calibration_model(model)
        packet = cv2.imencode('.jpg', np.full((48, 512, 3), 80, np.uint8))[1].tobytes()

        def deliver(i, expected):
            w.worker.submit(dict(frame_id=i, calibration_sha256=digest), packet)
            deadline = time.monotonic() + 3
            while w._local_result is None or w._local_result['frame_id'] != i:
                w._poll_local_result()
                assert time.monotonic() < deadline, w.range_state_label.text()
                time.sleep(.002)
            assert w.ranging_on is expected and w.worker.enabled is expected
            assert ('计算' in w.range_state_label.text()) is expected
            assert (w._local_result['points'] is not None) is expected
            assert w.current_frame is not None

        for i in range(6):
            if i:
                w.range_btn.click()
            deliver(i, bool(i % 2))
            assert model.left.compute.call_count == model.right.compute.call_count == (i+1)//2
            assert model.wls.filter.call_count == (i+1)//2
        w._on_message('{"type":"camera","enabled":false}')
        w._on_message('{"type":"camera","enabled":true}')
        deliver(6, False)
        w.range_btn.click()
        w._install_calibration_model(model)
        deliver(7, False)
        w.range_btn.click()
        w._reset_remote_state()
        assert not w._local_enabled and not w.worker.enabled and not w.ranging_on
        assert model.left.compute.call_count == 3
    finally:
        w.close()


def test_widget_single_view_marker_save_and_no_board_depth(tmp_path):
    """Clicks use the shown snapshot, invalidate all coordinates, and save one eye."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    from PyQt5.QtCore import Qt, QPointF
    from PyQt5.QtGui import QMouseEvent
    app = ensure_app()
    widget = StereoFishCameraWidget()
    commands = []
    widget.stream_client.send_command = lambda command: commands.append(command) or True
    widget.set_fish_connection_available(True)
    widget._stream_state, widget._camera_state = 'connected', 'on'
    widget._local_model = object()
    widget._toggle_ranging()
    result = dict(frame_id=7, image=np.full((480, 640, 3), 60, np.uint8),
                  disparity=np.full((480, 640), 10, np.float32),
                  points=np.ones((480, 640, 3), np.float32), scale=1.0, offset=0.0,
                  compute_ms=10, metadata={})
    widget._local_result = result
    widget.show()
    app.processEvents()
    widget._render_local_result(record=True)
    left, top, width, height = widget.video_label.image_rectangle()
    point = QPointF(left+width*.5, top+height*.5)
    event = QMouseEvent(QMouseEvent.MouseButtonPress, point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(widget.video_label, event)
    assert widget._selected_point is not None
    assert '1.73' in widget.distance_label.text()
    path = tmp_path/'single.png'
    assert widget.save_snapshot(str(path)) == str(path)
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    assert image.shape == (480, 640, 3)
    assert np.any(image[:, :, 1] != image[:, :, 0]), 'Visible green marker missing'
    result['disparity'][:] = 0
    widget._render_local_result(record=False)
    assert widget.x_label.text() == 'X: --'
    assert widget.y_label.text() == 'Y: --'
    widget._toggle_ranging()
    assert widget._selected_point is None and widget._local_result is None
    assert widget.distance_label.text().endswith('--')
    assert widget.measure_point_label.text().endswith('--')
    assert not np.any(widget.current_frame[:, :, 1] != widget.current_frame[:, :, 0])
    assert '已关闭' in widget.range_state_label.text()
    assert not any(command.startswith(('RANGE_ON', 'SET_POINT')) for command in commands)
    widget._camera_state = 'turning_off'
    widget._clear_local_frames()
    widget._update_frame(image)
    assert widget.current_frame is None, 'Late frame resurrected a closing camera'
    widget.shutdown()
    widget.close()


def test_stereo_pair_render_right_eye_display_and_left_only_clicks():
    """Both eyes render side by side; only the left label turns clicks into measurements."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget, FAST_PREVIEW_LUT
    from PyQt5.QtCore import Qt, QPointF
    from PyQt5.QtGui import QMouseEvent
    app = ensure_app()
    widget = StereoFishCameraWidget()
    try:
        widget._stream_state, widget._camera_state = 'connected', 'on'
        widget._local_model = object()
        left_eye = np.full((480, 640, 3), 60, np.uint8)
        right_eye = np.full((480, 640, 3), 180, np.uint8)
        widget._local_result = dict(frame_id=9, image=left_eye, image_right=right_eye,
                                    disparity=None, points=None, scale=1.0, offset=0.0,
                                    compute_ms=1, metadata={})
        widget.show()
        app.processEvents()

        def mean_pixmap_red(label):
            """Sample one displayed pixmap on a sparse grid; returns mean red value."""
            image = label.pixmap().toImage()
            assert not image.isNull(), 'label must display a pixmap after rendering'
            total = count = 0
            for x in range(0, image.width(), 37):
                for y in range(0, image.height(), 37):
                    total += image.pixelColor(x, y).red()
                    count += 1
            return total/count

        widget._render_local_result(record=False)
        app.processEvents()
        assert abs(mean_pixmap_red(widget.video_label)-float(FAST_PREVIEW_LUT[60])) < 3
        assert abs(mean_pixmap_red(widget.video_label_right)-float(FAST_PREVIEW_LUT[180])) < 3
        # 右目仅显示：点击右画面不产生测点、不发测距命令
        right_rect = widget.video_label_right.image_rectangle()
        point = QPointF(right_rect[0]+right_rect[2]*.5, right_rect[1]+right_rect[3]*.5)
        event = QMouseEvent(QMouseEvent.MouseButtonPress, point,
                            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        app.sendEvent(widget.video_label_right, event)
        assert widget._selected_point is None
    finally:
        widget.shutdown()
        widget.close()


@pytest.mark.parametrize('width', [480, 720, 1100])
def test_stereo_pair_views_center_in_own_labels_without_horizontal_overflow(width):
    """Each eye centers in its own label; the pair fills the page with no overflow."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    app = ensure_app()
    widget = StereoFishCameraWidget()
    try:
        widget.resize(width, 760)
        widget.show()
        widget.video_label.set_frame(np.full((640, 480, 3), 120, np.uint8))
        widget.video_label_right.set_frame(np.full((640, 480, 3), 120, np.uint8))
        app.processEvents()
        app.processEvents()
        viewport = widget.page_scroll.viewport()
        assert widget.page_scroll.horizontalScrollBar().maximum() == 0
        # 左右两个画面并排铺满页面宽度，不再有整页水平方向的居中单画面
        left = widget.video_label.geometry()
        right = widget.video_label_right.geometry()
        assert left.right() < right.left()
        assert left.left() >= 0 and right.right() <= viewport.width()
        assert left.width() > 0 and abs(left.width()-right.width()) <= 2
        for label in (widget.video_label, widget.video_label_right):
            x, y, w, h = label.image_rectangle()
            rect = label.contentsRect()
            assert abs(x+w/2.-rect.center().x()) <= 2.
            assert abs(y+h/2.-rect.center().y()) <= 1.
    finally:
        widget.shutdown()
        widget.close()


def test_stereo_canvas_camera_on_resets_compact_and_adjustable_without_camera_commands():
    """Camera-on resets both canvases to the compact default; height changes stay display-only."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    app = ensure_app()
    widget = StereoFishCameraWidget()
    commands = []
    widget.stream_client.send_command = lambda command: commands.append(command) or True
    try:
        widget.resize(1100, 900)
        widget.show()
        frame = np.full((1280, 720, 3), 120, np.uint8)
        widget.video_label.set_frame(frame)
        widget.current_frame = frame
        app.processEvents()
        assert widget.video_height_input.value() == 320
        assert widget.video_label.height() == 320
        initial = widget.video_label.image_rectangle()
        # 双画面布局每个画面只占约半页宽，320 高下宽受限约 170px
        assert initial[2] >= 150
        assert abs(initial[2]/initial[3]-720/1280) < .003
        generation = widget.worker.generation
        widget.video_height_input.setValue(960)
        app.processEvents()
        enlarged = widget.video_label.image_rectangle()
        assert widget.video_label.height() == 960 and enlarged[2] > initial[2]
        assert abs(enlarged[2]/enlarged[3]-720/1280) < .003
        assert widget.video_label_right.height() == 960
        assert widget.current_frame is frame and widget.worker.generation == generation
        assert widget.page_scroll.verticalScrollBar().maximum() > 0
        widget.video_height_reset_btn.click()
        app.processEvents()
        assert widget.video_label.height() == 320
        assert widget.video_label_right.height() == 320 and not commands
        # 相机开启消息把画布复位到紧凑默认，左右两目同步
        widget.video_height_input.setValue(960)
        widget._stream_state = 'connected'
        widget._on_message('{"type": "camera", "enabled": true}')
        app.processEvents()
        assert widget.video_height_input.value() == 320
        assert widget.video_label.height() == 320
        assert widget.video_label_right.height() == 320
    finally:
        widget.close()


def test_canvas_resizing_keeps_click_mapping_and_source_snapshot_dimensions(tmp_path):
    """A larger display must not alter current-frame coordinates or PNG resolution."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    from PyQt5.QtCore import Qt, QPointF
    from PyQt5.QtGui import QMouseEvent
    app = ensure_app()
    widget = StereoFishCameraWidget()
    try:
        widget._stream_state, widget._camera_state = 'connected', 'on'
        widget._local_model = object()
        widget._toggle_ranging()
        widget._local_result = dict(frame_id=7, image=np.full((480, 640, 3), 90, np.uint8),
            disparity=np.full((480, 640), 10, np.float32), points=np.ones((480, 640, 3), np.float32),
            scale=1., offset=0., compute_ms=1., metadata={})
        widget.resize(1100, 900)
        widget.show()
        widget._render_local_result(record=True)
        points = []
        for height in (720, 960, 480):
            widget.video_height_input.setValue(height)
            app.processEvents()
            left, top, width, shown_height = widget.video_label.image_rectangle()
            event = QMouseEvent(QMouseEvent.MouseButtonPress,
                QPointF(left+width*.5, top+shown_height*.5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            app.sendEvent(widget.video_label, event)
            points.append(widget._selected_point)
            assert '1.73' in widget.distance_label.text()
            assert widget._local_result['frame_id'] == 7
        assert max(p[0] for p in points)-min(p[0] for p in points) <= 1
        assert max(p[1] for p in points)-min(p[1] for p in points) <= 1
        path = tmp_path/'native-single.png'
        widget.save_snapshot(str(path))
        assert cv2.imdecode(np.fromfile(path, np.uint8), 1).shape == (480, 640, 3)
    finally:
        widget.close()


def test_canvas_height_wheel_scrolls_page_without_changing_number():
    """Accidental scrolling over the new numeric editor must not resize the canvas."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    from PyQt5.QtCore import Qt, QPoint, QPointF
    from PyQt5.QtGui import QWheelEvent
    app = ensure_app()
    widget = StereoFishCameraWidget()
    try:
        widget.resize(700, 700)
        widget.show()
        app.processEvents()
        editor = widget.video_height_input
        editor.setFocus()
        event = QWheelEvent(QPointF(10, 10), QPointF(editor.mapToGlobal(QPoint(10, 10))),
            QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
        app.sendEvent(editor, event)
        app.processEvents()
        assert editor.value() == 320 and widget.video_label.height() == 320
        assert widget.page_scroll.verticalScrollBar().value() > 0
    finally:
        widget.close()


@pytest.mark.parametrize('width', [1100, 480])
def test_stereo_action_buttons_are_two_rows_without_page_overflow(width):
    """Connection and recording controls have separate rows, without a scrollbar."""
    from test_ui_state_machine import ensure_app
    from ui.stereo_camera_widget import StereoFishCameraWidget
    from PyQt5.QtCore import QPoint
    app = ensure_app()
    widget = StereoFishCameraWidget()
    try:
        widget.resize(width, 800)
        widget.show()
        app.processEvents()
        app.processEvents()
        buttons = [widget.connect_btn, widget.disconnect_btn, widget.cam_btn,
                   widget.record_btn, widget.snapshot_btn]
        centers = [button.mapTo(widget, button.rect().center()).y() for button in buttons]
        assert max(centers[:3])-min(centers[:3]) <= 1
        assert abs(centers[3]-centers[4]) <= 1 and centers[3] > centers[0]
        assert all(button.width() <= max(button.minimumWidth(), button.sizeHint().width())+2 for button in buttons)
        assert widget.page_scroll.horizontalScrollBar().maximum() == 0
        assert not widget.board_rec_btn.isVisible()
        assert not widget.cam_btn.isEnabled() and not widget.connect_btn.isEnabled()
        origin = widget.snapshot_btn.mapTo(widget.action_bar, QPoint())
        assert origin.x()+widget.snapshot_btn.width() <= widget.action_bar.width()
    finally:
        widget.close()
