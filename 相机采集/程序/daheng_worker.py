"""64-bit Galaxy capture worker. One SDK stream supplies both file and preview."""
import csv
import json
import os
import socket
import sys
import threading
import time
from datetime import datetime
from fractions import Fraction
from statistics import median
import queue
from types import SimpleNamespace
from contextlib import ExitStack, closing
from pathlib import Path

from daheng_sdk import Camera, discover, cv2, BASE


def report(kind, data):
    print('GX='+json.dumps([kind, data], ensure_ascii=False), flush=True)


def commands(stop):
    try:
        while True:
            data = os.read(0, 1024)
            if not data or b'stop' in data:
                break
    finally:
        stop.set()


class Movie:
    """Store H.264 with actual acquisition times and a per-frame sidecar."""
    def __init__(self, path, image, rate):
        sys.path.insert(0, str(BASE/'_daheng_av'))
        import av
        self.av = av
        self.path = Path(path)
        self.csv = self.path.with_suffix('.csv')
        self.rate = rate
        self.frames = self.gaps = 0
        self.previous_id = None
        self.last_ms = -1
        self.stack = ExitStack()
        try:
            self.file = self.stack.enter_context(self.csv.open('x', encoding='utf-8', newline=''))
            self.writer = csv.writer(self.file)
            self.writer.writerow(['index','frame_id','device_timestamp_ticks','host_perf_counter_ns','pts_ms'])
            self.container = self.stack.enter_context(av.open(str(path), 'w', format='matroska'))
            s = self.stream = self.container.add_stream('libx264', rate=Fraction(rate).limit_denominator(1000))
            s.width, s.height = image.shape[1], image.shape[0]
            s.pix_fmt = 'yuv420p' if not (s.width%2 or s.height%2) else 'yuv444p'
            s.time_base = s.codec_context.time_base = Fraction(1,1000)
            s.options = {'preset':'ultrafast','tune':'zerolatency','crf':'15'}
            s.thread_count = 4
        except BaseException:
            self.stack.close()
            raise

    def add(self, image, cam):
        if self.frames == 0:
            self.start_ns = cam.host_ns
            self.start_ticks = cam.timestamp
            self.started_at = datetime.now().astimezone().isoformat(timespec='milliseconds')
        if image.shape[:2] != (self.stream.height, self.stream.width):
            raise RuntimeError('大恒相机采集中尺寸变化。')
        elapsed = cam.timestamp-self.start_ticks if cam.device_ns else cam.host_ns-self.start_ns
        ms = max(self.last_ms+1, round(elapsed/1e6))
        frame = self.av.VideoFrame.from_ndarray(image, format='bgr24')
        frame.pts, frame.time_base = ms, Fraction(1,1000)
        for packet in self.stream.encode(frame):
            self.container.mux(packet)
        self.writer.writerow([self.frames,cam.frame_id,cam.timestamp,cam.host_ns,ms])
        if self.previous_id is not None and cam.frame_id > self.previous_id+1:
            self.gaps += cam.frame_id-self.previous_id-1
        self.previous_id, self.last_ms = cam.frame_id, ms
        self.frames += 1

    def close(self):
        try:
            for packet in self.stream.encode(None):
                self.container.mux(packet)
        finally:
            self.stack.close()

    def summary(self, cam):
        if not self.frames or not self.path.stat().st_size:
            raise RuntimeError('大恒视频为空。')
        warnings = []
        if self.gaps or cam.incomplete:
            warnings.append(f'帧号跳过 {self.gaps} 帧，不完整图像 {cam.incomplete} 帧')
        return dict(path=str(self.path), timestamps=str(self.csv), device=cam.info, frames=self.frames,
                    first_frame_at=self.started_at, media_seconds=self.last_ms/1000+1/self.rate,
                    observed_average_fps=(self.frames-1)*1000/self.last_ms if self.last_ms else None,
                    returncode=0, error=None, warnings=warnings)


class Encoder:
    """Bounded RAM buffer so first-frame setup and disk latency do not stall USB."""
    def __init__(self, path, fps):
        self.queue = queue.Queue(maxsize=24)
        self.path, self.fps = path, fps
        self.error = self.movie = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            try:
                while True:
                    job = self.queue.get()
                    if job is None:
                        break
                    image, meta = job
                    if self.movie is None:
                        self.movie = Movie(self.path, image, self.fps)
                    self.movie.add(image,meta)
            finally:
                if self.movie:
                    self.movie.close()
        except BaseException as exc:
            self.error = exc

    def submit(self, image, camera, device_ns):
        if self.error:
            raise self.error
        snapshot = SimpleNamespace(timestamp=camera.timestamp, frame_id=camera.frame_id,
                                   host_ns=camera.host_ns, device_ns=device_ns)
        try:
            self.queue.put((image,snapshot),timeout=.3)
        except queue.Full:
            raise RuntimeError('大恒录像写入速度不足，已停止并保留已写入的帧。')

    def finish(self):
        while self.thread.is_alive():
            try:
                self.queue.put(None,timeout=.2)
                break
            except queue.Full:
                continue
        self.thread.join()
        if self.error:
            raise self.error


class PreviewSender:
    """Keep local display compression off the camera and video writer threads."""
    def __init__(self, sock, port):
        self.sock, self.port = sock,port
        self.pending = queue.Queue(maxsize=1)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.send,daemon=True)
        self.thread.start()

    def submit(self, image):
        try:
            self.pending.put_nowait(image)
        except queue.Full:
            pass

    def send(self):
        while not self.done.is_set():
            try:
                image = self.pending.get(timeout=.1)
            except queue.Empty:
                continue
            try:
                h,w = image.shape[:2]
                scale = min(1296/w,972/h,1.)
                if scale < 1:
                    image = cv2.resize(image,(round(w*scale),round(h*scale)),interpolation=cv2.INTER_AREA)
                ok, jpeg = cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,88])
                if ok:
                    data = memoryview(jpeg).cast('B')
                    for offset in range(0,len(data),60000):
                        self.sock.sendto(data[offset:offset+60000],('127.0.0.1',self.port))
            except (OSError,cv2.error):
                pass

    def close(self):
        self.done.set()
        self.thread.join(1)


def capture(request, stop):
    port = request.get('port')
    output = request.get('output')
    if output:
        sys.path.insert(0, str(BASE/'_daheng_av'))
        import av
        av.Codec('libx264','w')
    with closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as sock, ExitStack() as stack:
        sock.setblocking(False)
        cam = Camera(request['device'])
        stack.callback(cam.release)
        if 'actual_image' in cam.info:
            report('image_settings', cam.info['actual_image'])
        if port:
            sender = PreviewSender(sock,port)
            stack.callback(sender.close)
        encoder = None
        count = 0
        last_preview = last_progress = 0
        warmup = []
        last = time.monotonic()
        while not stop.is_set():
            image = cam.poll_frame()
            now = time.monotonic()
            if image is None:
                if now-last > 5:
                    raise RuntimeError('大恒相机连续 5 秒无有效图像，请检查连接和触发设置。')
                continue
            last = now
            if output and encoder is None:
                warmup.append((cam.host_ns,cam.timestamp))
                if len(warmup)<9 and (cam.host_ns-warmup[0][0])<1e9:
                    continue
                host_step = median(b[0]-a[0] for a,b in zip(warmup,warmup[1:]))
                tick_step = median(b[1]-a[1] for a,b in zip(warmup,warmup[1:]))
                rate = cam.info.get("fps") or 1e9/max(1,host_step)
                # Only use nanosecond device timestamps if verified against the frame period.
                device_ns = abs(tick_step*rate/1e9-1)<.03
                cam.info['time_source'] = 'device_ns' if device_ns else 'host_perf_counter_ns'
                encoder = Encoder(output, min(500,max(1,rate)))
                stack.callback(encoder.finish)
            if encoder:
                encoder.submit(image, cam, device_ns)
                count += 1
                if now-last_progress > .4:
                    report('frames',count)
                    last_progress = now
            if port and now-last_preview >= .125:
                last_preview = now
                sender.submit(image)
    if encoder:
        report('done',encoder.movie.summary(cam))


def main():
    request = json.loads(sys.argv[1])
    if request.get('scan'):
        report('devices',discover()[2])
        return
    stop = threading.Event()
    threading.Thread(target=commands,args=(stop,),daemon=True).start()
    capture(request, stop)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        report('error',str(exc))
        sys.exit(1)
