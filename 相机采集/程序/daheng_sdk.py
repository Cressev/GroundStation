"""Galaxy SDK access for the capture kit's 64-bit Python. No persistent camera writes."""
from pathlib import Path
import os
import sys
import time
import types
import winreg

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent/'标定依赖'))
import cv2
import numpy as np


def load_galaxy():
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment') as key:
        for i in range(winreg.QueryInfoKey(key)[1]):
            name, value, _ = winreg.EnumValue(key, i)
            if name.upper().startswith(('GALAXY_GENICAM', 'GENICAM_GENTL')):
                os.environ[name] = os.path.expandvars(value)
    gen = Path(os.environ.get('GALAXY_GENICAM_ROOT', r'C:\Program Files\Daheng Imaging\GalaxySDK\GenICam'))
    sdk = gen.parent
    samples = sdk/'Development'/'Samples'/'Python'
    if not (samples/'gxipy').is_dir():
        raise RuntimeError('未安装大恒 Galaxy SDK 的 Python 示例（gxipy）。')
    os.environ['GALAXY_GENICAM_ROOT'] = str(gen)
    os.environ['PATH'] = os.pathsep.join([str(sdk/'APIDll'/'Win64'), str(gen/'bin'/'Win64_x64'), os.environ['PATH']])
    sys.path.insert(0, str(samples))
    # SDK 3.2 imports only the Python 2 alias long from the retired numpy.compat.
    shim = types.ModuleType('numpy.compat')
    shim.long = int
    if int(np.__version__.split('.')[0]) >= 2:
        sys.modules.setdefault('numpy.compat', shim)
    try:
        import gxipy as gx
    finally:
        if sys.modules.get('numpy.compat') is shim:
            del sys.modules['numpy.compat']
    return gx


def discover():
    gx = load_galaxy()
    manager = gx.DeviceManager()
    _, items = manager.update_all_device_list(700)
    devices = [dict(name=d['model_name'], id='Galaxy:'+d['sn'], sn=d['sn'], driver='GalaxySDK')
               for d in items if d.get('sn')]
    return gx, manager, devices


def apply_station_image(control, settings):
    """Apply the selected station profile before streaming, and record hardware readback."""
    for key in ('ExposureAuto', 'GainAuto', 'BalanceWhiteAuto'):
        control.get_enum_feature(key).set('Off')
    actual = {}
    for key, feature, scale in [('exposure_ms', 'ExposureTime', 1000.), ('gain_db', 'Gain', 1.)]:
        value = control.get_float_feature(feature)
        value.set(float(settings[key]) * scale)
        actual[key] = value.get() / scale
    selector = control.get_enum_feature('BalanceRatioSelector')
    previous = selector.get()[1]
    try:
        for channel in ('Red', 'Green', 'Blue'):
            selector.set(channel)
            ratio = control.get_float_feature('BalanceRatio')
            ratio.set(float(settings[channel.lower()]))
            actual[channel.lower()] = ratio.get()
    finally:
        selector.set(previous)
    return actual


class Camera:
    def __init__(self, device):
        self.gx, self.manager, devices = discover()
        if not any(d['sn'] == device['sn'] and d['name'] == device['name'] for d in devices):
            raise RuntimeError('未找到所选大恒相机，请检查连接并刷新相机。')
        self.device = device
        self.cam = None
        self.running = False
        self.incomplete = 0
        try:
            self.cam = self.manager.open_device_by_sn(device['sn'])
        except Exception as exc:
            raise RuntimeError('无法打开大恒相机。请在 Galaxy Viewer 中关闭设备或退出软件，暂停采集仍会占用设备。') from exc
        try:
            control = self.cam.get_remote_device_feature_control()
            for key, required in [('TriggerMode','Off'), ('AcquisitionMode','Continuous')]:
                if control.is_readable(key) and control.get_enum_feature(key).get()[1] != required:
                    raise RuntimeError('请先用 Galaxy Viewer 关闭触发模式，设为连续采集并关闭设备。')
            self.pixel_format = control.get_enum_feature('PixelFormat').get()[1]
            self.info = dict(device, pixel_format=self.pixel_format)
            if device.get('station_image'):
                self.info['actual_image'] = apply_station_image(control, device['station_image'])
            for key in ('Width', 'Height', 'OffsetX', 'OffsetY', 'BinningHorizontal', 'BinningVertical'):
                if control.is_readable(key):
                    self.info[key] = control.get_int_feature(key).get()
            if control.is_readable('CurrentAcquisitionFrameRate'):
                self.info['fps'] = control.get_float_feature('CurrentAcquisitionFrameRate').get()
            self.cam.stream_on()
            self.running = True
        except BaseException:
            self.release()
            raise

    def poll_frame(self, timeout=100):
        raw = self.cam.data_stream[0].get_image(timeout)
        if raw is None:
            return None
        if raw.get_status() != self.gx.GxFrameStatusList.SUCCESS:
            self.incomplete += 1
            return None
        self.host_ns = time.perf_counter_ns()
        self.timestamp = raw.get_timestamp()
        self.frame_id = raw.get_frame_id()
        fmt = raw.get_pixel_format()
        pf = self.gx.GxPixelFormatEntry
        if fmt == pf.BGR8:
            return raw.get_numpy_array().copy()
        if fmt == pf.RGB8:
            return cv2.cvtColor(raw.get_numpy_array(), cv2.COLOR_RGB2BGR)
        if fmt == pf.MONO8:
            return cv2.cvtColor(raw.get_numpy_array(), cv2.COLOR_GRAY2BGR)
        for tile, pattern in {'RG':'RGGB','GR':'GRBG','BG':'BGGR','GB':'GBRG'}.items():
            if fmt == getattr(pf, 'BAYER_'+tile+'8'):
                return cv2.cvtColor(raw.get_numpy_array(), getattr(cv2, f'COLOR_Bayer{pattern}2BGR'))
        raise ValueError(f'当前像素格式为 {self.pixel_format}，请用 Galaxy Viewer 选择 BayerRG8、其他 Bayer8、Mono8、RGB8 或 BGR8。')

    def read(self):
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            frame = self.poll_frame(250)
            if frame is not None:
                return True, frame
        raise RuntimeError('大恒相机 5 秒未收到完整图像，请检查连接和触发设置。')

    def release(self):
        if self.cam is not None:
            try:
                if self.running:
                    self.cam.stream_off()
            finally:
                self.running = False
                self.cam.close_device()
                self.cam = None
