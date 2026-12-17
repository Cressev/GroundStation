"""Run with the capture kit's Python. Keep its Pillow, FFmpeg and DLLs out of Qt."""
import base64
from contextlib import ExitStack
import ctypes
import io
import json
from pathlib import Path
import subprocess
import sys
import threading

_lock = threading.Lock()


def send(kind, *values):
    with _lock:
        print(json.dumps([kind, *values], ensure_ascii=False), flush=True)


def frame(index, image):
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=85)
    send("frame", index, base64.b64encode(buf.getvalue()).decode("ascii"))


def main():
    # The working directory is the original 程序 folder, including its 32-bit runtime.
    base = Path.cwd()
    sys.path.insert(0, str(base))
    import preview_streams
    import record_cameras as rec

    mode, payload = sys.argv[1:]
    request = json.loads(payload)
    if mode == "scan":
        found, daheng = [], []
        try:
            raw = rec.run_text([rec.ffmpeg_path(), "-hide_banner", "-list_devices",
                                "true", "-f", "dshow", "-i", "dummy"], timeout=12)
            found = [d for d in rec.parse_devices(raw) if d["name"] == "LRCP 0G05B10" and d["id"]]
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            send("log", f"全局相机检测失败，{exc}")
        try:
            import daheng_bridge
            daheng = daheng_bridge.scan()
        except (ImportError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            send("log", f"大恒相机检测失败，{exc}")
        high = bool(ctypes.windll.user32.FindWindowW(None, "Mikrotron MotionBLITZ Cube"))
        send("devices", found, high, daheng)
        return 0

    devices = [(item["index"], item["device"]) for item in request["globals"]]
    if mode == "preview":
        def status(index, text):
            send("status", index, text)
        with ExitStack() as stack:
            preview = preview_streams.Preview(devices, request["high"], frame, status, large=True)
            stack.callback(preview.stop)
            preview.start()
            if request.get("daheng"):
                import daheng_bridge
                gx = daheng_bridge.DahengPreview(request["daheng"], frame, status,
                                                 on_settings=lambda values: send("image_settings", values))
                gx.start()
                stack.callback(gx.stop)
            sys.stdin.readline()  # stop command or parent closed
        return 0

    if mode != "record":
        raise ValueError("未知采集操作")
    # The original recorder alone owns each camera. Its local MJPEG copy feeds the UI.
    indices = [i for i, _ in devices]
    if request.get("daheng"):
        indices.append(3)  # The kit reserves 2 for Cube4 and 3 for Galaxy SDK.
    preview = preview_streams.RecordingPreview(indices, frame, max_size=(1296, 972))
    try:
        preview.start()
        request["preview_ports"] = preview.ports
        cmd = [str(base / "_python32" / "python.exe"), "-B", "-u", str(base / "gui_worker.py"),
               json.dumps(request, ensure_ascii=False)]
        with subprocess.Popen(cmd, stdin=sys.stdin, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                              creationflags=rec.CREATE_FLAGS) as proc:
            for line in proc.stdout:
                send("log", line.rstrip())
            return proc.wait()
    finally:
        preview.stop()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        send("log", str(exc))
        sys.exit(1)
