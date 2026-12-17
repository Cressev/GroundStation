"""Prepare writable, per-installation data for both capture front ends."""
from pathlib import Path
import json


def prepare_capture(kit):
    kit = Path(kit)
    config = kit / "程序" / "camera_config.json"
    if not config.exists():
        example = config.with_name("camera_config.example.json")
        defaults = example.read_bytes()
        json.loads(defaults.decode("utf-8-sig"))
        try:
            with config.open("xb") as stream:
                stream.write(defaults)
        except FileExistsError:
            pass  # The other front end initialized it first.
    for name in ("录像", "标定结果"):
        (kit / name).mkdir(exist_ok=True)
