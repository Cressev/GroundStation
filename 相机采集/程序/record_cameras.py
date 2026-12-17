"""两台 LRCP UVC + MotionBLITZ Cube4；软件联动录制，非硬件帧同步。"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import struct
import threading
import time

BASE = Path(__file__).resolve().parent
PROJECT = BASE.parent if BASE.name == '程序' else BASE
sys.path.insert(0, str(BASE / ('_ui_deps32' if struct.calcsize('P') == 4 else '_deps')))
FOLDERS = ('GlobalCamera_1', 'GlobalCamera_2', 'HighSpeed_Cube4')
IMAGE_FOLDER = 'HighSpeed_Images'
DAHENG_FOLDER = '大恒相机'
CREATE_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def stamp():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def ffmpeg_path():
    local = list((BASE / '_deps/imageio_ffmpeg/binaries').glob('ffmpeg*.exe'))
    if local:
        return str(local[0])
    found = shutil.which('ffmpeg')
    if found:
        return found
    raise RuntimeError('未找到 FFmpeg，请运行 install_dependencies.bat。')


def run_text(args, timeout=30):
    result = subprocess.run([str(x) for x in args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=CREATE_FLAGS,
                            timeout=timeout)
    return result.stdout.decode('utf-8', errors='replace')


def parse_devices(text):
    devices = []
    for line in text.splitlines():
        name = re.search(r'\] "(.*?)" \(video\)', line)
        alternative = re.search(r'Alternative name "(.*?)"', line)
        if name:
            devices.append({'name': name[1], 'id': ''})
        elif alternative and devices and not devices[-1]['id']:
            devices[-1]['id'] = alternative[1]
    return devices


def enumerate_devices(ffmpeg):
    raw = run_text([ffmpeg, '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'])
    devices = parse_devices(raw)
    if not devices:
        raise RuntimeError('未枚举到 DirectShow 摄像头。\n' + raw)
    return devices, raw


def camera_modes(ffmpeg, device):
    return run_text([ffmpeg, '-hide_banner', '-list_options', 'true', '-f', 'dshow',
                     '-i', 'video=' + device])


def parse_modes(text):
    pattern = (r'(vcodec|pixel_format)=(\w+)\s+min s=(\d+)x(\d+) fps=([\d.]+)'
               r' max s=(\d+)x(\d+) fps=([\d.]+)')
    return [dict(kind=m[1], format=m[2], width=int(m[3]), height=int(m[4]),
                 min_fps=float(m[5]), max_width=int(m[6]), max_height=int(m[7]),
                 max_fps=float(m[8])) for m in re.finditer(pattern, text)]


def validate_mode(modes, width, height, fps):
    supported = [m for m in modes if m['format'] == 'mjpeg' and
                 (m['width'], m['height']) == (width, height) and
                 m['min_fps'] - .001 <= fps <= m['max_fps'] + .001]
    if not supported:
        raise RuntimeError(f'驱动未公布 MJPEG {width}x{height} @ {fps} fps 模式。')
    largest = max(m['max_width'] * m['max_height'] for m in modes)
    if width * height != largest:
        raise RuntimeError('配置尺寸不是驱动公布的最大分辨率，请检查 camera_config.json。')


def bind_globals(config, devices, config_path):
    selected = config['global_devices']
    if not selected:
        matches = sorted((d for d in devices if d['name'] == 'LRCP 0G05B10'), key=lambda d:d['id'])
        if len(matches) != 2 or any(not d['id'] for d in matches):
            raise RuntimeError('必须连接两台 LRCP 0G05B10，相同型号通过独立设备路径区分。')
        selected = config['global_devices'] = matches
        save_json(config_path, config)
    if len(selected) != 2 or len({d['id'] for d in selected}) != 2:
        raise RuntimeError('全局相机配置必须是两个不同设备。')
    available = {d['id'] for d in devices}
    for device in selected:
        if device['id'] not in available:
            raise RuntimeError(f"相机不在线或 USB 接口已变更：{device['id']}。核对后用 --rebind 重新绑定。")
    return selected


class GlobalRecorder:
    def __init__(self, ffmpeg, device, size, fps, output, preview_port=None):
        self.output = Path(output)
        self.ffmpeg = ffmpeg
        self.log = self.output.with_suffix('.ffmpeg.log')
        self.command = [ffmpeg, '-hide_banner', '-n', '-loglevel', 'info',
                        '-stats_period', '0.25', '-progress', 'pipe:1',
                        '-thread_queue_size', '512', '-f', 'dshow', '-rtbufsize', '256M',
                        '-video_size', f'{size[0]}x{size[1]}', '-framerate', str(fps),
                        '-vcodec', 'mjpeg', '-use_video_device_timestamps', 'false',
                        '-i', 'video=' + device['id'], '-map', '0:v:0', '-an',
                        '-c:v', 'copy', '-f', 'matroska', str(self.output)]
        if preview_port is not None:
            self.command += ['-map', '0:v:0', '-an', '-c:v', 'copy', '-f', 'mjpeg',
                             f'udp://127.0.0.1:{int(preview_port)}?pkt_size=60000']
        self.progress = {}
        self.process = None
        self.started_at = None
        self.first_progress_at = None
        self.error = None

    def start(self):
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = self.log.open('wb')
        try:
            self.started_at = stamp()
            self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=self.log_handle,
                                             creationflags=CREATE_FLAGS)
        except Exception:
            self.log_handle.close()
            raise
        self.reader = threading.Thread(target=self._read_progress, daemon=True)
        self.reader.start()

    def _read_progress(self):
        for line in iter(self.process.stdout.readline, b''):
            key, _, value = line.decode('utf-8', 'replace').strip().partition('=')
            self.progress[key] = value
            if key == 'frame' and int(value.strip() or '0') > 0 and not self.first_progress_at:
                self.first_progress_at = stamp()

    @property
    def frames(self):
        return int(self.progress.get('frame', '0').strip() or '0')

    def check(self):
        if self.process.poll() is not None:
            raise RuntimeError(f'相机进程意外退出，见 {self.log}\n' + self.log.read_text(encoding='utf-8', errors='replace')[-1800:])

    def stop(self):
        if not self.process:
            return
        if self.process.poll() is None:
            try:
                self.process.stdin.write(b'q\n')
                self.process.stdin.flush()
                self.process.wait(timeout=12)
            except (OSError, subprocess.TimeoutExpired):
                self.error = '无法正常结束，文件可能不完整'
                self.process.kill()
                self.process.wait(timeout=5)
        self.reader.join(timeout=3)
        self.log_handle.close()
        self.process.stdin.close()
        self.process.stdout.close()

    def summary(self):
        log = self.log.read_text(encoding='utf-8', errors='replace')
        warnings = [line for line in log.splitlines() if any(s in line.lower() for s in
                    ('too full', 'dropping', 'non-monoton', 'error'))]
        media_seconds = float(self.progress.get('out_time_us', '0')) / 1e6
        return dict(path=str(self.output), process_started_at=self.started_at,
                    first_progress_received_at=self.first_progress_at,
                    frames=self.frames, media_seconds=media_seconds,
                    observed_average_fps=self.frames/media_seconds if media_seconds > 0 else None,
                    returncode=self.process.returncode, error=self.error,
                    warnings=warnings[-40:], log=str(self.log))


def wait_ready(recorders, timeout=20, stop_event=None):
    deadline = time.monotonic() + timeout
    while not all(r.frames > 0 for r in recorders):
        if stop_event and stop_event.is_set():
            raise KeyboardInterrupt
        for r in recorders:
            r.check()
        if time.monotonic() > deadline:
            raise RuntimeError('相机首帧等待超时，请关闭占用摄像头的软件并检查 USB 带宽。')
        time.sleep(.05)


def allocate_group(output_root, group_label='', active_folders=None):
    """跨进程串行分配编号，任何相机目录已有编号均不复用。"""
    import msvcrt
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = BASE / 'capture_number.lock'
    with open(lock_path, 'a+b') as lock:
        lock.seek(0)
        if lock.read(1) == b'':
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            allowed = (*FOLDERS, IMAGE_FOLDER, DAHENG_FOLDER)
            selected = tuple((*FOLDERS, IMAGE_FOLDER) if active_folders is None else active_folders)
            if not selected or any(name not in allowed for name in selected) or len(set(selected)) != len(selected):
                raise ValueError('采集目录选择无效。')
            # Scan all existing camera directories to preserve globally unique group numbers.
            from group_management import group_number
            parents = [root / name for name in allowed if (root / name).is_dir()]
            used = {group_number(path.name) for parent in parents for path in parent.iterdir()
                    if path.is_dir() and group_number(path.name) is not None}
            group = f'{max(used, default=-1)+1:02d}' + (f'_{group_label}' if group_label else '')
            for name in selected:
                parent = root / name
                parent.mkdir(parents=True, exist_ok=True)
                (parent / group).mkdir(exist_ok=False)
            return group
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def record(config, ffmpeg, devices, seconds, output_root, globals_only=False, **kwargs):
    from group_management import capture_lock
    with capture_lock():
        return _record(config, ffmpeg, devices, seconds, output_root, globals_only, **kwargs)


def _record(config, ffmpeg, devices, seconds, output_root, globals_only=False, *,
           camera_indices=None, include_high=None, stop_event=None, preview_ports=None, group_label='', daheng=None):
    if include_high is None:
        include_high = not globals_only
    if camera_indices is None:
        camera_indices = list(range(len(devices)))
    if len(camera_indices) != len(devices) or any(i not in (0, 1) for i in camera_indices):
        raise ValueError('全局相机选择无效。')
    if not devices and not include_high and not daheng:
        raise ValueError('请至少选择一台相机。')
    if seconds <= 0:
        raise ValueError('录制秒数必须大于0。')
    session = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    output_root = Path(output_root).resolve()
    group_label = group_label.strip()
    if len(group_label) > 80 or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in group_label) or group_label.endswith('.'):
        raise ValueError('文件夹名称不能超过80个字符，且不能包含 Windows 禁止的字符或以点结尾。')
    active_folders = [FOLDERS[index] for index in camera_indices]
    if include_high:
        active_folders.extend((FOLDERS[2], IMAGE_FOLDER))
    if daheng:
        active_folders.append(DAHENG_FOLDER)
    group = allocate_group(output_root, group_label, active_folders)
    print(f'本次数据编号：{group}', flush=True)
    meta = dict(session=session, group=group, created_at=stamp(), requested_seconds=seconds,
                synchronization='software; global cameras start before Cube4; no exposure synchronization',
                status='preparing', requested_config=config, cameras=[])
    manifest = output_root / FOLDERS[2] / group / f'{session}_session.json'
    if not include_high:
        manifest = output_root / active_folders[0] / group / f'{session}_session.json'
    if daheng:
        meta['daheng_device'] = daheng
        meta['synchronization'] = 'software start, no hardware synchronization'
    save_json(manifest, meta)
    high = None
    high_started_monotonic = None
    high_capacity = None
    recorders = []
    try:
        # 完整模式先检查 Cube4，避免仅录到两路仍宣称三路成功。
        if include_high:
            from motionblitz_bridge import Cube4
            print('正在连接并检查高速相机设置……', flush=True)
            high = Cube4(config['high_speed'])
            high.prepare()
            meta['actual_high_speed_settings'] = high.actual_settings
            high_capacity = float(high.actual_settings['max_record_seconds'])
            if high_capacity <= 0:
                raise RuntimeError('无法确认高速相机的可录制时长。')
            if seconds > high_capacity:
                if not devices and not daheng:
                    raise ValueError(f'高速相机当前最多约 {high_capacity:g} 秒，请缩短时长或降低帧率。')
                print(f'注意：高速相机机内缓存最多约 {high_capacity:g} 秒，之后自动停止；全局相机继续录制至 {seconds:g} 秒。', flush=True)
                meta['high_speed_buffer_limit_seconds'] = high_capacity
        for device in devices:
            validate_mode(parse_modes(camera_modes(ffmpeg, device['id'])), *config['global_size'], config['global_fps'])
        # Load the SDK and encoder before launching the other recorders.
        if daheng:
            from daheng_bridge import DahengRecorder
            print('正在通过 Galaxy SDK 打开大恒相机……', flush=True)
            output = output_root / DAHENG_FOLDER / group / f'{session}.mkv'
            gx = DahengRecorder(daheng, output, (preview_ports or {}).get(3))
            recorders.append(gx)
            gx.start()
            wait_ready([gx], stop_event=stop_event)
        globals_to_start = []
        for index, device in zip(camera_indices, devices):
            output = output_root / FOLDERS[index] / group / f'{session}.mkv'
            port = (preview_ports or {}).get(index)
            if port is None:
                recorder = GlobalRecorder(ffmpeg, device, config['global_size'], config['global_fps'], output)
            else:
                recorder = GlobalRecorder(ffmpeg, device, config['global_size'], config['global_fps'], output, preview_port=port)
            recorders.append(recorder)
            globals_to_start.append(recorder)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda r:r.start(), globals_to_start))
        wait_ready(recorders, stop_event=stop_event)
        meta['global_cameras_ready_at'] = stamp()
        if stop_event and stop_event.is_set():
            raise KeyboardInterrupt
        if high:
            high.start()
            high_started_monotonic = time.monotonic()
            meta['cube4_start_command_at'] = stamp()
        meta['status'] = 'recording'
        save_json(manifest, meta)
        print(f'录制中：{seconds:g}秒；Ctrl+C提前停止。实验编号：{session}', flush=True)
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (stop_event and stop_event.is_set()):
            for recorder in recorders:
                recorder.check()
            time.sleep(min(.02, max(0, end-time.monotonic())))
        meta['status'] = 'recording_finished'
        meta['stopped_early'] = bool(stop_event and stop_event.is_set())
        print('录制结束，正在停止相机并保存数据……', flush=True)
    except KeyboardInterrupt:
        meta['status'] = 'interrupted'
        meta['stopped_early'] = True
        print('正在停止并保存……', flush=True)
    except Exception as exc:
        meta['status'] = 'failed'
        meta['error'] = str(exc)
    finally:
        # 先停止Cube4，保证全局相机覆盖高速采集时间段，再封装全局视频。
        if high and high.started:
            try:
                elapsed = time.monotonic() - high_started_monotonic if high_started_monotonic is not None else 0
                if high_capacity is not None and elapsed >= high_capacity:
                    meta['cube4_stop'] = 'buffer_full_automatic'
                    print('高速相机已达到缓存时长，全局相机已按设定时长录制。', flush=True)
                else:
                    high.stop()
                    meta['cube4_stop_command_at'] = stamp()
            except Exception as exc:
                meta['status'] = 'failed'
                meta['cube4_stop_error'] = str(exc)
        for recorder in recorders:
            try:
                recorder.stop()
                meta['cameras'].append(recorder.summary())
            except Exception as exc:
                meta['status'] = 'failed'
                meta.setdefault('stop_errors', []).append(str(exc))
        meta['ended_at'] = stamp()
        save_json(manifest, meta)
    if high and high.started:
        try:
            raw = output_root / FOLDERS[2] / group / f'{session}.rec'
            print('正在等待高速相机就绪并准备下载录像……', flush=True)
            high.export_rec(raw)
            from rec_to_video import convert, extract_frames
            meta['high_speed'] = convert(raw, raw.with_suffix('.mkv'), ffmpeg, config['high_speed'])
            meta['high_speed_images'] = extract_frames(raw.with_suffix('.mkv'),
                                                      output_root / IMAGE_FOLDER / group,
                                                      meta['high_speed']['frames'], ffmpeg)
            expected_seconds = min(seconds, high_capacity) if high_capacity is not None else seconds
            if not meta.get('stopped_early') and meta['high_speed']['duration_seconds'] < expected_seconds * .75:
                raise RuntimeError('高速原片时长明显不足，可能录制或停止命令未按预期执行。原片与视频均已保留。')
        except Exception as exc:
            meta['status'] = 'export_failed'
            meta['export_error'] = str(exc)
            save_json(manifest, meta)
            raise RuntimeError(f'高速录像或图片导出失败，已保存的全局视频会保留；请检查后再开始下一次拍摄。{exc}') from exc
    if meta['status'] == 'failed':
        save_json(manifest, meta)
        reason = meta.get('error') or meta.get('cube4_stop_error') or '; '.join(meta.get('stop_errors', [])) or '未知错误'
        raise RuntimeError(f'录制出现错误：{reason}。已尝试保存已采集视频，报告：{manifest}')
    if meta.get('stopped_early') and not (high and high.started) and not any(c['frames'] for c in meta['cameras']):
        meta['status'] = 'cancelled'
        save_json(manifest, meta)
        print('采集已取消，尚未录到视频。', flush=True)
        return meta
    bad = [c for c in meta['cameras'] if c['frames'] == 0 or c['returncode'] != 0 or c['error']]
    meta['status'] = 'failed' if bad else ('completed_with_warnings' if any(c['warnings'] for c in meta['cameras']) else 'completed')
    save_json(manifest, meta)
    print(f"保存状态：{meta['status']}；报告：{manifest}", flush=True)
    if bad:
        raise RuntimeError('有相机未成功写入视频，请查看报告和日志。')
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inspect', action='store_true', help='仅枚举设备与驱动模式')
    parser.add_argument('--rebind', action='store_true', help='核对 USB 端口变化后重新绑定两个全局相机')
    parser.add_argument('--global-only', action='store_true', help='只测试两台全局相机')
    parser.add_argument('--seconds', type=float, help='默认16.4秒；高速相机受机内缓存限制')
    parser.add_argument('--global-fps', type=float, help='全局相机目标帧率；保持最大分辨率')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    config_path = BASE / 'camera_config.json'
    config = json.loads(config_path.read_text(encoding='utf-8'))
    if args.global_fps is not None:
        config['global_fps'] = args.global_fps
    ffmpeg = ffmpeg_path()
    devices, raw = enumerate_devices(ffmpeg)
    if args.rebind:
        config['global_devices'] = []
    selected = bind_globals(config, devices, config_path)
    if args.inspect:
        diagnostics = BASE / 'diagnostics'
        diagnostics.mkdir(exist_ok=True)
        (diagnostics / 'devices.txt').write_text(raw, encoding='utf-8')
        print(json.dumps(devices, ensure_ascii=False, indent=2))
        for i, device in enumerate(selected, 1):
            modes = camera_modes(ffmpeg, device['id'])
            (diagnostics / f'global_{i}_modes.txt').write_text(modes, encoding='utf-8')
            validate_mode(parse_modes(modes), *config['global_size'], config['global_fps'])
            print(f'全局相机{i}：最大分辨率2592×1944，MJPEG，目标{config["global_fps"]}fps，模式检查通过。')
        return
    record(config, ffmpeg, selected, args.seconds if args.seconds is not None else config['duration_seconds'],
           args.output or PROJECT / config['output_directory'], args.global_only)


if __name__ == '__main__':
    native_python = BASE / '_python32/python.exe'
    if struct.calcsize('P') == 8 and native_python.exists() and not any(
            flag in sys.argv for flag in ('--inspect', '--global-only')):
        sys.exit(subprocess.call([str(native_python), str(Path(__file__).resolve()), *sys.argv[1:]]))
    try:
        main()
    except Exception as exc:
        print(f'\n错误：{exc}', file=sys.stderr, flush=True)
        sys.exit(1)
