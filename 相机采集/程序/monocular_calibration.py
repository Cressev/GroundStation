# -*- coding: utf-8 -*-
"""全局单目摄像头：内参 + 相对棋盘平面的外参。

依赖：pip install opencv-python numpy scipy
直接运行：python monocular_calibration.py
更换摄像头：python monocular_calibration.py --camera 1
现有照片：python monocular_calibration.py --images "F:/动力学模型/标定/内参照片"
只拍照供 MATLAB 使用：python monocular_calibration.py --capture-only
已有本脚本内参，只重新计算外参：python monocular_calibration.py --extrinsics-only

1. 棋盘默认9×12格，对应8×11个内角点；每格20 mm。
   默认请求本机驱动已公布的最高分辨率2592×1944、MJPG、30fps，按原图尺寸核验。
2. S 拍摄棋盘原图，建议 20~30 张，覆盖画面各处并改变倾角；Enter 结束采集。
3. 固定相机位置、焦距和分辨率，把棋盘水平固定在鱼的观测高度，完整露出棋盘。
   自动检测88个内角点；Enter冻结识别结果，再Enter确认计算，R重新拍摄。
   不手点四角，不输入相机高度或板外形尺寸；尺度来自每格20 mm。
   原点为预览中O内角点，+X沿8点方向，+Y沿11点方向；不是自动确定的水池角点。
4. 结果窗口点击两点可看米制距离、方向角；V 输入独立实测长度检查精度。

仅创建本目录下的参数 JSON、外参原图和必要的棋盘照片，不改 rect 原工程。
输出 monocular_calibration.json；R、t 的方向为 X_camera = R @ X_world + t。
02 视频识别会自动读取此文件，不需要手填mm/像素；照片、视频须同尺寸和同相机设置。
H_undistorted_pixel_to_world_xy 作用于去畸变像素，不能直接乘原始像素。
这不是三维跟踪程序。透过水面观察时，结果是该高度的平面近似；换深度须验证。
相机移动、调焦、改变水位/介质/分辨率后需要重新验证或标定。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import threading
import queue
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path

import cv2
import numpy as np


# ---------- 只需按实物调整这些默认值 ----------
CAMERA_ID = 0
PATTERN_SIZE = (8, 11)  # 横向、纵向“内角点数”，不是方格数。
SQUARE_SIZE_MM = 20.0
MIN_VIEWS = 12
BASE_DIR = Path(__file__).resolve().parent
MAX_DISPLAY_SIZE = (1280, 760)
# 本机 LRCP 0G05B10 的驱动模式见“全局摄像头_分辨率与帧率.txt”。
# 最高按像素总数选择2592×1944；30fps为请求值，非实测持续帧率。
MAX_CAPTURE_SIZE = (2592, 1944)
REQUESTED_FPS = 30.0


def save_json(path, data):
    """替换整个 JSON，保留双精度，不从截图/格式化文本复制标定参数。"""
    path = Path(path)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def read_image(path):
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def write_image(path, frame):
    ok, encoded = cv2.imencode(Path(path).suffix, frame)
    if not ok:
        raise RuntimeError(f"无法编码照片：{path}")
    encoded.tofile(str(path))  # 支持中文目录。


class FFmpegCamera:
    def __init__(self, executable, device, width, height):
        self.width, self.height = width, height
        self.process = subprocess.Popen(
            [str(executable), '-nostdin', '-hide_banner', '-loglevel', 'error',
             '-f', 'dshow', '-video_size', f'{width}x{height}', '-framerate', str(int(REQUESTED_FPS)),
             '-vcodec', 'mjpeg', '-i', 'video=' + device, '-an', '-pix_fmt', 'bgr24',
             '-vf', 'fps=15', '-f', 'rawvideo', 'pipe:1'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.condition = threading.Condition()
        self.latest = None
        self.sequence = 0
        self.delivered = 0
        self.finished = False
        self.reader = threading.Thread(target=self._read_frames, daemon=True)
        self.reader.start()

    def _read_frames(self):
        size = self.width * self.height * 3
        try:
            while True:
                data = self.process.stdout.read(size)
                if len(data) != size:
                    break
                frame = np.frombuffer(data, dtype=np.uint8).reshape(self.height, self.width, 3)
                with self.condition:
                    self.latest = frame
                    self.sequence += 1
                    self.condition.notify_all()
        finally:
            with self.condition:
                self.finished = True
                self.condition.notify_all()

    def read(self):
        with self.condition:
            ready = self.condition.wait_for(lambda: self.sequence > self.delivered or self.finished, timeout=10)
            if not ready or self.sequence == self.delivered:
                return False, None
            self.delivered = self.sequence
            return True, self.latest

    def poll_frame(self):
        """Nonblocking latest-frame access for UI loops."""
        with self.condition:
            if self.sequence > self.delivered:
                self.delivered = self.sequence
                return self.latest
            if self.finished:
                raise RuntimeError("摄像头读取中断。")
            return None

    def get(self, prop):
        # FFmpeg does not provide a reliable measured capture FPS through this pipe.
        return 0.0

    def release(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.reader.join(timeout=5)
        self.process.stdout.close()


def open_camera(camera_id, width=0, height=0, expected_size=None):
    if os.name == 'nt':
        width, height = expected_size or ((width, height) if width or height else MAX_CAPTURE_SIZE)
        if not width or not height or min(width, height) <= 0:
            raise ValueError('采集宽高必须同时为正数')
        bundled = list((Path(__file__).resolve().parent / '_deps' / 'imageio_ffmpeg' / 'binaries').glob('ffmpeg*.exe'))
        executable = str(bundled[0]) if bundled else shutil.which('ffmpeg')
        if not executable:
            raise RuntimeError('未找到 FFmpeg，无法以 MJPG 采集。')
        listing = subprocess.run([executable, '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.decode('utf-8', errors='replace')
        devices = re.findall(r'Alternative name "([^"]+)"', listing.split(' (audio)')[0])
        if camera_id < 0 or camera_id >= len(devices):
            raise ValueError(f'找不到摄像头编号 {camera_id}，FFmpeg 找到 {len(devices)} 个视频设备。')
        cap = FFmpegCamera(executable, devices[camera_id], int(width), int(height))
        ok, frame = cap.read()
        if not ok:
            cap.release()
            raise RuntimeError('MJPG 相机读取失败，请检查相机是否被占用以及是否支持请求的分辨率。')
        print(f'摄像头 {camera_id}，实际分辨率 {frame.shape[1]}×{frame.shape[0]}；FFmpeg MJPG，帧率请求 {REQUESTED_FPS:g} fps（非实测）。')
        return cap, frame
    backend = cv2.CAP_ANY
    cap = cv2.VideoCapture(camera_id, backend)
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"无法打开摄像头 {camera_id}，请修改 CAMERA_ID 或使用 --camera 1。")
    if expected_size is not None:
        width, height = expected_size
    elif not width and not height:
        width, height = MAX_CAPTURE_SIZE
    if not width or not height or min(width,height)<=0:
        cap.release();raise ValueError('采集宽高必须同时为正数')
    requested=(int(width),int(height))
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, requested[0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, requested[1])
    cap.set(cv2.CAP_PROP_FPS, REQUESTED_FPS)
    ok, frame = cap.read()
    if not ok or frame is None:
        cap.release()
        raise RuntimeError("摄像头已打开，但无法读取画面。")
    actual = (frame.shape[1], frame.shape[0])
    print(f"摄像头 {camera_id}，实际分辨率 {actual[0]}×{actual[1]}，使用整幅单目画面。")
    if actual != requested:
        cap.release()
        raise ValueError(f"实际画面 {actual} 与请求尺寸 {requested} 不符，未按低分辨率继续标定。检查相机编号、占用和MJPG模式。")
    fourcc=int(cap.get(cv2.CAP_PROP_FOURCC))
    fmt=''.join(chr((fourcc>>(8*j))&255) for j in range(4))
    print(f'传输格式回读 {fmt!r}；帧率请求 {REQUESTED_FPS:g}，驱动回读 {cap.get(cv2.CAP_PROP_FPS):g} fps（不是实测持续帧率）。')
    return cap, frame


def next_frame(cap, expected_size):
    ok, frame = cap.read()
    if not ok or frame is None:
        raise RuntimeError("摄像头读取中断。")
    if (frame.shape[1], frame.shape[0]) != tuple(expected_size):
        raise ValueError("采集中分辨率发生变化，请重新标定。")
    return frame


def show_image(window, frame, lines=()):
    scale = min(1.0, MAX_DISPLAY_SIZE[0] / frame.shape[1], MAX_DISPLAY_SIZE[1] / frame.shape[0])
    out = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame.copy()
    for i, line in enumerate(lines):
        y = 25 + i * 26
        cv2.putText(out, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 0, 0), 4)
        cv2.putText(out, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 255, 255), 1)
    cv2.imshow(window, out)
    return scale


def object_points(pattern_size, square_m):
    cols, rows = pattern_size
    if cols < 3 or rows < 3 or square_m <= 0 or not np.isfinite(square_m):
        raise ValueError("内角点至少3×3；方格边长必须为有限正数。")
    points = np.zeros((cols * rows, 3), np.float32)
    points[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2) * square_m
    return points


def detect_corners(frame, pattern_size):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    enhanced = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray)
    ok, corners = cv2.findChessboardCornersSB(enhanced, pattern_size, cv2.CALIB_CB_ACCURACY)
    if not ok:
        ok, corners = cv2.findChessboardCorners(
            enhanced, pattern_size, cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE)
        if ok:
            corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1),
                                      (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 50, 1e-4))
    if not ok:
        return None
    corners = corners.reshape(-1, 1, 2).astype(np.float32)
    if corners[0, 0, 1] > corners[-1, 0, 1]:
        corners = corners[::-1].copy()
    return corners


class PhotoWriter:
    """Two writers, four queued frames; retain only completed atomic PNG files."""
    def __init__(self, folder, workers=2, capacity=4):
        self.folder = Path(folder)
        self.jobs = queue.Queue(maxsize=capacity)
        self.done = queue.Queue()
        self.accepted = 0
        self.completed = 0
        self.paths = []
        self.errors = []
        self.closed = False
        self.threads = [threading.Thread(target=self._work, daemon=True) for _ in range(workers)]
        for thread in self.threads:
            thread.start()

    def _work(self):
        while True:
            job = self.jobs.get()
            try:
                if job is None:
                    return
                path, image = job
                temporary = path.with_name(path.stem + '.writing.png')
                try:
                    write_image(temporary, image)
                    os.replace(temporary, path)
                    self.done.put((path, None))
                except Exception as exc:
                    self.done.put((path, exc))
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
            finally:
                self.jobs.task_done()

    def submit(self, frame):
        if self.closed:
            raise RuntimeError('图片写入已结束。')
        # Called only by the UI thread. Full queues reject a new request explicitly.
        if self.jobs.full():
            return False
        path = self.folder / f'image_{self.accepted+1:03d}.png'
        self.jobs.put_nowait((path, frame.copy()))
        self.accepted += 1
        return True

    def collect(self):
        while True:
            try:
                path, error = self.done.get_nowait()
            except queue.Empty:
                break
            self.completed += 1
            if error is None:
                self.paths.append(path)
                print(f'已保存：{path}', flush=True)
            else:
                self.errors.append(f'{path.name}: {error}')

    @property
    def pending(self):
        return self.accepted - self.completed

    def close(self):
        if self.closed:
            return
        self.closed = True
        for _ in self.threads:
            self.jobs.put(None)
        for thread in self.threads:
            thread.join()
        self.collect()


def capture_images(cap, frame):
    folder = BASE_DIR / "内参照片" / datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True, exist_ok=False)
    writer = PhotoWriter(folder)
    size = (frame.shape[1], frame.shape[0])
    window = "1 - intrinsic images"
    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
    print("内参采集：S拍照（后台保存），Enter结束并等待写完，Q/Esc取消。建议20~30张不同位置和倾角。", flush=True)
    finishing = False
    cancelled = False
    last_frame = time.monotonic()
    last_draw = 0.0
    try:
        while True:
            writer.collect()
            if writer.errors:
                raise RuntimeError('图片保存失败：' + '; '.join(writer.errors))
            now = time.monotonic()
            if now - last_draw >= 1/15:
                mode = 'Saving remaining photos...' if finishing else 'S: photo | Enter: finish | Q: cancel'
                show_image(window, frame, [f"Saved: {len(writer.paths)} | Pending: {writer.pending}", mode])
                last_draw = now
            key = cv2.waitKey(10) & 0xFF
            try:
                closed = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1
            except cv2.error:
                closed = True
            if closed:
                raise KeyboardInterrupt
            if key in (ord('q'), ord('Q'), 27):
                finishing = True
                cancelled = True
            elif key in (10, 13):
                finishing = True
            elif key in (ord('s'), ord('S')) and not finishing:
                if not writer.submit(frame):
                    print('图片保存队列已满，本次拍照未接收；请等待写入后再按S。', flush=True)
            if finishing:
                if writer.pending == 0:
                    if cancelled:
                        raise KeyboardInterrupt
                    return sorted(writer.paths)
                continue
            if hasattr(cap, 'poll_frame'):
                new_frame = cap.poll_frame()
                if new_frame is not None:
                    if (new_frame.shape[1], new_frame.shape[0]) != size:
                        raise ValueError('采集中分辨率发生变化，请重新标定。')
                    frame = new_frame
                    last_frame = time.monotonic()
                elif time.monotonic() - last_frame > 10:
                    raise RuntimeError('相机超过10秒无新画面，请检查连接。')
            else:
                frame = next_frame(cap, size)
    finally:
        writer.close()
        try:
            cv2.destroyWindow(window)
            cv2.waitKey(1)
        except cv2.error:
            pass


def validate_intrinsics(K, dist, image_size):
    K = np.asarray(K, np.float64)
    dist = np.asarray(dist, np.float64).reshape(-1)
    size = np.asarray(image_size, np.float64).reshape(-1)
    if K.shape != (3, 3) or not np.isfinite(K).all() or K[0, 0] <= 0 or K[1, 1] <= 0:
        raise ValueError("K必须是有限的3×3针孔相机内参，fx、fy必须为正。")
    if not np.allclose(K[2], [0, 0, 1]) or abs(K[0, 1]) > 1e-8 or abs(K[1, 0]) > 1e-8:
        raise ValueError("K矩阵方向不正确或含非零skew；请导出零skew的OpenCV格式内参。")
    if len(dist) not in (4, 5, 8, 12, 14) or not np.isfinite(dist).all():
        raise ValueError("畸变参数应为OpenCV针孔模型顺序，不能把鱼眼模型参数直接传入。")
    if size.shape != (2,) or not np.isfinite(size).all() or np.any(size <= 0) or not np.allclose(size, np.round(size)):
        raise ValueError("image_size必须为正整数[width,height]，不是[height,width]。")
    return K, dist, tuple(int(x) for x in size)


def fit_intrinsics(paths, pattern_size, square_m):
    board = object_points(pattern_size, square_m)
    corners_list, used, size = [], [], None
    def detect_path(path):
        frame = read_image(path)
        if frame is None:
            return path, None, None
        current_size = (frame.shape[1], frame.shape[0])
        return path, current_size, detect_corners(frame, pattern_size)
    workers = 2 if (os.cpu_count() or 1) >= 4 else 1
    print(f'正在识别 {len(paths)} 张照片，后台并行任务数 {workers}……', flush=True)
    previous_threads = cv2.getNumThreads()
    cv2.setNumThreads(1)  # Avoid each detector also spawning a full CPU pool.
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for index, (path, current_size, corners) in enumerate(pool.map(detect_path, paths), 1):
                if current_size is None:
                    print(f'跳过无法读取的图片：{path.name}', flush=True)
                    continue
                if size is None:
                    size = current_size
                if current_size != size:
                    raise ValueError(f'内参照片尺寸混杂：{path.name}是{current_size}，预期{size}。')
                print(f"[{index}/{len(paths)}] {path.name}：{'检测成功' if corners is not None else '未检测到完整棋盘'}", flush=True)
                if corners is not None:
                    corners_list.append(corners)
                    used.append(str(path))
    finally:
        cv2.setNumThreads(previous_threads)
    if len(used) < MIN_VIEWS:
        raise ValueError(f"只有{len(used)}张有效照片，至少需要{MIN_VIEWS}张。核对内角点数和清晰度。")
    rms, K, dist, rvecs, tvecs = cv2.calibrateCamera(
        [board.copy() for _ in used], corners_list, size, None, None,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-9))
    validate_intrinsics(K, dist, size)
    errors = []
    for image_points, rv, tv in zip(corners_list, rvecs, tvecs):
        projected = cv2.projectPoints(board, rv, tv, K, dist)[0]
        errors.append(float(np.sqrt(np.mean(np.sum((projected - image_points) ** 2, axis=2)))))
    print(f"内参标定完成：{len(used)}张，RMS={rms:.4f}px。")
    if rms > 1.5:
        print("提示：重投影误差偏大，请检查虚焦、反光和棋盘平整度；后面还需独立测距验证。")
    return {
        "source": "OpenCV monocular chessboard calibration", "K": K.tolist(),
        "dist": dist.reshape(-1).tolist(), "image_size_wh": list(size),
        "pixel_origin": "OpenCV upper-left pixel center (0,0)",
        "pattern_size_inner_corners": list(pattern_size), "square_size_m": square_m,
        "rms_px": float(rms), "per_view_rmse_px": errors, "images": used,
    }


def positive_number(value, prompt):
    if value is None:
        value = float(input(prompt).strip())
    value = float(value)
    if not np.isfinite(value) or value <= 0:
        raise ValueError("实测长度必须为有限正数，单位米。")
    return value


def fit_extrinsics(image_points, world_points, K, dist):
    """原始像素输入；先去畸变求平面映射，同时用PnP求世界到相机的位姿。"""
    image_points = np.asarray(image_points, np.float64).reshape(-1, 2)
    world_points = np.asarray(world_points, np.float64).reshape(-1, 3)
    if len(image_points) < 4 or len(image_points) != len(world_points):
        raise ValueError("至少需要四组一一对应的平面点。")
    if not np.isfinite(image_points).all() or not np.isfinite(world_points).all():
        raise ValueError("坐标不能包含NaN或无穷。")
    if not np.allclose(world_points[:, 2], 0):
        raise ValueError("棋盘世界点必须在Z=0平面。")
    if np.linalg.matrix_rank(world_points[:, :2] - world_points[0, :2]) < 2:
        raise ValueError("棋盘世界点不能共线。")
    hull = cv2.convexHull(image_points.astype(np.float32).reshape(-1, 1, 2))
    if abs(cv2.contourArea(hull)) < 100:
        raise ValueError("棋盘在画面中太小或角点退化，请靠近并清晰拍摄。")
    undistorted = cv2.undistortPoints(image_points.reshape(-1, 1, 2), K, dist, P=K).reshape(-1, 2)
    H, _ = cv2.findHomography(undistorted, world_points[:, :2], 0)
    if H is None or not np.isfinite(H).all() or abs(np.linalg.det(H)) < 1e-14:
        raise ValueError("平面映射退化，请重新拍摄棋盘。")
    candidates = []
    for method in (cv2.SOLVEPNP_IPPE, cv2.SOLVEPNP_ITERATIVE):
        try:
            answer = cv2.solvePnPGeneric(world_points, image_points, K, dist, flags=method)
            if not answer[0]:
                continue
            for rv, tv in zip(answer[1], answer[2]):
                if not np.isfinite(rv).all() or not np.isfinite(tv).all():
                    continue
                rv, tv = cv2.solvePnPRefineLM(world_points, image_points, K, dist, rv.copy(), tv.copy())
                R = cv2.Rodrigues(rv)[0]
                if np.any((R @ world_points.T + tv.reshape(3, 1))[2] <= 0):
                    continue
                projected = cv2.projectPoints(world_points, rv, tv, K, dist)[0].reshape(-1, 2)
                error = float(np.sqrt(np.mean(np.sum((projected - image_points) ** 2, axis=1))))
                if np.isfinite(error):
                    candidates.append((error, rv, tv, R))
        except cv2.error:
            continue
    if not candidates:
        raise ValueError("没有有效正深度外参解，请检查棋盘格尺寸、内参和摄像头分辨率。")
    error, rv, tv, R = min(candidates, key=lambda row: row[0])
    return {
        "world_unit": "m", "calibration_plane_z_m": 0.0,
        "axes": "First detected inner corner O is origin; +X follows board columns; +Y follows board rows; +Z follows right-hand rule. See saved corner overlay.",
        "pose_convention": "X_camera = R_world_to_camera @ X_world + t_world_to_camera_m",
        "R_world_to_camera": R.tolist(), "t_world_to_camera_m": tv.reshape(3).tolist(),
        "rvec_world_to_camera_rad": rv.reshape(3).tolist(),
        "R_camera_to_world": R.T.tolist(), "camera_center_world_m": (-R.T @ tv).reshape(3).tolist(),
        "H_undistorted_pixel_to_world_xy": H.tolist(),
        "image_points_raw_px": image_points.tolist(), "world_points_m": world_points.tolist(),
        "pose_reprojection_rmse_px": error,
        "independent_distance_checks": [],
        "scope": "Known-height plane only. Through-water pose is an apparent pinhole fit, not a refraction-corrected physical 3D pose.",
        "quality_note": "Fitted chessboard corners are not independent validation. Verify another measured length; planar pose may have ambiguous solutions.",
    }


def draw_board_axes(view, corners, pattern_size):
    cv2.drawChessboardCorners(view, pattern_size, corners, True)
    cols, rows = pattern_size
    for label, index in (("O", 0), ("+X", cols - 1), ("+Y", (rows - 1) * cols)):
        px = tuple(np.rint(corners[index, 0]).astype(int))
        cv2.circle(view, px, 6, (0, 0, 255), -1)
        cv2.putText(view, label, (px[0] + 8, px[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, .65, (0, 0, 255), 2)


def capture_board_pose(cap, frame, pattern_size):
    window = "2 - automatic chessboard extrinsics"
    size = (frame.shape[1], frame.shape[0])
    corners, frozen = None, False
    # Full-resolution corner detection can take seconds on a non-board image.
    # Keep it off the HighGUI thread; retain the matching frame with each result.
    import queue
    results = queue.Queue(maxsize=1)
    detecting = False
    detected_frame = None
    def detect_one(snapshot):
        try:
            result = (detect_corners(snapshot, pattern_size), snapshot, None)
        except Exception as exc:
            result = (None, snapshot, exc)
        results.put(result)
    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
    count = pattern_size[0] * pattern_size[1]
    print(f"外参：自动识别{pattern_size[0]}×{pattern_size[1]}={count}个内角点，无需鼠标选点。")
    print("保持棋盘静止、露出全部角点。识别结果可能需要数秒；Enter冻结，再Enter确认；R重拍，Q取消。")
    try:
        while True:
            if not frozen:
                try:
                    corners, detected_frame, error = results.get_nowait()
                    detecting = False
                    if error is not None:
                        raise RuntimeError(f"棋盘识别出错：{error}") from error
                except queue.Empty:
                    pass
                if not detecting:
                    detecting = True
                    threading.Thread(target=detect_one, args=(frame.copy(),), daemon=True).start()
            view = (detected_frame if frozen else frame).copy()
            # Only display detections over their own source frame, never over a newer frame.
            if frozen and corners is not None:
                draw_board_axes(view, corners, pattern_size)
            show_image(window, view, [
                f"{'FROZEN' if frozen else 'LIVE'} | detected: {count if corners is not None else 0}/{count}",
                "Hold board still | Enter: freeze / accept | R: retry | Q: cancel"])
            key = cv2.waitKey(20) & 0xFF
            try:
                closed = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1
            except cv2.error:
                closed = True
            if closed or key in (27, ord("q"), ord("Q")):
                raise KeyboardInterrupt
            if key in (ord("r"), ord("R")):
                frozen = False
                corners = None
                detected_frame = None
            elif key in (10, 13):
                if corners is None:
                    print("尚未识别到完整棋盘：请保持棋盘静止，检查格数、光线和遮挡；可按Q取消。", flush=True)
                elif not frozen:
                    frozen = True
                    print(f"已冻结识别时的原图，识别到{count}个内角点。Enter计算并保存外参，R重拍。", flush=True)
                else:
                    return corners.reshape(-1, 2).astype(np.float64), detected_frame.copy()
            if not frozen:
                frame = next_frame(cap, size)
    finally:
        try:
            cv2.destroyWindow(window)
            cv2.waitKey(1)
        except cv2.error:
            pass


def pixel_to_world(pixel_xy, calibration):
    """后续跟踪鱼时调用此函数：原始图像像素 -> 标定平面米制XY。"""
    intrinsic = calibration["intrinsics"]
    K, dist, _ = validate_intrinsics(intrinsic["K"], intrinsic["dist"], intrinsic["image_size_wh"])
    raw = np.asarray(pixel_xy, np.float64).reshape(-1, 1, 2)
    undistorted = cv2.undistortPoints(raw, K, dist, P=K)
    H = np.array(calibration["extrinsics"]["H_undistorted_pixel_to_world_xy"], np.float64)
    return cv2.perspectiveTransform(undistorted, H).reshape(-1, 2)


def measure_preview(cap, frame, result, output_path):
    """仅点击测距/验证，不自动检测或跟踪鱼，也不推断深度。"""
    window = "3 - check XY / fish length"
    points, scale, frozen = [], 1.0, True
    size = tuple(result["intrinsics"]["image_size_wh"])
    cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)

    def mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            if len(points) == 2:
                points.clear()
            points.append((x / scale, y / scale))
            xy = pixel_to_world(points, result)
            print(f"点{len(points)} XY(m)：X={xy[-1, 0]:.6f}，Y={xy[-1, 1]:.6f}")
            if len(points) == 2:
                distance = float(np.linalg.norm(xy[1] - xy[0]))
                print(f"两点距离：{distance:.6f} m = {distance * 100:.3f} cm")
                print("继续点击开始下一组两点测量；V验证实测长度，Q退出。")

    cv2.setMouseCallback(window, mouse)
    try:
        while True:
            view = frame.copy()
            lines = ["Click two points | Space: freeze/live | V: validate known length | Q: exit"]
            for i, point in enumerate(points, 1):
                px = tuple(int(round(v)) for v in point)
                cv2.circle(view, px, 6, (0, 0, 255), -1)
                cv2.putText(view, f"P{i}", (px[0] + 8, px[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 255), 2)
            if points:
                xy = pixel_to_world(points, result)
                for i, coord in enumerate(xy, 1):
                    lines.append(f"P{i}: X={coord[0]:.4f} m, Y={coord[1]:.4f} m")
            distance = None
            if len(points) == 2:
                cv2.line(view, tuple(int(round(v)) for v in points[0]),
                         tuple(int(round(v)) for v in points[1]), (0, 0, 255), 2)
                delta = xy[1] - xy[0]
                distance = float(np.linalg.norm(delta))
                angle = math.degrees(math.atan2(delta[1], delta[0]))
                lines.append(f"Distance = {distance:.4f} m = {distance * 100:.2f} cm | angle = {angle:.2f} deg")
            scale = show_image(window, view, lines)
            key = cv2.waitKey(20) & 0xFF
            try:
                closed = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1
            except cv2.error:
                closed = True
            if closed:
                raise KeyboardInterrupt
            if key in (27, ord("q"), ord("Q")):
                return
            if key == 32:
                frozen = not frozen
                points.clear()
            if key in (ord("v"), ord("V")) and distance is not None:
                true_length = positive_number(None, "这两点的独立实测距离(m)：")
                check = {"pixel_points": list(points), "measured_m": distance, "reference_m": true_length,
                         "error_m": distance - true_length, "relative_error_percent": 100 * (distance / true_length - 1)}
                result["extrinsics"]["independent_distance_checks"].append(check)
                save_json(output_path, result)
                print(f"距离误差 {check['error_m'] * 1000:.2f} mm，{check['relative_error_percent']:.2f}%（已保存）。")
            if not frozen:
                frame = next_frame(cap, size)
    finally:
        try:
            cv2.destroyWindow(window)
            cv2.waitKey(1)
        except cv2.error:
            pass


def run_extrinsics(intrinsics, args, output_path):
    K, dist, size = validate_intrinsics(intrinsics["K"], intrinsics["dist"], intrinsics["image_size_wh"])
    pattern_size = (args.cols, args.rows)
    square_m = args.square_mm / 1000
    board = object_points(pattern_size, square_m).astype(np.float64)
    print(f"棋盘配置：{args.cols}×{args.rows}内角点，每格{args.square_mm:g} mm；板外形尺寸不参与角点尺度计算。")
    print("相机必须固定。棋盘应水平放在鱼的观测高度；不要用池底平面直接代替其他游动深度。")
    print("透过水面时为该高度的平面近似，R/t不是精确折射三维位姿，请用独立长度验证。")
    cap, frame = open_camera(args.camera, expected_size=size)
    try:
        pixels, snapshot = capture_board_pose(cap, frame, pattern_size)
        extrinsics = fit_extrinsics(pixels, board, K, dist)
        extrinsics.update({"method": "automatic chessboard corners", "pattern_size_inner_corners": list(pattern_size),
                           "square_size_m": square_m, "corner_count": len(pixels)})
        result = {"created_at": datetime.now(timezone(timedelta(hours=8))).isoformat(), "camera_id": args.camera,
                  "pipeline_schema": "fish_planar_calibration_v1",
                  "usage": "02 视频识别自动读取；先去畸变，再映射至标定平面米制XY；禁止仅取一个固定比例替代映射。",
                  "capture_settings": {"image_size_wh":list(size),"requested_fps":REQUESTED_FPS,
                      "reported_fps":None if isinstance(cap, FFmpegCamera) else float(cap.get(cv2.CAP_PROP_FPS)),"requested_transport":"MJPG"},
                  "intrinsics": intrinsics, "extrinsics": extrinsics}
        snapshot_path = output_path.with_name(output_path.stem + "_plane.png")
        write_image(snapshot_path, snapshot)
        result["extrinsics"]["snapshot"] = str(snapshot_path)
        overlay = snapshot.copy()
        draw_board_axes(overlay, pixels.astype(np.float32).reshape(-1, 1, 2), pattern_size)
        overlay_path = output_path.with_name(output_path.stem + "_corners.png")
        write_image(overlay_path, overlay)
        result["extrinsics"]["corner_overlay"] = str(overlay_path)
        save_json(output_path, result)
        error = extrinsics["pose_reprojection_rmse_px"]
        print(f"已保存：{output_path}\nPnP重投影RMSE：{error:.4f}px（不是独立验证误差）。")
        if error > 3.0:
            print("提示：外参误差较大，应检查棋盘平整度、格子尺寸、内参及折射影响。")
        print("外参已完成。接下来是可选测距检查：点两点看距离，V输入独立实测长度，Q退出。")
        measure_preview(cap, snapshot, result, output_path)
        return result
    finally:
        cap.release()
        cv2.destroyAllWindows()


def add_camera_arguments(parser, include_capture_size=True):
    parser.add_argument("--camera", type=int, default=CAMERA_ID, help="摄像头编号，默认0")
    if include_capture_size:
        parser.add_argument("--width", type=int, default=0, help="采集宽度；0默认最高2592（与height同时设置）")
        parser.add_argument("--height", type=int, default=0, help="采集高度；0默认最高1944（与width同时设置）")


def add_board_arguments(parser):
    parser.add_argument("--cols", type=int, default=PATTERN_SIZE[0], help="棋盘横向内角点数，默认8")
    parser.add_argument("--rows", type=int, default=PATTERN_SIZE[1], help="棋盘纵向内角点数，默认11")
    parser.add_argument("--square-mm", type=float, default=SQUARE_SIZE_MM, help="方格边长，毫米，默认20")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_camera_arguments(parser)
    add_board_arguments(parser)
    parser.add_argument("--images", type=Path, help="使用已有原始棋盘图片文件夹，不重新采集")
    parser.add_argument("--capture-only", action="store_true", help="只拍棋盘照片，交给MATLAB计算内参")
    parser.add_argument("--intrinsics-only", action="store_true", help="计算并保存内参后结束")
    parser.add_argument("--extrinsics-only", action="store_true", help="读取已有monocular_calibration.json的内参，只重新计算外参")
    args = parser.parse_args()
    object_points((args.cols, args.rows), args.square_mm / 1000)
    if bool(args.width) != bool(args.height) or args.width < 0 or args.height < 0:
        parser.error("--width和--height必须同时指定为正数，或都保持0。")
    output = BASE_DIR / "monocular_calibration.json"
    if args.extrinsics_only:
        if args.images or args.capture_only or args.intrinsics_only or args.width or args.height:
            parser.error("--extrinsics-only不与采集/内参选项混用，外参使用已保存内参的分辨率。")
        if not output.is_file():
            raise FileNotFoundError(f"没有已保存内参：{output}，请先完整运行一次。")
        intrinsic = json.loads(output.read_text(encoding="utf-8"))["intrinsics"]
        print(f"沿用已有内参：{output}；无需重新拍内参照片。")
        run_extrinsics(intrinsic, args, output)
        return
    if args.images:
        if not args.images.is_dir():
            raise FileNotFoundError(f"照片目录不存在：{args.images}")
        paths = sorted(p for p in args.images.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"))
    else:
        cap, frame = open_camera(args.camera, args.width, args.height)
        try:
            paths = capture_images(cap, frame)
        finally:
            cap.release()
            cv2.destroyAllWindows()
    if args.capture_only:
        print(f"完成：{len(paths)}张原始照片。请在MATLAB中标定内参，再运行matlab_extrinsics.py。")
        return
    intrinsic = fit_intrinsics(paths, (args.cols, args.rows), args.square_mm / 1000)
    save_json(output, {"created_at": datetime.now(timezone(timedelta(hours=8))).isoformat(), "intrinsics": intrinsic, "extrinsics": None})
    print(f"内参已保存：{output}")
    if not args.intrinsics_only:
        run_extrinsics(intrinsic, args, output)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("已取消，已有照片和已保存参数保留。")
    except (ValueError, RuntimeError, FileNotFoundError, cv2.error) as exc:
        raise SystemExit(f"标定未完成：{exc}")
