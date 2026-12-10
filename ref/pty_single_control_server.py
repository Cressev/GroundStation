#!/usr/bin/env python3
"""Orange Pi-only isolated ROS/PTY test server; never opens a real UART."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import time

SOURCE_ROOT = Path(os.environ.get('SINGLE_TEST_ROOT', str(Path.home()/'single_control_test')))
OUTPUT = SOURCE_ROOT/'evidence'
MAX_SECONDS = 240


def make_oracle():
    """Compile the unchanged project's CMD_Handle function as a host-side parser oracle."""
    firmware = (SOURCE_ROOT/'Fish_board_main.c').read_bytes()
    function = firmware[firmware.index(b'void CMD_Handle()'):firmware.index(b'void HAL_UART_RxCpltCallback')]
    prefix = b'''#include <stdint.h>\n#include <string.h>\nuint8_t DataBuff[500];
double A,fre,bias,angle; int RxLine; int htim2; double chest;
#define TIM_CHANNEL_1 1
#define __HAL_TIM_SET_COMPARE(timer,channel,value) (chest=(value))
'''
    suffix = b'''\nvoid apply(const unsigned char *frame,double *out) {
memcpy(DataBuff,frame,6); CMD_Handle(); out[0]=A;out[1]=fre;out[2]=bias;out[3]=chest;
}\n'''
    library = OUTPUT/'fish_board_parser.so'
    subprocess.run(['cc','-shared','-fPIC','-x','c','-','-o',str(library)],
                   input=prefix+function+suffix, check=True, capture_output=True)
    oracle = ctypes.CDLL(str(library))
    oracle.apply.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_double)]
    return oracle, hashlib.sha256(firmware).hexdigest()


def main():
    """Start a separate ROS master and same production node with only a PTY transport."""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    oracle, firmware_hash = make_oracle()
    master, slave = pty.openpty()
    device = os.ttyname(slave)
    assert device.startswith('/dev/pts/')
    env = dict(os.environ, ROS_MASTER_URI='http://127.0.0.1:11321',
               ROS_HOSTNAME='127.0.0.1', ROS_LOG_DIR=str(OUTPUT/'ros'),
               ROS_PACKAGE_PATH=str(SOURCE_ROOT)+':'+os.environ.get('ROS_PACKAGE_PATH',''),
               PYTHONUNBUFFERED='1')
    log = (OUTPUT/'launch.log').open('w')
    process = subprocess.Popen(['roslaunch','single_fish_server','groundstation.launch',
        'enable_imu:=false','enable_camera:=false','enable_control:=true',
        'serial_port:='+device,'server_port:=19999'],env=env,
        stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    (OUTPUT/'ready.json').write_text(json.dumps(dict(pty=device,port=19999,pid=process.pid,
        firmware_sha256=firmware_hash,real_uart=False)),encoding='utf-8')
    frames, buffer, stream = [], b'', bytearray()
    start = time.monotonic()
    try:
        while time.monotonic()-start < MAX_SECONDS and not (OUTPUT/'stop').exists():
            if process.poll() is not None:
                raise RuntimeError('Isolated ROS test service exited')
            if not select.select([master],[],[],.05)[0]:
                continue
            chunk = os.read(master,4096)
            stream.extend(chunk)
            buffer += chunk
            while len(buffer) >= 6:
                frame, buffer = buffer[:6], buffer[6:]
                assert frame[0] in (0xAA,0xBB,0xCC,0xDD) and frame[-1] == 0xFF,frame.hex()
                result = (ctypes.c_double*4)()
                oracle.apply(frame,result)
                frames.append(dict(t=time.monotonic()-start,hex=frame.hex(),
                                   A=result[0],frequency=result[1],bias=result[2],chest=result[3]))
                (OUTPUT/'frames.json').write_text(json.dumps(frames,indent=2),encoding='utf-8')
                (OUTPUT/'uart.bin').write_bytes(stream)
        assert not buffer, 'Incomplete UART frame'
    finally:
        os.killpg(process.pid,signal.SIGINT) if process.poll() is None else None
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGTERM)
            process.wait(timeout=5)
        log.close()
        os.close(master)
        os.close(slave)
    (OUTPUT/'summary.json').write_text(json.dumps(dict(real_uart=False,
        frames=len(frames),bytes=len(stream),complete_frames=not buffer,
        firmware_sha256=firmware_hash)),encoding='utf-8')


if __name__ == '__main__':
    main()
