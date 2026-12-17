"""预览只显示画面；录制前必须关闭，以释放全局相机。"""
import ctypes
import io
import socket
import subprocess
import threading
import time
from PIL import Image, ImageGrab
import record_cameras as rec


class Preview:
    def __init__(self, devices, high, on_frame, on_status, large=False):
        self.large = large
        self.devices = devices
        self.high = high
        self.on_frame = on_frame
        self.on_status = on_status
        self.stop_event = threading.Event()
        self.processes = []
        self.lock = threading.Lock()
        self.threads = []

    def start(self):
        for index, device in self.devices:
            thread = threading.Thread(target=self.global_view, args=(index, device), daemon=True)
            self.threads.append(thread)
            thread.start()
        if self.high:
            thread = threading.Thread(target=self.high_view, daemon=True)
            self.threads.append(thread)
            thread.start()

    def global_view(self, index, device):
        width, height = (1296, 972) if self.large else (320, 240)
        cmd = [rec.ffmpeg_path(), '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'dshow',
               '-video_size', '2592x1944', '-framerate', '30', '-vcodec', 'mjpeg',
               '-i', 'video='+device['id'], '-an', '-vf', f'fps=8,scale={width}:{height}:flags=fast_bilinear',
               '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1']
        process = None
        try:
            process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       creationflags=rec.CREATE_FLAGS)
            with self.lock:
                self.processes.append(process)
            while not self.stop_event.is_set():
                data = process.stdout.read(width*height*3)
                if len(data) != width*height*3:
                    break
                self.on_frame(index, Image.frombytes('RGB', (width, height), data))
            if not self.stop_event.is_set():
                self.on_status(index, '预览失败，请检查相机连接或其他软件是否占用')
        except Exception as exc:
            if not self.stop_event.is_set():
                self.on_status(index, f'预览失败：{exc}')
        finally:
            if process:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()

    def high_view(self):
        hwnd = ctypes.windll.user32.FindWindowW(None, 'Mikrotron MotionBLITZ Cube')
        if not hwnd:
            self.on_status(2, '请打开 MotionBLITZ 并开启 Live 预览')
            return
        while not self.stop_event.is_set():
            try:
                if ctypes.windll.user32.IsIconic(hwnd):
                    self.on_status(2, '请还原 MotionBLITZ 窗口并点击 Live')
                else:
                    frame = ImageGrab.grab(window=hwnd)
                    w, h = frame.size
                    # 原厂窗口的工具栏和底部状态栏之外为实时图像区域。
                    if w > 200 and h > 150:
                        frame = frame.crop((int(w*.08), int(h*.15), int(w*.98), int(h*.96)))
                        frame.thumbnail((1600, 1200) if self.large else (320, 240))
                        self.on_frame(2, frame)
                self.stop_event.wait(.2)
            except Exception as exc:
                self.on_status(2, f'高速预览不可用：{exc}；请查看原厂窗口')
                return

    def stop(self):
        self.stop_event.set()
        with self.lock:
            for process in self.processes:
                if process.poll() is None:
                    process.kill()
        for thread in self.threads:
            thread.join(timeout=3)


class RecordingPreview:
    """接收录制进程复制的MJPEG，预览丢帧不会影响录制文件。"""
    def __init__(self, indices, on_frame, max_size=(320,240)):
        self.max_size = max_size
        self.on_frame = on_frame
        self.stop_event = threading.Event()
        self.sockets = {}
        self.threads = []
        try:
            for index in indices:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2*1024*1024)
                sock.bind(('127.0.0.1', 0))
                sock.settimeout(.2)
                self.sockets[index] = sock
        except Exception:
            self.stop()
            raise

    @property
    def ports(self):
        return {i:s.getsockname()[1] for i,s in self.sockets.items()}

    def start(self):
        for index, sock in self.sockets.items():
            thread = threading.Thread(target=self.receive, args=(index, sock), daemon=True)
            self.threads.append(thread)
            thread.start()

    def receive(self, index, sock):
        buffer = bytearray()
        last = 0.0
        while not self.stop_event.is_set():
            try:
                packet, _ = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            buffer.extend(packet)
            while True:
                start = buffer.find(b'\xff\xd8')
                if start < 0:
                    if len(buffer) > 2: del buffer[:-2]
                    break
                if start: del buffer[:start]
                end = buffer.find(b'\xff\xd9', 2)
                if end < 0:
                    if len(buffer) > 8*1024*1024: buffer.clear()
                    break
                jpeg = bytes(buffer[:end+2])
                del buffer[:end+2]
                now = time.monotonic()
                if now-last < .125:
                    continue
                try:
                    frame = Image.open(io.BytesIO(jpeg))
                    frame.draft('RGB', self.max_size)
                    frame.thumbnail(self.max_size,Image.Resampling.BILINEAR)
                    self.on_frame(index, frame.copy())
                    last = now
                except (OSError, ValueError):
                    continue

    def stop(self):
        self.stop_event.set()
        for sock in self.sockets.values():
            sock.close()
        for thread in self.threads:
            thread.join(timeout=1)
