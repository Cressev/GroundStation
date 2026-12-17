"""IPC for the 32-bit recorder and the 64-bit Tk frontend. Never load gxipy here."""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
FLAGS = subprocess.CREATE_NO_WINDOW


def command(request):
    return [str(BASE.parent/'运行环境'/'python.exe'), '-B','-X','utf8','-u',
            str(BASE/'daheng_worker.py'),json.dumps(request,ensure_ascii=False)]


def scan():
    result = subprocess.run(command({'scan':True}),cwd=BASE, creationflags=FLAGS,
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=20,
                            encoding='utf-8',errors='replace',env={**os.environ,'PYTHONIOENCODING':'utf-8'})
    for line in result.stdout.splitlines():
        if line.startswith('GX='):
            kind,value=json.loads(line[3:])
            if kind=='devices' and result.returncode==0:
                return value
            if kind=='error':
                raise RuntimeError(value)
    raise RuntimeError(result.stdout[-500:] or '大恒 SDK 初始化失败')


class DahengRecorder:
    def __init__(self, device, output=None, preview_port=None, on_error=None, on_settings=None):
        self.request = dict(device=device,output=str(output) if output else None,port=preview_port)
        self.process = None
        self.frames = 0
        self.result = None
        self.error = None
        self.on_error = on_error
        self.on_settings = on_settings
        self.stopping = False

    def start(self):
        self.process = subprocess.Popen(command(self.request), cwd=BASE, creationflags=FLAGS,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
            encoding='utf-8', errors='replace',env={**os.environ,'PYTHONIOENCODING':'utf-8'})
        self.reader = threading.Thread(target=self.read,daemon=True)
        self.reader.start()

    def read(self):
        last = ''
        try:
            for line in self.process.stdout:
                if not line.startswith('GX='):
                    last=line.strip()
                    continue
                kind,value=json.loads(line[3:])
                if kind=='frames':
                    self.heartbeat=time.monotonic()
                    self.frames=value
                elif kind=='image_settings' and self.on_settings:
                    self.on_settings(value)
                elif kind=='done':
                    self.result=value
                    self.frames=value['frames']
                elif kind=='error':
                    self.error=value
        except Exception as exc:
            self.error=str(exc)
        finally:
            if not self.stopping and not self.error:
                self.error=last or '大恒相机进程意外退出。'
            if self.error and self.on_error and not self.stopping:
                self.on_error(self.error)

    def check(self):
        if self.process.poll() is not None:
            self.reader.join(1)
            raise RuntimeError(self.error or '大恒采集已中断。')
        if self.frames and time.monotonic()-self.heartbeat>10:
            raise RuntimeError('大恒录像进程超过 10 秒未响应。')

    def stop(self):
        self.stopping=True
        p=self.process
        if not p:
            return
        if p.poll() is None:
            try:
                p.stdin.write('stop\n')
                p.stdin.flush()
            except OSError:
                pass
            try:
                p.wait(timeout=15 if self.request['output'] else 5)
            except subprocess.TimeoutExpired:
                self.error='大恒进程停止超时，文件可能不完整。'
                p.kill()
                p.wait()
        self.reader.join(2)
        p.stdout.close()
        p.stdin.close()

    def summary(self):
        if self.error or not self.process or self.process.returncode:
            raise RuntimeError(self.error or '大恒相机进程异常，视频可能不完整。')
        if self.result:
            if self.result['warnings']:
                print('大恒相机：'+'，'.join(self.result['warnings']),flush=True)
            print(f"大恒视频已保存：{self.result['path']}，{self.frames} 帧",flush=True)
            return self.result
        if self.frames:
            raise RuntimeError('未能确认大恒录像保存成功。')
        return dict(frames=0,returncode=0,error=None,warnings=[])


class DahengPreview:
    def __init__(self, device, on_frame, on_status, on_settings=None):
        from preview_streams import RecordingPreview
        self.sink=RecordingPreview([3], on_frame, max_size=(1296,972))
        self.recorder=DahengRecorder(device,preview_port=self.sink.ports[3],
                                     on_error=lambda err:on_status(3,err), on_settings=on_settings)

    def start(self):
        self.sink.start()
        try:
            self.recorder.start()
        except BaseException:
            self.sink.stop()
            raise

    def stop(self):
        try:
            self.recorder.stop()
        finally:
            self.sink.stop()
