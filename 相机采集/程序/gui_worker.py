"""界面使用的独立32位采集进程，stdin接收停止指令。"""
import json
import sys
import threading
from pathlib import Path
import record_cameras as r


def main():
    request = json.loads(sys.argv[1])
    config = json.loads((r.BASE/'camera_config.json').read_text(encoding='utf-8'))
    stop = threading.Event()
    def read_commands():
        for line in sys.stdin:
            if line.strip() == 'stop':
                stop.set()
                return
    threading.Thread(target=read_commands, daemon=True).start()
    globals_ = request['globals']
    indices = [x['index'] for x in globals_]
    devices = [x['device'] for x in globals_]
    ffmpeg = r.ffmpeg_path()
    if devices:
        found, _ = r.enumerate_devices(ffmpeg)
        online = {d['id'] for d in found}
        if any(d['id'] not in online for d in devices):
            raise RuntimeError('所选全局相机已断开，请刷新设备列表。')
        if len({d['id'] for d in devices}) != len(devices):
            raise RuntimeError('两路全局相机不能选择同一设备。')
    print('正在准备新的采集文件夹……', flush=True)
    output_root = Path(request.get('output_directory') or (r.PROJECT/config['output_directory']))
    result = r.record(config, ffmpeg, devices, request['seconds'], output_root,
                      camera_indices=indices, include_high=request['high'], daheng=request.get('daheng'), stop_event=stop, group_label=request.get('group_label', ''),
                      preview_ports={int(k):int(v) for k,v in request.get('preview_ports', {}).items()})
    print('RESULT_JSON='+json.dumps({'status':result['status'],'session':result['session'],
                                    'stopped_early':result.get('stopped_early', False)},ensure_ascii=False), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('采集失败：'+str(exc), flush=True)
        sys.exit(1)
