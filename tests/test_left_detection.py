"""离线识别回归。可用本地双目录像对比 ONNX 和 Brackish PT 的预览流畅度。"""

import os
from pathlib import Path
import threading
import time

import cv2
import numpy as np
import pytest
from PyQt5.QtCore import Qt

from stereo.detection import decode, DetectionWorker, MAX_AGE
from test_ui_state_machine import ensure_app
from ui.stereo_camera_widget import StereoFishCameraWidget
from test_last_connection import windows


def wait_until(condition, timeout=2):
    app = ensure_app()
    end = time.perf_counter() + timeout
    while not condition():
        assert time.perf_counter() < end
        app.processEvents()
        time.sleep(.005)


@pytest.fixture
def view():
    ensure_app()
    widget = StereoFishCameraWidget()
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    widget._stream_state, widget._camera_state = 'connected', 'on'
    widget._fish_connection_available = True
    widget.resize(900, 720)
    yield widget
    widget.close()


def test_decode_labels_padding_and_per_class_nms():
    pred = np.zeros((1, 6, 20), np.float32)
    pred[0, :4, :3] = np.array([[320, 320, 320, 240]]).T
    pred[0, 4, :2] = [.95, .9]
    pred[0, 5, 2] = .85
    boxes = decode(pred, {0: "海星", 1: "自训类别"}, 0, 80, 640, 480)
    assert [b[4] for b in boxes] == ["海星", "自训类别"]
    assert boxes[0][:4] == pytest.approx([.25, .25, .5, .5])
    with pytest.raises(ValueError):
        decode(pred, {0: "鱼"}, 0, 80, 640, 480)
    with pytest.raises(ValueError):
        decode(pred.transpose(0, 2, 1), {}, 0, 80, 640, 480)


def test_worker_keeps_latest_and_rejects_stale_generation():
    started, release = threading.Event(), threading.Event()
    calls = []

    def factory(path):
        def run(frame):
            calls.append((path, frame))
            started.set()
            release.wait(2)
            return [frame]
        return run

    worker = DetectionWorker(factory)
    try:
        worker.configure("a")
        worker.submit(1, 30)
        assert started.wait(2)
        for i in range(2, 100):
            worker.submit(i, 30)
        release.set()
        wait_until(lambda: len(calls) == 2)
        assert calls == [("a", 1), ("a", 99)]
        release.clear()
        started.clear()
        worker.submit(100, 30)
        assert started.wait(2)
        worker.configure("b")
        release.set()
        worker.submit(101, 30)
        wait_until(lambda: len(calls) == 4)
        wait_until(lambda: (worker.take_latest() or {}).get("boxes") == [101])
        assert calls[-1] == ("b", 101)
    finally:
        release.set()
        worker.close()
        worker.thread.join(2)
        assert not worker.thread.is_alive()


def test_left_overlay_only_no_recording_or_measurement_changes(view, tmp_path, monkeypatch):
    seen, recorded, enhanced = [], [], []
    def model(frame):
        seen.append(frame.copy())
        return [(.1, .2, .4, .5, '测试鱼', .9)]

    monkeypatch.setattr('ui.detection_bar.DetectionWorker', lambda: DetectionWorker(lambda _: model))
    bar = view.detection
    assert not bar.enabled_box.isChecked() and bar.worker is None
    assert bar.rate.currentData() == 30
    bar._select_path(tmp_path / "测试.onnx")
    view.show()
    bar.enabled_box.click()
    view._record_frame = lambda a, b: recorded.append((a.copy(), b.copy()))
    view.single_frame_ready.connect(lambda f: enhanced.append(f.copy()))
    view._local_model = object()
    view._toggle_ranging()
    view._selected_point = (80, 80)
    view._local_result = dict(frame_id=1, image=np.zeros((240, 320, 3), np.uint8),
                              image_right=np.full((240, 320, 3), 255, np.uint8), disparity=None)
    view._render_local_result(record=True)
    wait_until(lambda: view.video_label.boxes)
    assert len(seen) == 1 and not seen[0].any()
    assert not view.video_label_right.boxes
    assert np.array_equal(recorded[0][0], view.current_frame)
    assert np.array_equal(enhanced[0], view.current_frame)
    assert (recorded[0][1] == 255).all()
    assert view.current_frame.any()  # 只有原有的测距标记
    saved = view.save_snapshot(str(tmp_path / 'image.png'))
    assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), 1), view.current_frame)
    with_boxes = view.video_label.grab().toImage()
    bar.enabled_box.click()
    assert not view.video_label.boxes
    assert view.video_label.grab().toImage() != with_boxes
    bar.enabled_box.click()
    view._render_local_result(record=True)
    wait_until(lambda: view.video_label.boxes)
    bar._select_path(tmp_path / '新权重.onnx')
    assert not view.video_label.boxes
    view._render_local_result(record=True)
    wait_until(lambda: view.video_label.boxes)
    view._clear_local_frames()
    assert not view.video_label.boxes
    view._reset_remote_state()
    assert not bar.enabled_box.isChecked()
    second = StereoFishCameraWidget()
    try:
        assert second.detection.models.currentData() == str(tmp_path / '新权重.onnx')
        assert not second.detection.enabled_box.isChecked()
    finally:
        second.close()


def test_pt_trust_is_content_bound(tmp_path):
    from stereo.detection import _pt_bytes, TrustRequired
    path = tmp_path / "Brackish-v8n.pt"
    path.write_bytes(b"invalid")
    with pytest.raises(TrustRequired) as ask:
        _pt_bytes(path, ())
    approved = str(ask.value)
    assert _pt_bytes(path, (approved,))[0].read() == b"invalid"
    path.write_bytes(b"changed")
    with pytest.raises(TrustRequired):
        _pt_bytes(path, (approved,))


def test_biology_classes():
    from stereo.detection import _biology_names
    assert _biology_names(["海参", "starfish"]) == {0: "海参", 1: "starfish"}
    for names in ([], {1: "fish"}, ["fish", "unknown"]):
        with pytest.raises(ValueError):
            _biology_names(names)


def test_custom_pt_prompt_cancel_remember_and_replace(view, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox
    from stereo.detection import _pt_bytes
    prompts = []
    responses = iter([QMessageBox.No, QMessageBox.Yes, QMessageBox.No])
    def answer(dialog):
        assert dialog.defaultButton() is dialog.button(QMessageBox.No)
        prompts.append(dialog.detailedText())
        return next(responses)
    class Bio:
        def __init__(self, path, trusted=()):
            _, self.digest = _pt_bytes(path, trusted)
    monkeypatch.setattr(QMessageBox, 'exec_', answer)
    monkeypatch.setattr('ui.detection_bar.DetectionWorker', lambda: DetectionWorker(Bio))
    path = tmp_path / "海参.pt"
    path.write_bytes(b"test")
    bar = view.detection
    bar._select_path(path)
    bar.enabled_box.click()
    wait_until(lambda: not bar.enabled_box.isChecked())
    assert not bar.trusted
    bar.enabled_box.click()
    wait_until(lambda: bar.trusted)
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    bar.enabled_box.click()
    second = StereoFishCameraWidget()
    try:
        restored = second.detection
        restored.enabled_box.click()
        wait_until(lambda: restored.device)
        assert len(prompts) == 2
        restored.enabled_box.click()
        path.write_bytes(b"new")
        restored.enabled_box.click()
        wait_until(lambda: not restored.enabled_box.isChecked())
        assert len(prompts) == 3 and prompts[-1] != prompts[0]
    finally:
        second.close()


@pytest.mark.skipif(not os.getenv("GS_TEST_BRACKISH_PT"), reason="可选：本机生物权重新摘要确认和预热")
def test_native_biology_approval(view, tmp_path, monkeypatch):
    """仅改变本机生物模型副本的 ZIP 备注，测试新摘要的实际加载与复用。"""
    import shutil
    import zipfile
    from PyQt5.QtWidgets import QMessageBox
    from stereo.detection import MODEL_DIR
    path = tmp_path / "测试生物.pt"
    shutil.copyfile(MODEL_DIR / "Brackish-v8n.pt", path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.comment = b"test approved biology model"
    prompts = []
    def confirm(dialog):
        prompts.append(dialog.detailedText())
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "exec_", confirm)
    bar = view.detection
    bar._select_path(path)
    bar.enabled_box.click()
    wait_until(lambda: bar.device or not bar.enabled_box.isChecked(), 50)
    assert bar.device and len(prompts) == 1 and bar.trusted, bar.status.toolTip()
    assert bar.device == "GPU" or not os.getenv("GS_REQUIRE_GPU")
    bar.submit(np.zeros((480, 640, 3), np.uint8))
    wait_until(lambda: bar.last_stamp, 3)
    bar.enabled_box.click()


def test_error_reaches_system_log(windows, tmp_path):
    w = windows[0]("dual")
    bar = w.video_widget.detection
    bar._select_path(tmp_path / "missing.pt")
    bar.enabled_box.click()
    wait_until(lambda: not bar.enabled_box.isChecked())
    for text in (w.info_text.toPlainText(), (tmp_path/'logs/groundstation_dual.log').read_text(encoding='utf-8')):
        assert "missing.pt" in text and "找不到识别权重" in text


def test_both_formats_listed_and_legacy_selection_restored(tmp_path, monkeypatch):
    from ui import detection_bar
    from PyQt5.QtCore import QSettings
    from PyQt5.QtWidgets import QLabel
    monkeypatch.setattr(detection_bar, "MODEL_DIR", tmp_path)
    for name in ("a.onnx", "b.onnx", "b.pt"):
        (tmp_path / name).touch()
    settings = QSettings(str(tmp_path / "weights.ini"), QSettings.IniFormat)
    settings.setValue("stereo/detection_onnx", str(tmp_path / "b.onnx"))
    ensure_app()
    label = QLabel()
    label.set_boxes = lambda _: None
    bar = detection_bar.DetectionBar(settings, label)
    assert bar.models.currentText() == "b.onnx"
    bar.models.setCurrentIndex(bar.models.findText("b.pt"))
    restored = detection_bar.DetectionBar(settings, label)
    assert restored.models.currentText() == "b.pt"
    assert not restored.enabled_box.isChecked() and restored.worker is None


def test_invalid_model_does_not_stop_preview(view, tmp_path):
    bar = view.detection
    bar._select_path(tmp_path / 'missing.onnx')
    bar.enabled_box.click()
    wait_until(lambda: not bar.enabled_box.isChecked())
    assert "失败" in bar.status.text() and bar.status.toolTip()
    image = np.zeros((20, 20, 3), np.uint8)
    view._update_frame(image)
    assert view.current_frame is image and not view.video_label.boxes


def test_cuda_startup_failure_is_visible_and_cpu_continues(view, tmp_path, monkeypatch):
    """无 CUDA 时仍能预览，明确标记 CPU，不伪报 GPU 帧率。"""
    from stereo import detection
    path = tmp_path / "test.onnx"
    path.touch()

    def fail(self, path):
        raise RuntimeError("CUDA unavailable")

    class CPU:
        device = "CPU"

        def __init__(self, path):
            pass

        def __call__(self, frame):
            return []

    monkeypatch.setattr(detection.CudaDetector, "__init__", fail)
    monkeypatch.setattr(detection, "YoloDetector", CPU)
    bar = view.detection
    bar._select_path(path)
    bar.enabled_box.click()
    view._update_frame(np.zeros((20, 20, 3), np.uint8))
    wait_until(lambda: bar.last_stamp)
    assert bar.enabled_box.isChecked()
    assert "CPU" in bar.status.text() and "CUDA unavailable" in bar.status.toolTip()
    bar.enabled_box.click()
    assert not bar.device and not bar.status.toolTip()


@pytest.mark.skipif(not os.getenv('GS_DETECTION_VIDEO'), reason="可选：本机双目录像和检测模型")
def test_native_replay(view):
    """定速投递 30 FPS 的左右目，测显示提交周期；不连接板端，不执行测距。"""
    from stereo.detection import MODEL_DIR
    app = ensure_app()
    cap = cv2.VideoCapture(os.environ["GS_DETECTION_VIDEO"])
    frames = []
    for i in range(20):
        ok, pair = cap.read()
        if not ok:
            break
        a, b = np.hsplit(pair, 2)
        frames.append(dict(frame_id=i, image=a, image_right=b, disparity=None))
    cap.release()
    assert frames
    bar = view.detection
    view.show()
    app.processEvents()
    view.page_scroll.ensureWidgetVisible(view.video_label)
    modes = ["off", "Brackish-v8n.onnx", "Brackish-v8s.onnx"]
    if os.getenv("GS_TEST_BRACKISH_PT"):
        modes.extend(["Brackish-v8n.pt", "Brackish-v8s.pt", "Brackish-v8n.onnx"])
    for mode in modes:
        if mode != "off":
            bar._select_path(MODEL_DIR / mode)
            bar.enabled_box.setChecked(True)
            assert not view.video_label.boxes
            def ready():
                if bar.device or not bar.enabled_box.isChecked():
                    return True
                view._local_result = frames[0]
                view._render_local_result(record=True)
                return False
            wait_until(ready, 50)
            print("device", bar.device, bar.status.toolTip())
            if os.getenv("GS_REQUIRE_GPU"):
                assert bar.device == "GPU", bar.status.toolTip()
        stamps, results, hits = [], set(), 0
        start = time.perf_counter()
        warmup = [start]
        prev = -1
        while time.perf_counter() - start < 7:
            app.processEvents()
            now = time.perf_counter()
            if bar.last_stamp and bar.last_stamp >= start + 1:
                results.add(bar.last_stamp)
            tick = int((now-start)*30)
            if tick == prev:
                time.sleep(.001)
                continue
            prev = tick
            view._local_result = frames[tick % len(frames)]
            view._render_local_result(record=True)
            if tick < 30:
                warmup.append(time.perf_counter())
            elif tick < 210:
                stamps.append(time.perf_counter())
                if view.video_label.boxes:
                    hits += 1
        assert not view.video_label_right.boxes
        intervals = np.diff(stamps)*1000
        print(mode, "preview", len(stamps)/6, "detection", len(results)/6,
              "p95/max ms", np.percentile(intervals, 95), max(intervals), "hits", hits,
              "warmup max ms", max(np.diff(warmup))*1000)
        if mode != "off":
            assert results and hits, bar.status.toolTip()
            if os.getenv("GS_DETECTION_OUTPUT") and view.video_label.boxes:
                path = Path(os.environ["GS_DETECTION_OUTPUT"]) / (mode + "-end.png")
                assert view.grab().save(str(path))
            if mode == modes[-1]:
                wait_until(lambda: not view.video_label.boxes, MAX_AGE+1)


@pytest.mark.skipif(not os.getenv("GS_DETECTION_VIDEO"), reason="可选：本机测距与推理并行负载")
@pytest.mark.parametrize("ranging", [False, True])
def test_parallel_ranging_replay(view, ranging):
    """同一段视频走真实 JPEG、SGBM/WLS 和 Qt 定时器；单位映射只用于压测。"""
    import hashlib
    from stereo.calculation import StereoCalculator
    from stereo.detection import MODEL_DIR
    from test_npz_selection import npz_bytes

    app = ensure_app()
    cap = cv2.VideoCapture(os.environ["GS_DETECTION_VIDEO"])
    packets = []
    for _ in range(20):
        ok, pair = cap.read()
        if not ok:
            break
        packets.append(cv2.imencode(".jpg", pair)[1].tobytes())
    cap.release()
    assert packets
    params = npz_bytes(640, 480)
    digest = hashlib.sha256(params).hexdigest()
    view._local_model = StereoCalculator(params, digest)
    view.worker.set_model(view._local_model)
    if ranging:
        view._toggle_ranging()
    view.show()
    app.processEvents()
    view.page_scroll.ensureWidgetVisible(view.video_label)
    bar = view.detection
    bar._select_path(MODEL_DIR / "Brackish-v8n.onnx")
    stamps = []
    view.single_frame_ready.connect(lambda _: stamps.append(time.perf_counter()))
    for enabled in (False, True):
        bar.enabled_box.setChecked(enabled)
        if enabled:
            wait_until(lambda: bar.device or not bar.enabled_box.isChecked(), 35)
            print("device", bar.device, bar.status.toolTip())
            if os.getenv("GS_REQUIRE_GPU"):
                assert bar.device == "GPU", bar.status.toolTip()
        stamps.clear()
        results = set()
        start = time.perf_counter()
        prev = -1
        while time.perf_counter() - start < 7:
            app.processEvents()
            if bar.last_stamp and bar.last_stamp >= start+1:
                results.add(bar.last_stamp)
            tick = int((time.perf_counter()-start)*30)
            if tick != prev:
                view.worker.submit(dict(frame_id=tick, calibration_sha256=digest),
                                   packets[tick % len(packets)])
                prev = tick
            time.sleep(.001)
        measured = [t for t in stamps if t >= start+1]
        assert measured and view.ranging_on == ranging and bool(results) == enabled
        print("SGBM", ranging, "enabled", enabled, "preview", len(measured)/6, "detection", len(results)/6,
              "p95 ms", np.percentile(np.diff(measured)*1000, 95))
