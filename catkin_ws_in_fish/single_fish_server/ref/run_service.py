#!/usr/bin/env python3
"""Run roslaunch with bounded local logs and forward termination to its group."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import signal
import subprocess
import threading
import time


def bound_ros_logs(root):
    """Bound only this service's dedicated ROS directory, never ~/.ros or user data."""
    root = root.resolve()
    if root != (Path.home() / 'groundstation_data/logs/ros').resolve():
        raise ValueError('Unexpected ROS log root')
    if not root.exists():
        return
    directories = sorted((p for p in root.iterdir() if p.is_dir() and not p.is_symlink()),
                         key=lambda p: p.stat().st_mtime, reverse=True)
    for directory in directories[3:]:
        resolved = directory.resolve()
        if resolved.parent == root:
            shutil.rmtree(resolved)
    for path in root.rglob('*.log'):
        if path.is_symlink() or not path.is_file():
            continue
        if root not in path.resolve().parents:
            continue
        if path.stat().st_size > 2 * 1024 * 1024:
            with path.open('wb'):
                pass


def main():
    """Launch only the safe launch file, rotate stdout and bound ROS logs each minute."""
    directory = Path.home() / 'groundstation_data/logs'
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger('single_fish')
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(directory / 'server.log', maxBytes=2*1024*1024,
                                  backupCount=3, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logger.addHandler(handler)
    process = subprocess.Popen(['roslaunch', 'single_fish_server', 'groundstation.launch'],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors='replace', start_new_session=True)

    def stop(signum, frame):
        """Forward shutdown to roslaunch and its children, not unrelated ROS processes."""
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)

    def cleanup():
        """Keep logs bounded while a long-running service is active."""
        while process.poll() is None:
            try:
                bound_ros_logs(directory / 'ros')
            except OSError as error:
                logger.warning('Log cleanup: %s', error)
            time.sleep(60)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=cleanup, daemon=True).start()
    for line in process.stdout:
        logger.info(line.rstrip())
    raise SystemExit(process.wait())


if __name__ == '__main__':
    main()
