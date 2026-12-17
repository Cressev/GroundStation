"""使用已安装的 MotionBLITZ 1.11.x 界面控制旧款 Cube4。

不猜测以太网端口、GenICam节点或DLL函数签名。需要桌面解锁，录制时勿操作该窗口。
首次拍摄前须在原厂软件中按 README 核对设置；程序检查窗口状态和REC头。
"""
from __future__ import annotations
import os
from pathlib import Path
import re
import struct
import time


class Cube4:
    def __init__(self, settings):
        # Python是64位、原厂程序是32位，Win32后端仍可按窗口句柄操控。
        import site
        deps = Path(__file__).resolve().parent / ('_ui_deps32' if struct.calcsize('P') == 4 else '_deps')
        site.addsitedir(str(deps))
        for folder in ('win32', 'win32/lib', 'Pythonwin'):
            site.addsitedir(str(deps / folder))
        if (deps / 'pywin32_system32').exists():
            self.dll_directory = os.add_dll_directory(str(deps / 'pywin32_system32'))
        from pywinauto import Application, Desktop
        self.Desktop = Desktop
        self.settings = settings
        self.started = False
        self.app = Application(backend='win32').connect(title='Mikrotron MotionBLITZ Cube', timeout=5)
        self.main = self.app.window(handle=self.app.window(title='Mikrotron MotionBLITZ Cube').handle)

    def _dialog(self, title, timeout=8):
        dialog = self.app.window(title=title)
        dialog.wait('exists visible', timeout=timeout)
        return self.app.window(handle=dialog.handle)

    def _status(self):
        bars = [w for w in self.main.descendants() if 'statusbar' in w.class_name().lower()]
        return ' '.join(' '.join(w.texts()) for w in bars)

    def prepare(self):
        print('正在检查 MotionBLITZ 录制模式……', flush=True)
        self.main.restore()
        self.main.set_focus()
        # 若上次检查留下此非模态窗口，复用它；不需要用户反复设置。
        settings = self.app.window(title='Recording Settings')
        if not settings.exists(timeout=.2) or not settings.is_visible():
            self.main.menu_select('Record->Record settings...')
            settings = self._dialog('Recording Settings')
        settings = self.app.window(handle=settings.handle)
        combos = [w for w in settings.descendants() if 'combobox' in w.class_name().lower() and w.control_id() == 32]
        if len(combos) != 1:
            raise RuntimeError('无法唯一识别Cube4录制方式，停止以免导出旧环形缓存。')
        from pywinauto.controls.win32_controls import ComboBoxWrapper
        mode = ComboBoxWrapper(combos[0].handle)
        choices = mode.item_texts()
        choices = [value for value in choices if value.lower().startswith('non circular')]
        if len(choices) != 1:
            raise RuntimeError('原厂软件未提供可识别的非循环录制模式。')
        if mode.selected_text() != choices[0]:
            mode.select(choices[0])
            time.sleep(.3)
        for caption in ('AutoSave to PC HDD', 'Standby', 'Trigger With External Signal'):
            matches = [w for w in settings.descendants() if w.is_visible() and w.window_text() == caption]
            if matches:
                from pywinauto.controls.win32_controls import ButtonWrapper
                control = ButtonWrapper(matches[0].handle)
                if control.get_check_state():
                    control.click()
        buttons = [w for w in settings.descendants() if w.control_id() == 31 and 'CommandButton' in w.class_name()]
        if len(buttons) != 1:
            raise RuntimeError('无法识别录制设置关闭按钮。')
        buttons[0].click()
        if not self.main.is_enabled():
            raise RuntimeError('MotionBLITZ被对话框阻挡，请关闭对话框后重试。')
        print('正在读取高速相机参数……', flush=True)
        status = self.inspect_settings()
        required = self.settings
        dimensions = f"{required['width']}x{required['height']}"
        if status['width'] != required['width'] or status['height'] != required['height']:
            raise RuntimeError(f'Cube4当前状态不符：{status}。请在 MotionBLITZ 中设置 {dimensions}、{required["fps"]} fps。')
        if status['gain'] != required['gain']:
            raise RuntimeError(f'Cube4增益不是4：{status}。请按图片调整 Camera Setup。')
        for name in ('shutter_us', 'black_level'):
            if status[name] != required[name]:
                raise RuntimeError(f'Cube4的{name}为{status[name]}，要求{required[name]}。请调整Camera Setup。')
        if status['fps'] != required['fps']:
            print(f'正在将高速相机帧率由 {status["fps"]:g} 设置为 {required["fps"]:g} fps……', flush=True)
            self.configure_fps(required['fps'])
            status = self.inspect_settings()
            for name in ('width', 'height', 'fps', 'shutter_us', 'black_level', 'gain'):
                if status[name] != required[name]:
                    raise RuntimeError(f'调整帧率后相机参数未匹配：{name}={status[name]}，要求 {required[name]}；请在 MotionBLITZ 检查。')
        live_item = self.main.menu().get_menu_path('Record->Live')[-1]
        if live_item.is_checked():
            self.main.menu_select('Record->Live')
            time.sleep(.3)
        if not self.main.menu().get_menu_path('Record->Start Recording')[-1].is_enabled():
            raise RuntimeError('Cube4 Start Recording 不可用，请先结束播放或Live模式。')
        # 传感器参数从原厂设置窗口读取，确认后才允许开始实验。
        print(f'Cube4实际参数检查通过：{dimensions}、{required["fps"]}fps、{required["shutter_us"]}μs、黑电平{required["black_level"]}、增益{required["gain"]}。', flush=True)

    def open_camera_setup(self):
        self.main.menu_select('Camera->Camera Setup...')
        time.sleep(.3)
        warnings = [w for w in self.app.windows() if w.class_name() == '#32770' and w.is_visible()]
        if warnings:
            if len(warnings) != 1:
                raise RuntimeError('相机设置出现多个对话框，停止操作。')
            warning = self.app.window(handle=warnings[0].handle)
            text = ' '.join(w.window_text() for w in warning.descendants())
            if 'Changing parameters in Camera Setup' not in text:
                raise RuntimeError('未知原厂提示：'+text)
            # 启动录制已明确提示覆盖机内旧缓存；仅同意已知的参数窗口警告。
            warning.child_window(control_id=6).click()
        return self._dialog('Camera Setup')

    @staticmethod
    def close_camera_setup(setup):
        close_buttons = [w for w in setup.descendants() if w.control_id() == 46]
        if close_buttons:
            close_buttons[0].click()

    def configure_fps(self, fps):
        setup = self.open_camera_setup()
        try:
            controls = [w for w in setup.descendants() if w.is_visible()]
            edits = [w for w in controls if w.control_id() == 56 and 'TextBox' in w.class_name()]
            buttons = [w for w in controls if w.control_id() == 41 and w.window_text() == 'Apply']
            if len(edits) != 1 or len(buttons) != 1:
                raise RuntimeError('无法定位原厂软件的帧率或 Apply 控件，请手动设置后重试。')
            edits[0].set_edit_text(str(fps))
            buttons[0].click()
            time.sleep(.5)
        finally:
            self.close_camera_setup(setup)

    def inspect_settings(self):
        setup = self.open_camera_setup()
        try:
            controls = [w for w in setup.descendants() if w.is_visible()]
            by_id = {w.control_id(): w for w in controls if w.control_id() != 0}
            def number(control_id):
                return float(by_id[control_id].window_text().replace(',', '.'))
            from pywinauto.controls.win32_controls import ButtonWrapper
            def checked(control_id):
                return ButtonWrapper(by_id[control_id].handle).get_check_state() == 1
            gains = [value for value, control_id in ((1,15),(2,16),(4,17)) if checked(control_id)]
            if len(gains) != 1:
                raise RuntimeError('无法读取Cube4实际增益。')
            if any(checked(control_id) for control_id in (3,6,7)):
                raise RuntimeError('请关闭Enable Sync In、Max及Low Light后重新开始。')
            if not checked(67) or not checked(68):
                raise RuntimeError('请启用居中ROI和Fixed Frame Geometry。')
            self.actual_settings = dict(width=number(54),height=number(53),fps=number(56),
                                        shutter_us=number(5),black_level=number(14),gain=gains[0],
                                        max_record_seconds=number(57))
            return self.actual_settings
        finally:
            self.close_camera_setup(setup)

    def start(self):
        self.main.set_focus()
        # 先标记可能已启动，确保后续异常仍调用停止。
        self.started = True
        self.main.menu_select('Record->Start Recording')
        time.sleep(.15)
        dialogs = [w.window_text() for w in self.app.windows() if w.is_visible() and
                   w.handle != self.main.handle and w.class_name() == '#32770']
        if dialogs:
            raise RuntimeError(f'Cube4开始拍摄时出现提示，请处理后重试：{dialogs}')

    def stop(self):
        self.main.set_focus()
        self.main.type_keys('{F12}', pause=.02)
        time.sleep(.3)

    def export_rec(self, destination):
        from rec_to_video import read_header
        destination = Path(destination).resolve()
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        existing = self.app.window(title='Rec File - Save')
        if not existing.exists(timeout=.2) or not existing.is_visible():
            deadline = time.monotonic() + 20
            while not self.main.menu().get_menu_path('File->Save Rec...')[-1].is_enabled():
                if time.monotonic() > deadline:
                    raise RuntimeError('停止后Save Rec仍不可用，请检查Cube4录制状态。')
                time.sleep(.2)
            self.main.menu_select('File->Save Rec...')
        dialog = self._dialog('Rec File - Save')
        # 原厂保存窗使用VB6文件列表；通过系统File Dialog选择完整中文路径。
        current = [w for w in self.app.windows() if w.class_name() == '#32770' and w.is_visible()]
        if not current:
            dialog.child_window(title='File Dialog...', class_name_re='.*CommandButton').click()
        deadline = time.monotonic() + 8
        file_dialog = None
        while time.monotonic() < deadline:
            found = [w for w in self.app.windows() if w.class_name() == '#32770' and w.is_visible()]
            if len(found) == 1:
                file_dialog = self.app.window(handle=found[0].handle)
                break
            time.sleep(.1)
        if file_dialog is None:
            raise RuntimeError('未找到原厂保存文件对话框；请手动导出REC并运行 rec_to_video.py。')
        # Win7与新版系统通用对话框的文件名Edit分别使用1148/1001。
        edits = [w for w in file_dialog.descendants() if w.class_name() == 'Edit' and
                 w.control_id() in (1001, 1148) and w.is_visible()]
        if len(edits) != 1:
            raise RuntimeError('无法唯一识别原厂文件名输入框。')
        edits[0].set_edit_text(str(destination))
        file_dialog.child_window(control_id=1, class_name='Button').click()
        dialog.wait('visible', timeout=5)
        # 保留当前默认 From/To（刚录完的全部有效帧），不写未采集的尾部帧。
        dialog.child_window(title='Save', class_name_re='.*CommandButton').click()
        print(f'正在下载高速相机原始录像：{destination}', flush=True)
        deadline = time.monotonic() + 1200
        while time.monotonic() < deadline:
            time.sleep(.5)
            if destination.exists():
                try:
                    meta = read_header(destination)
                    if meta['frames'] > 0:
                        break
                except (OSError, ValueError, KeyError):
                    pass
        else:
            raise RuntimeError('Cube4下载超时。请保留相机缓存，完成原厂Save Rec后重新转换。')
        if dialog.exists() and dialog.is_visible():
            dialog.child_window(title_re='^&?Close$', class_name_re='.*CommandButton').click()
        return destination
