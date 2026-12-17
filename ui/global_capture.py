"""Global camera calibration and synchronized capture in the station's center tabs."""
import json
from pathlib import Path
import time

from PyQt5.QtCore import (QByteArray, QProcess, QProcessEnvironment, QSaveFile,
                          QIODevice, QTimer, Qt, QUrl)
from PyQt5.QtGui import QDesktopServices, QPixmap
from PyQt5.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ui.capture_zoom import PreviewLabel
from ui.numeric_inputs import NoWheelComboBox, NoWheelDoubleSpinBox

DEFAULT_KIT = Path(__file__).resolve().parents[1] / "相机采集"
BRIDGE = Path(__file__).with_name("global_capture_worker.py")
DAHENG = 3  # Zero-based, shared with the capture kit's preview ports.
POOL_SETTINGS = dict(exposure_ms=10.0, gain_db=15.0, red=2.984375, green=1.0, blue=2.453125)
# Per-camera baselines used by “恢复水池参数”. Saved profiles take precedence on open.
POOL_PRESETS = {
    "DEMO_CAMERA_1": dict(POOL_SETTINGS, gain_db=18.0),
    "DEMO_CAMERA_2": dict(exposure_ms=10.0, gain_db=14.0, red=2.296875, green=1.0, blue=2.4375),
}


class GlobalCapturePage(QScrollArea):
    def __init__(self, parent=None, kit=None):
        super().__init__(parent)
        self.kit = Path(kit or DEFAULT_KIT)
        self.base = self.kit / "程序"
        self.python = self.kit / "运行环境" / "python.exe"
        self.config = self.base / "camera_config.json"
        self.proc = self.mode = self.pending = None
        self.stopping = self.closing = self.scanned = False
        self.high_available = False
        self.resume = False
        self.keep_zoom = False
        self.saved = []
        self.profiles = {}
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setWidgetResizable(True)
        page = QWidget()
        self.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(9)

        bar = QHBoxLayout()
        self.refresh = QPushButton("刷新相机")
        self.refresh.clicked.connect(self.scan)
        self.preview = QPushButton("打开预览")
        self.preview.clicked.connect(self.toggle_preview)
        self.summary = QLabel("等待检测相机")
        self.summary.setWordWrap(True)
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.refresh)
        bar.addWidget(self.preview)
        layout.addLayout(bar)

        grid = QGridLayout()
        self.checks, self.devices, self.views = [], {}, []
        for i, title in enumerate(("全局相机 1", "全局相机 2", "高速 Cube4", "大恒相机")):
            row, col = ((0, 0), (0, 1), (2, 1), (2, 0))[i]
            header = QHBoxLayout()
            header.setSpacing(4)
            check = QCheckBox(title)
            self.checks.append(check)
            header.addWidget(check)
            grid.addLayout(header, row, col)
            if i != 2:
                choice = NoWheelComboBox()
                choice.setMinimumWidth(65)
                choice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                choice.addItem("未选择")
                self.devices[i] = choice
                header.addWidget(choice, 1)
            else:
                self.high_info = QLabel("需开启 Live")
                self.high_info.setWordWrap(True)
                header.addWidget(self.high_info, 1)
            view = PreviewLabel(title)
            header.addWidget(view.button)
            view.setStyleSheet("PreviewLabel {background:#202a35;color:#dae5ef;border-radius:4px;padding:3px}")
            view.setWordWrap(True)
            view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            view.setMinimumHeight(105)
            view.setMaximumHeight(250)
            self.views.append(view)
            grid.addWidget(view, row + 1, col)
            grid.setRowStretch(row + 1, 1)
            grid.setColumnStretch(col, 1)
        layout.addLayout(grid, 3)

        self.image_box = QGroupBox("大恒全局相机 · 曝光与白平衡")
        controls = QGridLayout(self.image_box)
        self.image_fields = {}
        for n, (key, title, low, high, step, decimals) in enumerate((
                ("exposure_ms", "曝光 (ms)", .02, 1000, 1, 3),
                ("gain_db", "增益 (dB)", 0, 25, .5, 2),
                ("red", "红 R", 1, 7.996093, .05, 6),
                ("green", "绿 G", 1, 7.996093, .05, 6),
                ("blue", "蓝 B", 1, 7.996093, .05, 6))):
            field = NoWheelDoubleSpinBox()
            field.setDecimals(decimals)
            field.setRange(low, high)
            field.setSingleStep(step)
            field.setValue(POOL_SETTINGS[key])
            self.image_fields[key] = field
            row, col = (0, n) if n < 2 else (1, n - 2)
            pair = QHBoxLayout()
            pair.addWidget(QLabel(title))
            pair.addWidget(field, 1)
            controls.addLayout(pair, row, col)
        self.restore_image = QPushButton("恢复水池参数")
        self.restore_image.clicked.connect(self._restore_pool_settings)
        self.apply_image = QPushButton("应用并保存")
        self.apply_image.clicked.connect(self._save_settings)
        controls.addWidget(self.restore_image, 0, 2)
        controls.addWidget(self.apply_image, 2, 2)
        self.image_hint = QLabel()
        self.image_hint.setWordWrap(True)
        controls.addWidget(self.image_hint, 2, 0, 1, 2)
        self.readback = QLabel()
        self.readback.setWordWrap(True)
        self.readback.hide()
        controls.addWidget(self.readback, 3, 0, 1, 3)
        layout.addWidget(self.image_box)
        for field in self.image_fields.values():
            field.valueChanged.connect(self._image_changed)

        calibration = QGroupBox("棋盘标定 · 8 × 11 内角点")
        cal = QGridLayout(calibration)
        self.board = NoWheelComboBox()
        self.board.addItem("请选择格长")
        self.board.addItem("1 cm（10 mm）", 10)
        self.board.addItem("6 cm（60 mm）", 60)
        cal.addWidget(self.board, 0, 0)
        self.calibrate = {}
        for i in self.devices:
            button = QPushButton("标定大恒内参" if i == DAHENG else f"标定全局 {i + 1}")
            button.clicked.connect(lambda checked=False, index=i: self.start_calibration(index))
            self.calibrate[i] = button
            cal.addWidget(button, 0, len(self.calibrate))
        self.cancel = QPushButton("停止标定")
        self.cancel.clicked.connect(self.cancel_calibration)
        cal.addWidget(self.cancel, 1, 3)
        hint = QLabel("S 拍照，Enter 计算，Q 取消。大恒仅标内参，至少 12 张。全局外参按两次 Enter 冻结并确认。")
        hint.setWordWrap(True)
        cal.addWidget(hint, 1, 0, 2, 3)
        results = QPushButton("标定结果")
        results.clicked.connect(lambda: self._open(self.kit / "标定结果"))
        cal.addWidget(results, 2, 3)
        layout.addWidget(calibration)

        recording = QGroupBox("录像")
        rec = QGridLayout(recording)
        rec.addWidget(QLabel("录制时长"), 0, 0)
        self.seconds = NoWheelDoubleSpinBox()
        self.seconds.setRange(.01, 86399.99)
        self.seconds.setValue(16.4)
        self.seconds.setSuffix(" 秒")
        rec.addWidget(self.seconds, 0, 1)
        self.group = QLineEdit()
        self.group.setPlaceholderText("分组名称（可选，自动编号）")
        self.group.setMaxLength(80)
        rec.addWidget(self.group, 0, 2, 1, 2)
        self.output = QLineEdit()
        self.output.setReadOnly(True)
        rec.addWidget(QLabel("保存位置"), 1, 0)
        rec.addWidget(self.output, 1, 1, 1, 2)
        self.browse = QPushButton("选择文件夹")
        self.browse.clicked.connect(self.choose_folder)
        rec.addWidget(self.browse, 1, 3)
        self.start = QPushButton("开始录像")
        self.start.setStyleSheet("QPushButton:enabled {background:#166cb4;color:white;"
                                  "font-weight:bold;border-radius:4px;padding:6px 12px}")
        self.start.clicked.connect(self.start_recording)
        self.stop = QPushButton("提前停止")
        self.stop.clicked.connect(self.stop_recording)
        self.elapsed = QLabel("未录制")
        folder = QPushButton("打开视频目录")
        folder.clicked.connect(lambda: self._open(Path(self.output.text())) if self.output.text() else None)
        rec.addWidget(self.start, 2, 0)
        rec.addWidget(self.stop, 2, 1)
        rec.addWidget(self.elapsed, 2, 2)
        rec.addWidget(folder, 2, 3)
        rec.setColumnStretch(2, 1)
        self.info = QLabel()
        self.info.setWordWrap(True)
        rec.addWidget(self.info, 3, 0, 1, 4)
        layout.addWidget(recording)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setStyleSheet("color:#175d94;font-weight:bold")
        layout.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        self.log.setMinimumHeight(65)
        self.log.setMaximumHeight(160)
        layout.addWidget(self.log, 1)
        for check in self.checks:
            check.toggled.connect(self._sync)
        for index, device in self.devices.items():
            device.currentIndexChanged.connect(
                lambda n, slot=index: self._select_device(slot, n))
        self._sync()

    def _select_device(self, slot, index):
        self.checks[slot].setChecked(index > 0)
        box = self.devices[slot]
        box.setToolTip(box.currentData(Qt.ToolTipRole) or "")
        if slot == DAHENG:
            device = box.currentData() or {}
            sn = device.get("sn")
            self.image_fields["gain_db"].setMaximum(24 if device.get("name") == "MER2-502-79U3C" else 25)
            self.image_box.setTitle(f"大恒曝光与白平衡 · {sn or '未选择'}")
            self.readback.hide()
            self._show_settings(self._saved_settings() or POOL_SETTINGS)
        self._sync()

    def _restore_pool_settings(self):
        sn = (self.devices[DAHENG].currentData() or {}).get("sn")
        self._show_settings(POOL_PRESETS.get(sn, POOL_SETTINGS))

    def _show_settings(self, settings):
        for key, field in self.image_fields.items():
            field.setValue(settings[key])
        self._image_changed()

    def _image_changed(self):
        if self._image_values() != self._saved_settings():
            self.image_hint.setText("尚未应用。点击“应用并保存”后按本机序列号记住参数。")
        else:
            self.image_hint.setText("预览、录像和标定共用。应用后自动重启预览。")

    def _image_values(self):
        return {key: field.value() for key, field in self.image_fields.items()}

    def _saved_settings(self):
        sn = (self.devices[DAHENG].currentData() or {}).get("sn")
        return self.profiles.get(sn, POOL_PRESETS.get(sn))

    def _camera_device(self, index):
        device = self.devices[index].currentData()
        if index == DAHENG and device and self._saved_settings():
            return dict(device, station_image=self._saved_settings())
        return device

    def _save_settings(self):
        device = self.devices[DAHENG].currentData()
        if not device or self.mode not in (None, "preview") or self.stopping:
            return
        try:
            config = json.loads(self.config.read_text(encoding="utf-8-sig"))
            profiles = config.setdefault("daheng_profiles", {})
            profiles[device["sn"]] = self._image_values()
            self._write_config(config)
        except (OSError, ValueError, TypeError) as exc:
            self._message(f"相机参数保存失败，{exc}")
            return
        self.profiles = profiles
        self._image_changed()
        if self.mode == "preview" and self.checks[DAHENG].isChecked():
            self._release(lambda: self.isVisible() and self.toggle_preview(), keep_zoom=True)
        else:
            self._message("参数已保存，下次打开大恒相机时生效。")

    def showEvent(self, event):
        super().showEvent(event)
        if not self.scanned and not self.mode:
            self.scan()
        elif self.resume and not self.mode:
            self.toggle_preview()

    def hideEvent(self, event):
        super().hideEvent(event)
        for view in self.views:
            view.close_zoom()
        if self.mode == "preview" and not self.stopping:
            self._release()

    def _message(self, text):
        self.status.setText(text if len(text) <= 70 else text[:67] + "…")
        self.status.setToolTip(text)
        self.log.appendPlainText(time.strftime("%H:%M:%S  ") + text)

    def _sync(self):
        idle = not self.mode
        ready = self.mode in (None, "preview") and not self.stopping
        self.refresh.setEnabled(ready)
        selected = any(c.isChecked() for c in self.checks)
        self.preview.setEnabled(ready and (selected or self.mode == "preview"))
        self.preview.setText("关闭预览" if self.mode == "preview" else "打开预览")
        for i, choice in self.devices.items():
            choice.setEnabled(idle and choice.count() > 1)
            self.checks[i].setEnabled(idle and bool(choice.currentData()))
            self.calibrate[i].setEnabled(ready and bool(choice.currentData()))
        self.checks[2].setEnabled(idle and self.high_available)
        device = self.devices[DAHENG].currentData()
        # Galaxy colour models share these controls. Saved values are keyed by serial.
        self.image_box.setVisible(bool(device and device.get("sn") and
                                       device.get("name", "").strip().upper().endswith("C")))
        self.image_box.setEnabled(ready and (idle or self.checks[DAHENG].isChecked()))
        for widget in (self.seconds, self.group, self.browse, self.board):
            widget.setEnabled(ready)
        self.cancel.setEnabled(self.mode == "calibrate" and not self.stopping)
        self.start.setEnabled(ready and selected)
        self.stop.setEnabled(self.mode == "record" and not self.stopping)

    def _open(self, path):
        if not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self._message(f"无法打开目录 {path}")

    def _set_folder(self, path):
        self.output.setText(str(path))
        self.output.setToolTip(str(path))

    def _write_config(self, config):
        data = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()
        target = QSaveFile(str(self.config))
        if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
            raise OSError(target.errorString())

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "视频保存位置", self.output.text())
        if not path:
            return
        try:
            config = json.loads(self.config.read_text(encoding="utf-8-sig"))
            config["output_directory"] = str(Path(path))
            self._write_config(config)
            self._set_folder(Path(path))
            self._message("已更新本地地面站的视频保存位置")
        except (OSError, ValueError) as exc:
            self._message(f"保存位置更新失败，{exc}")

    def scan(self):
        if self.mode == "preview":
            self._release(self.scan)
            return
        if self.mode:
            return
        try:
            from 相机采集.程序.capture_setup import prepare_capture
            prepare_capture(self.kit)
            config = json.loads(self.config.read_text(encoding="utf-8-sig"))
            self.saved = config.get("global_devices", [])
            self.profiles = config.get("daheng_profiles", {})
            self._set_folder(self.kit / config["output_directory"])
            if not self.scanned:
                self.seconds.setValue(float(config["duration_seconds"]))
            high = config["high_speed"]
            w, h = config["global_size"]
            self.info.setText(f"全局 {w} × {h} · {config['global_fps']} fps    "
                              f"Cube4 {high['fps']} fps，机内缓存约 {high['max_record_seconds']} 秒。"
                              "各路软件联动，曝光未硬件同步。")
        except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
            self._message(f"无法读取采集配置，请检查 {self.config}。{exc}")
            return
        self._message("正在检测相机…")
        self._launch("scan", {})

    def _devices_found(self, found, high, daheng=()):
        old = [self.devices[i].currentData() for i in range(2)]
        ids = [d["id"] for d in found]
        remaining = list(ids)
        picks = [None, None]
        for i in range(2):
            prior = old[i] or (self.saved[i] if i < len(self.saved) else {})
            if prior.get("id") in remaining:
                picks[i] = prior["id"]
                remaining.remove(picks[i])
        for i in range(2):
            box = self.devices[i]
            if not picks[i] and remaining:
                picks[i] = remaining.pop(0)
            box.clear()
            box.addItem("未选择" if found else "未检测到相机")
            for n, device in enumerate(found, 1):
                suffix = device["id"].split("#")
                short_id = suffix[-2] if len(suffix) > 1 else suffix[0]
                box.addItem(f"{n} · {short_id}", device)
                box.setItemData(n, device["name"] + "\n" + device["id"], Qt.ToolTipRole)
            box.setCurrentIndex(ids.index(picks[i]) + 1 if picks[i] else 0)
            self.checks[i].setChecked(bool(picks[i]))
        self.high_available = high
        self.checks[2].setChecked(high)
        self.high_info.setText("请开启 Live" if high else "未启动")
        self.high_info.setToolTip("请打开 MotionBLITZ 并开启 Live 预览")
        box = self.devices[DAHENG]
        previous = box.currentData()
        box.clear()
        box.addItem("请选择设备" if daheng else "未检测到大恒")
        for n, device in enumerate(daheng, 1):
            box.addItem(f"{device['sn']} · {device['name']}", device)
            box.setItemData(n, box.itemText(n), Qt.ToolTipRole)
            if (previous and previous["sn"] == device["sn"]) or (not previous and len(daheng) == 1):
                box.setCurrentIndex(n)
        self.summary.setText(f"全局 {len(found)} 台 · 大恒 {len(daheng)} 台")
        self.scanned = True
        self._message("双击预览可放大画面。如设备被占用，请在 Galaxy Viewer 中关闭设备。" if daheng
                      else "未检测到大恒相机。请检查连接后点击“刷新相机”。")

    def _selection(self):
        selected = []
        for i in range(2):
            box = self.devices[i]
            if self.checks[i].isChecked():
                if not box.currentData():
                    raise ValueError(f"请先为全局相机 {i + 1} 选择在线设备。")
                selected.append({"index": i, "device": box.currentData()})
        if len({d["device"]["id"] for d in selected}) != len(selected):
            raise ValueError("两路全局相机不能使用同一设备。")
        high = self.checks[2].isChecked()
        gx = self._camera_device(DAHENG) if self.checks[DAHENG].isChecked() else None
        if not selected and not high and not gx:
            raise ValueError("请至少勾选一台相机。")
        return {"globals": selected, "high": high, "daheng": gx}

    def toggle_preview(self):
        if self.mode == "preview":
            self._release()
        elif not self.mode:
            self.resume = False
            try:
                request = self._selection()
            except ValueError as exc:
                self._message(str(exc))
                return
            self._message("正在打开预览…")
            self._launch("preview", request)

    def start_calibration(self, index):
        device = self._camera_device(index)
        square = self.board.currentData()
        if not square or not device:
            self._message("请先选择在线设备和标定板格长。")
            return
        request = {"slot": index + 1, "device": device, "square_mm": square}
        if index == DAHENG:
            request["listen_stop"] = True
        self._begin("calibrate", request)

    def start_recording(self):
        try:
            request = self._selection()
            if not self.output.text() or not Path(self.output.text()).is_dir():
                raise ValueError("视频目录不存在，请重新选择文件夹。")
            name = self.group.text().strip()
            if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name) or name.endswith("."):
                raise ValueError("分组名称含无效字符，或以点结尾。")
            request.update(seconds=self.seconds.value(), output_directory=self.output.text(), group_label=name)
            self._begin("record", request)
        except ValueError as exc:
            self._message(str(exc))

    def _begin(self, mode, request):
        if self.mode == "preview":
            self.resume = True
            self._release(lambda: self._begin(mode, request), keep_zoom=mode == "record")
        elif not self.mode:
            self.result = None
            if mode == "record":
                self.elapsed.setText("准备中")
                self._message("正在准备录像，请勿操作 Cube4 原厂软件。" if request["high"] else "正在准备录像…")
            else:
                self.soft_cancel = request.get("listen_stop", False)
                label = "大恒相机内参" if self.soft_cancel else f"全局相机 {request['slot']}"
                self._message(f"正在标定{label}，请在标定窗口中操作。")
            self._launch(mode, request)

    def _launch(self, mode, request):
        args = [str(self.base / "calibration_worker.py")] if mode == "calibrate" else [str(BRIDGE), mode]
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.remove("PYTHONHOME")
        env.remove("PYTHONPATH")
        env.insert("PYTHONNOUSERSITE", "1")
        env.insert("PYTHONDONTWRITEBYTECODE", "1")
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(self.base))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(self._read)
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(self._error)
        self.proc, self.mode = proc, mode
        self.buffer = bytearray()
        self.last_frames = {}
        if mode in ("preview", "record"):
            for i, view in enumerate(self.views):
                if self.checks[i].isChecked():
                    if i == 2 and mode == "record":
                        view.set_status("高速录像请查看原厂软件")
                    else:
                        view.set_status("等待画面…")
                        self.last_frames[i] = time.monotonic()
            self.started_at = None
            self.timer.start()
        self._sync()
        proc.start(str(self.python), ["-B", "-X", "utf8", "-u", *args, json.dumps(request, ensure_ascii=False)])

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.log.appendPlainText(f"无法启动 {self.python}，{self.proc.errorString()}")
            self._finished(1)

    def _read(self):
        self.buffer.extend(bytes(self.proc.readAllStandardOutput()))
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            if self.mode != "calibrate" and text.startswith("["):
                try:
                    kind, *data = json.loads(text)
                except ValueError:
                    self.log.appendPlainText(text)
                    continue
                if kind == "devices":
                    self._devices_found(*data)
                    continue
                if kind == "image_settings":
                    self.readback.setText(("相机当前值  曝光 {exposure_ms:g} ms    增益 {gain_db:g} dB"
                                           "    R {red:.4f}    G {green:.4f}    B {blue:.4f}").format(**data[0]))
                    self.readback.show()
                    continue
                if kind == "frame":
                    index, encoded = data
                    pix = QPixmap()
                    if pix.loadFromData(QByteArray.fromBase64(encoded.encode("ascii"))):
                        self.views[index].set_frame(pix)
                        self.last_frames[index] = time.monotonic()
                        if self.mode == "preview" and self.status.text() == "正在打开预览…":
                            self.status.setText("实时预览中。更换设备前请关闭预览。")
                    continue
                if kind == "status":
                    index, text = data
                    self.last_frames.pop(index, None)
                    if self.views[index].text() == text:
                        continue
                    self.views[index].set_status(text)
                elif kind == "log":
                    text = data[0]
            if self.mode == "record":
                if text.startswith("RESULT_JSON="):
                    self.result = json.loads(text.split("=", 1)[1])
                    self.proc.closeWriteChannel()
                    continue
                if text.startswith("录制中"):
                    self.started_at = time.monotonic()
                    text = text.replace("Ctrl+C提前停止", "点击“提前停止”可结束录像")
                if text.startswith(("录制结束", "正在停止", "正在等待高速")):
                    self.started_at = None
                    self.elapsed.setText("保存中")
                    self.stopping = True
                    self._sync()
            self._message(text)

    def _tick(self):
        now = time.monotonic()
        if self.started_at is not None:
            self.elapsed.setText(f"已录制 {now - self.started_at:.1f} 秒")
        for i, last in list(self.last_frames.items()):
            if now - last > 6:
                self.views[i].set_status("暂无画面，请检查相机连接和占用")
                del self.last_frames[i]

    def _release(self, then=None, *, keep_zoom=False):
        if self.stopping:
            return
        self.pending = then
        self.keep_zoom = keep_zoom
        self.stopping = True
        self._sync()
        self.status.setText("正在释放预览相机…")
        self.status.setToolTip("")
        self.proc.closeWriteChannel()

    def stop_recording(self):
        if self.mode == "record" and not self.stopping:
            self.proc.write(b"stop\n")
            self.stopping = True
            self._sync()
            self._message("正在停止录像，等待保存完成…")

    def cancel_calibration(self):
        if self.mode != "calibrate" or self.stopping or not self.proc.processId():
            return
        # Stop the calibration worker and its FFmpeg child, never a recording.
        proc = self.proc
        self.stopping = True
        self._sync()
        self._message("正在停止标定…")
        if self.soft_cancel:
            proc.write(b"stop\n")
            return
        killer = QProcess(self)
        def done(code):
            if code and self.proc is proc:
                self.stopping = False
                self._sync()
                self._message("停止失败，请在标定窗口按 Q 取消。")
            killer.deleteLater()
        killer.finished.connect(done)
        killer.errorOccurred.connect(lambda e: done(1) if e == QProcess.FailedToStart else None)
        killer.start("taskkill.exe", ["/PID", str(proc.processId()), "/T", "/F"])

    def _finished(self, code):
        self._read()
        self.readback.hide()
        self.timer.stop()
        mode, stopping, then = self.mode, self.stopping, self.pending
        self.proc.deleteLater()
        self.proc = self.mode = self.pending = None
        self.stopping = False
        self._sync()
        # Preview and recording use separate processes for the same selected cameras.
        switching = self.keep_zoom or (mode == "record" and self.resume)
        self.keep_zoom = False
        for view in self.views:
            if not switching or self.closing or not self.isVisible():
                view.close_zoom()
            view.set_status("未预览")
        if self.closing:
            return
        if mode == "preview":
            self._message("预览已关闭" if not code else "预览异常结束，请查看日志。")
            if then:
                then()
            return
        if mode == "scan":
            if code:
                self._message("设备检测失败，请检查采集程序和相机连接。")
            return
        if mode == "calibrate":
            if stopping or code == 2:
                self._message("标定已取消，已保存的照片和参数保留。")
            else:
                self._message("标定未完成，请查看日志。" if code else "标定完成，参数已保存。")
        elif mode == "record":
            self.elapsed.setText("未录制")
            if code or not self.result:
                self._message("录像未完全成功，请查看日志。")
            elif self.result["status"] == "cancelled":
                self._message("已取消，未录到视频。")
            elif self.result["status"] == "completed_with_warnings":
                self._message("录像已保存，存在警告，请检查本组采集报告。")
            else:
                self._message("已提前停止并保存。" if self.result.get("stopped_early") else "录像已保存。")
        if self.resume and self.isVisible():
            self.toggle_preview()

    def shutdown(self):
        if self.mode in ("record", "calibrate") or self.pending:
            self._message("请先停止录像或标定，等待保存完成后再关闭地面站。")
            return False
        self.closing = True
        if self.proc:
            proc = self.proc
            proc.closeWriteChannel()
            if not proc.waitForFinished(1500) and proc.state() != QProcess.NotRunning:
                self.closing = False
                self._message("正在释放相机，请稍后再关闭。")
                return False
        return True
