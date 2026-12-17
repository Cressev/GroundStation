"""全局、Cube4 和大恒相机采集界面：独立勾选，后台录制。"""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
from pathlib import Path

from PIL import Image, ImageTk
import record_cameras as rec
from capture_setup import prepare_capture
from preview_streams import Preview, RecordingPreview
import daheng_bridge
from preview_zoom import ZoomView


class CameraApp:
    def __init__(self, root, auto_refresh=True):
        self.root = root
        self.root.title('相机视频采集')
        self.root.geometry('1080x800')
        self.root.minsize(930, 735)
        self.events = queue.Queue()
        self.process = None
        self.calibration_process = None
        self.calibration_cancel_requested = False
        self.result_info = None
        self.preview = None
        self.gx_preview = None
        self.gx_devices = {}
        self.gx_choice = tk.StringVar(value='未选择')
        self.record_preview = None
        self.preview_images = {}
        self.preview_sources = {}
        self.zoom_views = {}
        self.zoom_buttons = []
        self.latest_frames = {}
        self.frames_lock = threading.Lock()
        self.devices = {}
        self.previous_ids = [None, None]
        self.auto_preview_on_first_refresh = auto_refresh
        self.vars = [tk.BooleanVar(value=False) for _ in range(4)]
        self.choices = [tk.StringVar(value='未选择') for _ in range(2)]
        self.status = tk.StringVar(value='请刷新设备，并勾选需要采集的相机')
        self.seconds = tk.StringVar(value='16.4')
        self.group_label = tk.StringVar(value='')
        prepare_capture(rec.PROJECT)
        config = json.loads((rec.BASE/'camera_config.json').read_text(encoding='utf-8-sig'))
        self.output_directory = tk.StringVar(value=str((rec.PROJECT / config.get('output_directory', 'Videos')).resolve()))
        frame = ttk.Frame(root, padding=8)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='相机视频采集', font=('Microsoft YaHei UI', 18, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='大恒相机使用前请在 Galaxy Viewer 中关闭设备。标定窗口按 S 拍照，Enter 计算，Q 退出。').pack(anchor='w', pady=(1, 5))
        group = ttk.LabelFrame(frame, text='相机选择', padding=8)
        group.pack(fill='x')
        self.combos = []
        for i in range(2):
            row = ttk.Frame(group)
            row.pack(fill='x', pady=2)
            ttk.Checkbutton(row, text=f'全局相机 {i+1}', variable=self.vars[i]).pack(side='left')
            combo = ttk.Combobox(row, textvariable=self.choices[i], state='readonly', width=45)
            combo.pack(side='left', fill='x', expand=True, padx=(12, 0))
            self.combos.append(combo)
        row = ttk.Frame(group)
        row.pack(fill='x', pady=2)
        ttk.Checkbutton(row, text='高速相机 Cube4', variable=self.vars[2]).pack(side='left')
        self.high_label = ttk.Label(row, text='需要 MotionBLITZ 软件及相机连接')
        self.high_label.pack(side='left', padx=12)
        ttk.Checkbutton(row, text='大恒相机', variable=self.vars[3]).pack(side='left',padx=(12,4))
        self.gx_combo = ttk.Combobox(row, textvariable=self.gx_choice, state='readonly', width=33)
        self.gx_combo.pack(side='left',fill='x',expand=True)
        board_row = ttk.Frame(group)
        board_row.pack(fill='x', pady=(8, 0))
        ttk.Label(board_row, text='标定板（8×11 内角点，每格边长）').pack(side='left')
        self.board_square = tk.StringVar(value='请选择')
        self.board_combo = ttk.Combobox(board_row, textvariable=self.board_square, state='readonly', width=18,
                                        values=('1 cm（10 mm）', '6 cm（60 mm）'))
        self.board_combo.pack(side='left', padx=(8, 0))
        calibration_row = ttk.Frame(group)
        calibration_row.pack(fill='x', pady=(8, 0))
        ttk.Label(calibration_row, text='棋盘标定：使用上方所选设备').pack(side='left')
        self.calibration_buttons = []
        for i in range(2):
            button = ttk.Button(calibration_row, text=f'标定全局相机 {i+1}', command=lambda i=i: self.start_calibration(i))
            button.pack(side='left', padx=(8, 0))
            self.calibration_buttons.append(button)
        gx_button = ttk.Button(calibration_row, text='标定大恒相机（内参）', command=lambda: self.start_calibration(3))
        gx_button.pack(side='left', padx=(8,0))
        self.calibration_buttons.append(gx_button)
        self.calibration_stop_btn = ttk.Button(calibration_row, text='停止标定', command=self.stop_calibration, state='disabled')
        self.calibration_stop_btn.pack(side='left', padx=(8, 0))
        ttk.Button(calibration_row, text='标定结果', command=self.open_calibration).pack(side='left',padx=(8,0))
        preview_frame = ttk.LabelFrame(frame, text='相机画面预览 · 双击画面可放大', padding=8)
        preview_frame.pack(fill='x', pady=(5, 0))
        self.preview_labels = []
        self.preview_titles = ('全局相机 1', '全局相机 2', '高速 · Cube4 Live', '大恒相机 · Galaxy SDK')
        for i, title in enumerate(self.preview_titles):
            column = ttk.Frame(preview_frame)
            column.grid(row=0, column=i, sticky='nsew', padx=3)
            preview_frame.columnconfigure(i, weight=1, uniform='preview')
            header = ttk.Frame(column)
            header.pack(fill='x')
            button = ttk.Button(header, text='放大', width=6, command=lambda i=i:self.open_zoom(i))
            button.pack(side='right')
            self.zoom_buttons.append(button)
            ttk.Label(header, text=title).pack(side='left')
            # 固定像素容器，避免清空图像后 Label 把宽高解释成字符数和行数。
            viewport = tk.Frame(column, width=230, height=175, bg='#242a30')
            viewport.pack(fill='both', expand=True, pady=(4, 0))
            viewport.pack_propagate(False)
            view = tk.Label(viewport, text='未预览', bg='#242a30', fg='white',
                            wraplength=202, borderwidth=0, highlightthickness=0)
            view.pack(fill='both', expand=True)
            view.configure(cursor='hand2')
            view.bind('<Double-Button-1>', lambda event,i=i:self.open_zoom(i))
            self.preview_labels.append(view)
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=6)
        ttk.Label(row, text='录制时长（秒）').pack(side='left')
        self.duration = ttk.Entry(row, textvariable=self.seconds, width=8)
        self.duration.pack(side='left', padx=(8, 20))
        ttk.Label(row, text='全局和大恒按设定时长录制，可提前停止。Cube4 在 200 fps 下约 16.4 秒。').pack(side='left')
        name_row = ttk.Frame(frame)
        name_row.pack(fill='x', pady=(0, 6))
        ttk.Label(name_row, text='本组文件夹名称（可选）').pack(side='left')
        ttk.Entry(name_row, textvariable=self.group_label, width=30).pack(side='left', padx=8)
        ttk.Label(name_row, text='例如填写“实验A”，保存为 00_实验A').pack(side='left')
        output_row = ttk.Frame(frame)
        output_row.pack(fill='x', pady=(0, 6))
        ttk.Label(output_row, text='视频保存位置').pack(side='left')
        ttk.Entry(output_row, textvariable=self.output_directory, state='readonly').pack(side='left', fill='x', expand=True, padx=8)
        self.output_btn = ttk.Button(output_row, text='选择文件夹', command=self.choose_output_directory)
        self.output_btn.pack(side='left')
        controls = ttk.Frame(frame)
        controls.pack(fill='x', pady=(0, 8))
        self.refresh_btn = ttk.Button(controls, text='刷新相机', command=self.refresh)
        self.refresh_btn.pack(side='left')
        self.preview_btn = ttk.Button(controls, text='打开预览', command=self.start_preview)
        self.preview_btn.pack(side='left', padx=(8, 0))
        self.preview_stop_btn = ttk.Button(controls, text='关闭预览', command=self.stop_preview, state='disabled')
        self.preview_stop_btn.pack(side='left', padx=(8, 0))
        self.start_btn = ttk.Button(controls, text='开始采集', command=self.start)
        self.start_btn.pack(side='left', padx=8)
        self.stop_btn = ttk.Button(controls, text='提前停止', command=self.stop, state='disabled')
        self.stop_btn.pack(side='left')
        self.restart_btn = ttk.Button(controls, text='重新开始', command=self.start, state='disabled')
        self.restart_btn.pack(side='left', padx=(8, 0))
        self.reindex_btn = ttk.Button(controls, text='整理编号', command=self.reindex)
        ttk.Button(controls, text='打开视频文件夹', command=self.open_output_directory).pack(side='right')
        ttk.Label(frame, textvariable=self.status, foreground='#155c9a').pack(anchor='w', pady=(5, 5))
        self.log = scrolledtext.ScrolledText(frame, height=5, state='disabled', wrap='word', font=('Microsoft YaHei UI', 9))
        self.log.pack(fill='both', expand=True)
        ttk.Label(frame, text='软件联动开始；各相机曝光并非硬件同步。高速录像需下载，期间请勿操作原厂软件。',
                  wraplength=720, foreground='#555555').pack(anchor='w', pady=(8, 0))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(150, self.poll)
        if auto_refresh:
            root.after(100, self.refresh)

    def open_zoom(self, index):
        if index in self.zoom_views:
            self.zoom_views[index].show()
            return
        view = ZoomView(self.root,self.preview_titles[index],lambda:self.zoom_views.pop(index,None))
        self.zoom_views[index] = view
        image = self.preview_sources.get(index)
        text = self.preview_labels[index].cget('text')
        if image is None and text in ('','未预览'):
            text = '请在主窗口勾选这台相机并打开预览'
        view.update_image(image,text)

    def clear_source(self,index,message):
        self.preview_sources.pop(index,None)
        if index in self.zoom_views:
            self.zoom_views[index].update_image(None,message)

    def open_calibration(self):
        try:
            path = rec.PROJECT/'标定结果'
            path.mkdir(exist_ok=True)
            os.startfile(str(path))
        except OSError as exc:
            messagebox.showerror('无法打开标定结果', str(exc), parent=self.root)

    def choose_output_directory(self):
        if self.process:
            return
        selected = filedialog.askdirectory(parent=self.root, title='选择视频保存位置', initialdir=self.output_directory.get(), mustexist=True)
        if selected:
            try:
                config_path = rec.BASE/'camera_config.json'
                config = json.loads(config_path.read_text(encoding='utf-8'))
                config['output_directory'] = str(Path(selected).resolve())
                temporary = config_path.with_suffix('.json.tmp')
                temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
                os.replace(temporary, config_path)
                self.output_directory.set(config['output_directory'])
                self.log_line('视频保存位置：'+self.output_directory.get())
            except (OSError, ValueError) as exc:
                messagebox.showerror('无法设置保存位置', str(exc), parent=self.root)

    def open_output_directory(self):
        try:
            path = Path(self.output_directory.get())
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except OSError as exc:
            messagebox.showerror('无法打开保存位置', str(exc), parent=self.root)

    def log_line(self, line):
        self.log.configure(state='normal')
        self.log.insert('end', line.rstrip()+'\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def start_calibration(self, index):
        if self.process or self.calibration_process:
            return
        label = '大恒相机' if index == 3 else f'全局相机 {index+1}'
        device = self.gx_devices.get(self.gx_choice.get()) if index == 3 else self.devices.get(self.choices[index].get())
        if not device:
            messagebox.showerror('无法标定', f'请先刷新相机，并为{label}选择在线设备。', parent=self.root)
            return
        board_sizes = {'1 cm（10 mm）': 10.0, '6 cm（60 mm）': 60.0}
        square_mm = board_sizes.get(self.board_square.get())
        if square_mm is None:
            messagebox.showerror('请选择标定板', '请先选择本次使用的标定板格长。', parent=self.root)
            return
        python = rec.PROJECT/'运行环境'/'python.exe'
        if not python.is_file():
            messagebox.showerror('无法标定', '未找到软件自带运行环境，请复制完整软件文件夹。', parent=self.root)
            return
        if self.preview:
            self.stop_preview()
        try:
            request = {'slot': index+1, 'device': device, 'square_mm': square_mm}
            if index == 3:
                request['listen_stop'] = True
            self.calibration_process = subprocess.Popen(
                [str(python), '-B', '-u', str(rec.BASE/'calibration_worker.py'), json.dumps(request, ensure_ascii=False)],
                stdin=subprocess.PIPE if index == 3 else None,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                cwd=str(rec.BASE), creationflags=rec.CREATE_FLAGS, env={**os.environ, 'PYTHONIOENCODING':'utf-8'})
        except OSError as exc:
            messagebox.showerror('无法标定', str(exc), parent=self.root)
            return
        self.calibration_cancel_requested = False
        self.calibration_stop_btn.configure(state='normal')
        for button in self.calibration_buttons:
            button.configure(state='disabled')
        for button in (self.start_btn, self.refresh_btn, self.preview_btn, self.restart_btn):
            button.configure(state='disabled')
        self.log_line(f'标定板：8×11 内角点，每格 {square_mm:g} mm。')
        self.status.set(f'正在标定{label}，在弹窗按 S 拍照，Enter 结束，Q 取消。')
        self.log_line(self.status.get())
        proc = self.calibration_process
        def watch():
            try:
                for line in proc.stdout:
                    self.events.put(('calibration_line', line))
            finally:
                proc.stdout.close()
                code = proc.wait()
                if proc.stdin:
                    proc.stdin.close()
                self.events.put(('calibration_finished', code))
        threading.Thread(target=watch, daemon=True).start()

    def stop_calibration(self):
        proc = self.calibration_process
        if not proc or proc.poll() is not None or self.calibration_cancel_requested:
            return
        self.calibration_cancel_requested = True
        self.calibration_stop_btn.configure(state='disabled')
        self.status.set('正在停止标定并释放相机……')
        self.log_line(self.status.get())
        def stop_tree():
            try:
                if proc.stdin:
                    try:
                        proc.stdin.write('stop\n')
                        proc.stdin.flush()
                        proc.wait(timeout=10)
                        return
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        if proc.poll() is not None:
                            return
                result = subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=rec.CREATE_FLAGS, timeout=15)
                if result.returncode and proc.poll() is None:
                    raise RuntimeError(result.stdout.decode('utf-8', errors='replace'))
            except Exception as exc:
                self.events.put(('calibration_stop_error', str(exc)))
        threading.Thread(target=stop_tree, daemon=True).start()

    def refresh(self):
        if self.calibration_process or self.process:
            return
        if self.preview:
            self.stop_preview()
        self.refresh_btn.configure(state='disabled')
        self.status.set('正在检测相机……')
        def work():
            try:
                try:
                    devices, _ = rec.enumerate_devices(rec.ffmpeg_path())
                except Exception:
                    devices = []
                    self.events.put(('line','未找到全局相机，仍可使用大恒相机。'))
                try:
                    gx_devices = daheng_bridge.scan()
                except Exception as exc:
                    gx_devices = []
                    self.events.put(('line',f'大恒检测失败：{exc}'))
                found = [d for d in devices if d['name'] == 'LRCP 0G05B10' and d['id']]
                proc = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq MotionBLITZ_Cube.exe', '/NH'],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=rec.CREATE_FLAGS, timeout=10)
                high = b'MotionBLITZ_Cube.exe' in proc.stdout
                config = json.loads((rec.BASE/'camera_config.json').read_text(encoding='utf-8'))
                self.events.put(('devices', (found, high, config.get('global_devices', []), gx_devices)))
            except Exception as exc:
                self.events.put(('refresh_error', str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def apply_devices(self, payload):
        found, high, saved, gx_devices = payload
        self.gx_devices = {d['name']+'  ·  '+d['sn']:d for d in gx_devices}
        self.gx_combo['values'] = ['未选择', *self.gx_devices]
        if self.gx_choice.get() not in self.gx_devices:
            self.gx_choice.set(next(iter(self.gx_devices)) if len(gx_devices)==1 else '未选择')
        self.vars[3].set(self.gx_choice.get() in self.gx_devices)
        labels = {f"LRCP 0G05B10  ·  {d['id'].split('#')[-2] if '#' in d['id'] else d['id']}": d for d in found}
        # 发生标签碰撞时保留完整标识，保证同型号设备可区分。
        if len(labels) != len(found):
            labels = {d['id']: d for d in found}
        old = [self.devices.get(v.get(), {}).get('id') for v in self.choices]
        self.devices = labels
        used = set()
        assignments = [None, None]
        # 先保留已绑定设备；仅剩相机2在线时不能把它误认成相机1。
        for i in range(2):
            preferred = old[i] or (saved[i]['id'] if i < len(saved) else None)
            selected = next((k for k, d in labels.items() if d['id'] == preferred and k not in used), None)
            assignments[i] = selected
            if selected:
                used.add(selected)
        for i in range(2):
            selected = assignments[i]
            if selected is None:
                selected = next((k for k in labels if k not in used), None)
            self.combos[i]['values'] = ['未选择'] + list(labels)
            self.choices[i].set(selected or '未选择')
            self.vars[i].set(bool(selected))
            if selected:
                used.add(selected)
        self.vars[2].set(high)
        self.high_label.configure(text='原厂软件运行中；相机连接将在开始时检查' if high else '请启动 MotionBLITZ 并连接相机')
        self.status.set(f'检测到 {len(found)} 台全局相机、{len(gx_devices)} 台大恒相机；高速相机软件'+('已运行' if high else '未运行'))
        self.log_line(self.status.get())
        self.refresh_btn.configure(state='normal')
        if self.auto_preview_on_first_refresh:
            self.auto_preview_on_first_refresh = False
            if any(var.get() for var in self.vars):
                self.root.after(100, self.start_preview)

    def start(self):
        if self.process or self.calibration_process:
            return
        try:
            seconds = float(self.seconds.get())
            if not 0 < seconds < 86400:
                raise ValueError('录制时长必须大于 0 且小于 86400 秒。')
            selected = []
            for i in range(2):
                if self.vars[i].get():
                    device = self.devices.get(self.choices[i].get())
                    if not device:
                        raise ValueError(f'请选择全局相机 {i+1} 的在线设备。')
                    selected.append({'index': i, 'device': device})
            high = self.vars[2].get()
            gx = self.gx_devices.get(self.gx_choice.get()) if self.vars[3].get() else None
            if self.vars[3].get() and not gx:
                raise ValueError('请先选择在线的大恒相机。')
            if not selected and not high and not gx:
                raise ValueError('请至少勾选一台相机。')
            if len({d['device']['id'] for d in selected}) != len(selected):
                raise ValueError('两路全局相机不能选择同一设备。')
            output_path = Path(self.output_directory.get())
            if not output_path.is_dir():
                raise ValueError('视频保存位置不存在，请重新选择文件夹。')
            if self.preview:
                self.stop_preview(preserve_frame=True)
            def frame(index, image):
                with self.frames_lock:
                    self.latest_frames[index] = image
            self.record_preview = RecordingPreview([x['index'] for x in selected]+([3] if gx else []), frame, max_size=(1296, 972))
            self.record_preview.start()
            worker = rec.BASE/'_python32/python.exe'
            if not worker.exists():
                raise ValueError('缺少采集运行环境，请运行 install_dependencies.bat。')
            request = {'globals': selected, 'high': high, 'daheng':gx, 'seconds': seconds, 'group_label': self.group_label.get(),
                       'preview_ports': self.record_preview.ports, 'output_directory': str(output_path)}
            self.process = subprocess.Popen([str(worker), '-B', '-u', str(rec.BASE/'gui_worker.py'),
                                             json.dumps(request, ensure_ascii=False)],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                                            creationflags=rec.CREATE_FLAGS, cwd=str(rec.BASE),
                                            env={**os.environ, 'PYTHONIOENCODING':'utf-8'})
        except Exception as exc:
            if self.record_preview:
                self.record_preview.stop()
                self.record_preview = None
            for label in self.preview_labels:
                label.configure(text='采集未启动，请重新打开预览', compound='bottom')
            messagebox.showerror('无法开始采集', str(exc), parent=self.root)
            return
        self.start_btn.configure(state='disabled')
        for button in self.calibration_buttons:
            button.configure(state='disabled')
        self.output_btn.configure(state='disabled')
        self.result_info = None
        self.refresh_btn.configure(state='disabled')
        self.restart_btn.configure(state='disabled')
        self.reindex_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        self.preview_btn.configure(state='disabled')
        self.status.set('正在准备相机，等待首帧……')
        self.log_line('开始采集，请等待准备、录像和保存。')
        p = self.process
        def watch():
            try:
                for line in p.stdout:
                    self.events.put(('line', line))
            except Exception as exc:
                self.events.put(('line', f'读取采集状态失败：{exc}'))
            finally:
                self.events.put(('finished', p.wait()))
        threading.Thread(target=watch, daemon=True).start()

    def reindex(self):
        if self.process:
            return
        self.reindex_btn.configure(state='disabled')
        self.start_btn.configure(state='disabled')
        self.status.set('正在整理采集编号……')
        def work():
            try:
                from group_management import compact_groups
                self.events.put(('reindex_done', compact_groups(rec.PROJECT/'Videos')))
            except Exception as exc:
                self.events.put(('reindex_error', str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def start_preview(self):
        if self.preview or self.process or self.calibration_process:
            return
        selected = []
        for i in range(2):
            if self.vars[i].get():
                device = self.devices.get(self.choices[i].get())
                if not device:
                    messagebox.showerror('无法预览', f'请选择全局相机 {i+1}。', parent=self.root)
                    return
                selected.append((i, device))
        if len({d['id'] for _, d in selected}) != len(selected):
            messagebox.showerror('无法预览', '两路全局相机不能选择同一设备。', parent=self.root)
            return
        gx = self.gx_devices.get(self.gx_choice.get()) if self.vars[3].get() else None
        if self.vars[3].get() and not gx:
            messagebox.showerror('无法预览','请先选择在线的大恒相机。',parent=self.root)
            return
        if not selected and not self.vars[2].get() and not gx:
            messagebox.showerror('无法预览', '请先勾选需要预览的相机。', parent=self.root)
            return
        def frame(index, image):
            with self.frames_lock:
                self.latest_frames[index] = image
        def status(index, text):
            self.events.put(('preview_status', (index, text)))
        self.preview = Preview(selected, self.vars[2].get(), frame, status, large=True)
        try:
            self.preview.start()
            if gx:
                self.gx_preview = daheng_bridge.DahengPreview(gx,frame,status)
                self.gx_preview.start()
        except Exception as exc:
            self.stop_preview()
            messagebox.showerror('无法预览',str(exc),parent=self.root)
            return
        self.preview_btn.configure(state='disabled')
        self.preview_stop_btn.configure(state='normal')
        self.status.set('预览中。' + ('高速画面请在 MotionBLITZ 中切换到 Live。' if self.vars[2].get() else ''))

    def stop_preview(self, preserve_frame=False):
        if self.gx_preview:
            self.gx_preview.stop()
            self.gx_preview = None
        if self.preview:
            self.preview.stop()
            self.preview = None
        with self.frames_lock:
            self.latest_frames.clear()
        if preserve_frame:
            for i, label in enumerate(self.preview_labels):
                waiting = '高速画面暂停，请查看原厂软件' if i == 2 else '画面暂停，等待采集预览'
                self.clear_source(i, waiting)
                if i in self.preview_images:
                    label.configure(text=waiting, compound='bottom')
                else:
                    label.configure(text='正在准备采集预览', compound='bottom')
        else:
            self.preview_images.clear()
            for i,label in enumerate(self.preview_labels):
                self.clear_source(i,'预览已关闭')
                label.configure(image='', text='未预览')
        self.preview_btn.configure(state='normal' if not self.process else 'disabled')
        self.preview_stop_btn.configure(state='disabled')

    def stop(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.write('stop\n')
                self.process.stdin.flush()
                self.stop_btn.configure(state='disabled')
                self.status.set('正在停止，随后保存视频……')
            except OSError as exc:
                self.log_line('停止请求失败：'+str(exc))

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == 'devices':
                self.apply_devices(value)
            elif kind == 'refresh_error':
                self.refresh_btn.configure(state='normal')
                self.status.set('设备检测失败：'+value)
                self.log_line(self.status.get())
            elif kind == 'calibration_line':
                self.log_line(value)
                if value.startswith('正在识别') or value.startswith('['):
                    self.status.set(value.strip())
            elif kind == 'calibration_stop_error':
                self.calibration_cancel_requested = False
                self.calibration_stop_btn.configure(state='normal')
                self.status.set('停止标定失败：'+value)
                self.log_line(self.status.get())
            elif kind == 'calibration_finished':
                self.calibration_process = None
                self.calibration_stop_btn.configure(state='disabled')
                for button in self.calibration_buttons:
                    button.configure(state='normal')
                for button in (self.start_btn, self.refresh_btn, self.preview_btn):
                    button.configure(state='normal')
                if self.calibration_cancel_requested:
                    self.status.set('标定已停止，已保存的照片和参数保留。')
                elif value == 0:
                    self.status.set('标定完成，参数已保存，正在返回采集界面。')
                elif value == 2:
                    self.status.set('标定已取消；已保存的照片和参数保留。')
                else:
                    self.status.set('标定未完成，请查看日志。')
                self.log_line(self.status.get())
                self.root.deiconify()
                self.root.lift()
                if any(var.get() for var in self.vars):
                    self.root.after(300, self.start_preview)
            elif kind == 'line':
                if value.startswith('RESULT_JSON='):
                    try:
                        self.result_info = json.loads(value.split('=', 1)[1])
                    except (ValueError, TypeError):
                        pass
                self.log_line(value)
                if '录制中' in value:
                    self.status.set('正在录制……')
                elif '录制结束' in value or '停止相机' in value or '下载' in value or '转换' in value or '图片' in value:
                    self.status.set('正在保存采集数据，请等待……')
                    self.stop_btn.configure(state='disabled')
            elif kind == 'preview_status':
                index, text = value
                self.clear_source(index,text)
                self.preview_images.pop(index,None)
                self.preview_labels[index].configure(image='', text=text, wraplength=202)
                self.log_line(text)
                if index==3:
                    self.status.set('大恒预览未启动，请检查连接或关闭 Galaxy Viewer，然后刷新相机。')
            elif kind in ('reindex_done', 'reindex_error'):
                self.reindex_btn.configure(state='normal')
                self.start_btn.configure(state='normal')
                self.output_btn.configure(state='normal')
                if kind == 'reindex_error':
                    self.status.set('编号整理失败：'+value)
                else:
                    moved = [f'{old}→{new}' for old, new in value.items() if old != new]
                    self.status.set('编号整理完成'+('：'+', '.join(moved) if moved else '，当前已连续'))
                self.log_line(self.status.get())
            elif kind == 'finished':
                if value != 0:
                    message = '采集未完全成功，请查看下方信息。'
                elif self.result_info and self.result_info.get('status') == 'cancelled':
                    message = '已取消采集，尚未录到视频。'
                elif self.result_info and self.result_info.get('status') == 'completed_with_warnings':
                    message = '视频已保存，检测到采集警告，请查看日志和报告。'
                elif self.result_info and self.result_info.get('stopped_early'):
                    message = '已提前停止，已采集的视频已保存。'
                else:
                    message = '采集完成，视频已保存。'
                self.status.set(message)
                self.log_line(self.status.get())
                if self.process:
                    for stream in (self.process.stdin, self.process.stdout):
                        try:
                            stream.close()
                        except (OSError, ValueError):
                            pass
                if self.record_preview:
                    self.record_preview.stop()
                    self.record_preview = None
                self.process = None
                for i in list(self.zoom_views):
                    self.clear_source(i, '录制已结束，等待预览')
                for button in self.calibration_buttons:
                    button.configure(state='normal')
                self.start_btn.configure(state='normal')
                self.output_btn.configure(state='normal')
                self.refresh_btn.configure(state='normal')
                self.preview_btn.configure(state='normal')
                self.stop_btn.configure(state='disabled')
                self.restart_btn.configure(state='normal')
                self.reindex_btn.configure(state='normal')
                if any(var.get() for var in self.vars):
                    self.root.after(100, self.start_preview)
        with self.frames_lock:
            frames = self.latest_frames
            self.latest_frames = {}
        if self.preview or self.process:
            for i, frame in frames.items():
                self.preview_sources[i] = frame
                if i in self.zoom_views:
                    self.zoom_views[i].update_image(frame)
                viewport = self.preview_labels[i].master
                size = (max(210,viewport.winfo_width()),max(155,viewport.winfo_height()))
                scale = min(size[0]/frame.width,size[1]/frame.height,1.)
                small = frame.resize((max(1,round(frame.width*scale)),max(1,round(frame.height*scale))),
                                     resample=Image.Resampling.BILINEAR, reducing_gap=2.0)
                self.preview_images[i] = ImageTk.PhotoImage(small)
                self.preview_labels[i].configure(image=self.preview_images[i], text='', compound='none')
        self.root.after(150, self.poll)

    def close(self):
        if self.calibration_process:
            messagebox.showinfo('标定进行中', '请先在标定画面完成或按 Q 取消。', parent=self.root)
            return
        if self.process:
            messagebox.showinfo('采集进行中', '请先停止并等待视频保存完成。', parent=self.root)
            return
        for view in list(self.zoom_views.values()):
            view.close()
        self.stop_preview()
        self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    if '--self-test' in sys.argv:
        root.withdraw()
        app = CameraApp(root, auto_refresh=False)
        root.update()
        root.destroy()
        print('界面初始化成功')
    else:
        CameraApp(root)
        root.mainloop()
