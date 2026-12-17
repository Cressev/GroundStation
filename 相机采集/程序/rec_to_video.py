"""读取 MotionBLITZ 官方 MRAW/REC 头，保留原始 REC 并生成无损灰度 MKV。"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import subprocess
from record_cameras import ffmpeg_path, save_json, CREATE_FLAGS


def read_header(path):
    path = Path(path)
    with path.open('rb') as stream:
        text = stream.read(65536).decode('latin1')
    if '[RAWHEADER]' not in text[:64] or 'FormatIdentifier=MRAW' not in text.replace(' ', ''):
        raise ValueError('不是 MotionBLITZ MRAW REC 文件。')
    header = dict(re.findall(r'([A-Za-z_][A-Za-z_0-9]*)[ \t]*=[ \t]*([^\r\n\x00]*)', text))
    def number(key):
        return float(header[key].strip().replace(',', '.'))
    width, height = int(number('FrameWidthInPixel')), int(number('FrameHeightInPixel'))
    offset = int(number('OffsetToFirstFrame'))
    frames = sum(int(float(value.strip().replace(',', '.'))) for key, value in header.items()
                 if re.fullmatch('NumberofFrames_\d+', key, flags=re.I))
    fps = number('FrameRate')
    if int(number('BitsPerPixel')) != 8 or int(number('ColorMode')) != 0:
        raise ValueError('当前仅支持这台 CAMMC1340 的8位单色 REC，拒绝错误解释彩色数据。')
    if min(width, height, fps, frames) <= 0 or offset < 1024 or offset > 64*1024*1024:
        raise ValueError('REC头参数无效。')
    expected = offset + width*height*frames
    if path.stat().st_size != expected:
        raise ValueError(f'REC数据长度不匹配或尚未下载完成：期望{expected}，实际{path.stat().st_size}。保留原文件。')
    return dict(width=width, height=height, offset=offset, frames=frames, fps=fps,
                header=header, duration_seconds=frames/fps)


def convert(source, target, ffmpeg=None, expected=None):
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists():
        raise FileExistsError(f'输出文件已存在，拒绝覆盖：{target}')
    meta = read_header(source)
    if expected:
        for key in ('width', 'height', 'fps'):
            if meta[key] != expected[key]:
                raise ValueError(f'高速视频{key}不符：实际{meta[key]}，要求{expected[key]}。')
        shutter = meta['header'].get('ShutterTime_mics', meta['header'].get('ShutterTime_us'))
        if shutter is None or abs(float(shutter.strip().replace(',', '.'))-expected['shutter_us']) > 1:
            raise ValueError(f'高速视频曝光不符或未能读取：{shutter}，要求{expected["shutter_us"]}μs。')
    target.parent.mkdir(parents=True, exist_ok=True)
    log = target.with_suffix('.convert.log')
    command = [ffmpeg or ffmpeg_path(), '-nostdin', '-hide_banner', '-n', '-skip_initial_bytes', str(meta['offset']),
               '-f', 'rawvideo', '-pixel_format', 'gray', '-video_size', f'{meta["width"]}x{meta["height"]}',
               '-framerate', str(meta['fps']), '-i', str(source), '-frames:v', str(meta['frames']),
               '-an', '-c:v', 'ffv1', '-level', '3', '-threads', '4', str(target)]
    print(f'高速原片下载完成，转换 {meta["frames"]} 帧为无损视频……', flush=True)
    with log.open('wb') as stream:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, creationflags=CREATE_FLAGS)
    if result.returncode != 0 or not target.exists() or target.stat().st_size < 1024:
        raise RuntimeError(f'高速视频转换失败，原始REC已保留。日志：{log}')
    meta.update(source=str(source), video=str(target), conversion_log=str(log),
                timeline='REC frame index / recorded FrameRate; not host exposure timestamps')
    save_json(target.with_suffix('.metadata.json'), meta)
    return meta


def extract_frames(video, destination, frames, ffmpeg=None):
    """按视频中每一帧输出无损PNG；失败保留已导出的文件以便排查。"""
    video, destination = Path(video).resolve(), Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if list(destination.glob('frame_*.png')):
        raise FileExistsError(f'图片文件夹已有帧，拒绝覆盖：{destination}')
    log = destination / '提取图片.log'
    cmd = [ffmpeg or ffmpeg_path(), '-nostdin', '-hide_banner', '-v', 'error', '-xerror', '-n',
           '-i', str(video), '-map', '0:v:0', '-fps_mode', 'passthrough',
           '-start_number', '0', '-compression_level', '1', '-threads', '2',
           str(destination / 'frame_%06d.png')]
    print(f'正在导出逐帧图片，共 {frames} 帧，请等待……', flush=True)
    with log.open('wb') as stream:
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, creationflags=CREATE_FLAGS)
    count = sum(1 for _ in destination.glob('frame_*.png'))
    if result.returncode != 0 or count != frames:
        raise RuntimeError(f'图片导出不完整：{count}/{frames} 帧，详情：{log}')
    return {'directory':str(destination), 'frames':count, 'format':'PNG', 'first_frame_number':0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    convert(args.source, args.output or args.source.with_suffix('.mkv'))
