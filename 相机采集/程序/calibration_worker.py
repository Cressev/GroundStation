# -*- coding: utf-8 -*-
"""全局相机执行完整标定，大恒相机通过 SDK 仅计算内参。"""
import importlib.util
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import record_cameras as rec
# 标定使用 Liangyu 环境中的 OpenCV GUI 和 NumPy；采集目录的依赖可能属于其他 Python 版本。
sys.path = [p for p in sys.path if p != str(rec.BASE / '_deps')]
sys.path.insert(0, str(rec.PROJECT / '标定依赖'))


def main():
    request = json.loads(sys.argv[1])
    device = request['device']
    square_mm = float(request['square_mm'])
    if square_mm not in (10.0, 60.0):
        raise ValueError('请选择每格 10 mm 或 60 mm 的标定板。')
    source = rec.BASE / 'monocular_calibration.py'
    if not source.is_file():
        raise FileNotFoundError(f'找不到标定程序：{source}')
    import hashlib
    key = hashlib.sha256(device['id'].lower().encode('utf-8')).hexdigest()[:12]
    started_at = datetime.now(timezone(timedelta(hours=8)))
    is_gx = device.get('driver') == 'GalaxySDK'
    camera_name = '大恒相机' if is_gx else f"相机{request['slot']}"
    parent = rec.PROJECT / '标定结果' / started_at.strftime('%Y%m%d') / camera_name
    def allocate_folder():
        parent.mkdir(parents=True, exist_ok=True)
        number = 0
        while True:
            folder = parent / f'{number:02d}'
            try:
                folder.mkdir(exist_ok=False)
                break
            except FileExistsError:
                number += 1
        (folder/'设备信息.json').write_text(json.dumps({**device, 'pattern_size_inner_corners': [8, 11], 'square_size_mm': square_mm, 'device_key': key, 'created_at': started_at.isoformat(), 'time_zone': 'Asia/Shanghai (UTC+08:00)'}, ensure_ascii=False, indent=2), encoding='utf-8')
        return folder
    spec = importlib.util.spec_from_file_location('fish_monocular_calibration', source)
    cal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cal)
    if is_gx:
        from daheng_sdk import Camera
        if request.get('listen_stop'):
            import os, threading, _thread
            def cancel():
                if b'stop' in os.read(0,128):
                    _thread.interrupt_main()
            threading.Thread(target=cancel,daemon=True).start()
        print('大恒相机内参：S 拍照，至少 12 张，建议 20–30 个不同角度；Enter 计算，Q 退出。',flush=True)
        cap = Camera(device)
        try:
            _,frame = cap.read()
            folder = cal.BASE_DIR = allocate_folder()
            print(f'标定结果目录：{folder}', flush=True)
            print(f"大恒相机 {device['name']}，尺寸 {frame.shape[1]} × {frame.shape[0]}。",flush=True)
            paths = cal.capture_images(cap,frame)
        finally:
            cap.release()
            cal.cv2.destroyAllWindows()
        if len(paths) < cal.MIN_VIEWS:
            raise ValueError(f'仅拍摄 {len(paths)} 张，至少需要 {cal.MIN_VIEWS} 张完整棋盘照片。')
        intrinsic = cal.fit_intrinsics(paths, (8,11), square_mm/1000)
        result = dict(created_at=datetime.now(timezone(timedelta(hours=8))).isoformat(),
                      capture_settings=cap.info, intrinsics=intrinsic, extrinsics=None)
        output = folder/'monocular_calibration.json'
        cal.save_json(output,result)
        print(f'内参已保存：{output}',flush=True)
        return
    folder = cal.BASE_DIR = allocate_folder()
    executable = rec.ffmpeg_path()
    def open_selected(camera_id, width=0, height=0, expected_size=None):
        width, height = expected_size or ((width, height) if width or height else cal.MAX_CAPTURE_SIZE)
        if not width or not height or min(width, height) <= 0:
            raise ValueError('采集宽高必须同时为正数')
        cap = cal.FFmpegCamera(executable, device['id'], int(width), int(height))
        try:
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError('所选相机无法读取，请检查相机占用、连接和 2592×1944 MJPG 模式。')
            if (frame.shape[1], frame.shape[0]) != (int(width), int(height)):
                raise RuntimeError('相机画面尺寸与标定尺寸不符。')
            print(f"已打开：{device['name']}；尺寸 {width}×{height}；输出：{folder}", flush=True)
            return cap, frame
        except BaseException:
            cap.release()
            raise
    cal.open_camera = open_selected
    # 集成界面在保存外参后直接返回；独立脚本仍保留可选测距功能。
    cal.measure_preview = lambda *args: print('标定已保存，正在返回采集界面。', flush=True)
    print(f'标定结果目录：{folder}', flush=True)
    print('内参画面：按 S 拍照，Enter 结束；外参画面：Enter 冻结，再 Enter 确认；Q 取消。', flush=True)
    print(f'棋盘：8×11 内角点，每格 {square_mm:g} mm。', flush=True)
    sys.argv = [str(source), '--cols', '8', '--rows', '11', '--square-mm', str(square_mm)]
    cal.main()
    print('标定流程已结束。', flush=True)

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('标定已取消，已保存的照片和参数保留。', flush=True)
        raise SystemExit(2)
    except Exception as exc:
        print('标定未完成：'+str(exc), flush=True)
        raise SystemExit(1)
