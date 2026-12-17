"""回归检查：预览图像切换为文字时，不能把控制区挤出窗口。"""
import unittest

import camera_gui as gui
from PIL import Image


class FakePreview:
    def stop(self):
        pass


class PreviewLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = gui.tk.Tk()
        self.root.withdraw()
        self.app = gui.CameraApp(self.root, auto_refresh=False)
        self.preview_panel = self.app.preview_labels[0].master
        while not isinstance(self.preview_panel, gui.ttk.LabelFrame):
            self.preview_panel = self.preview_panel.master
        self.root.update_idletasks()

    def tearDown(self):
        for callback in self.root.tk.splitlist(self.root.tk.call('after', 'info')):
            self.root.after_cancel(callback)
        self.root.destroy()

    def show_frames(self):
        self.app.preview = FakePreview()
        for index in range(3):
            self.app.latest_frames[index] = Image.new('RGB', (320, 240))
        self.app.poll()
        self.root.update_idletasks()

    def assert_compact_preview(self):
        self.root.update_idletasks()
        self.assertLessEqual(self.preview_panel.winfo_reqwidth(), 1050)
        self.assertLessEqual(self.preview_panel.winfo_reqheight(), 320)

    def test_stop_after_first_frame_keeps_preview_size(self):
        self.show_frames()
        self.app.stop_preview()
        self.assert_compact_preview()
        self.assertTrue(all(str(label.cget('image')) == ''
                            for label in self.app.preview_labels))

    def test_error_after_first_frame_keeps_preview_size(self):
        self.show_frames()
        for index in range(3):
            self.app.events.put(('preview_status', (index, '预览失败，请检查相机连接或其他软件是否占用')))
        self.app.poll()
        self.assert_compact_preview()

    def test_repeated_preview_switches_keep_preview_size(self):
        for _ in range(3):
            self.show_frames()
            self.assert_compact_preview()
            self.app.stop_preview()
            self.assert_compact_preview()

    def test_recording_transition_preserves_fixed_preview_size(self):
        self.show_frames()
        self.app.stop_preview(preserve_frame=True)
        self.assert_compact_preview()


if __name__ == '__main__':
    unittest.main()
