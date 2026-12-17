"""区分本机程序重开和机器鱼远程重启，两者独立确认。"""
from ipaddress import IPv4Address
from pathlib import Path
import re
import time

from PyQt5.QtCore import QObject, QProcess, QTimer, Qt
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QMenu, QMessageBox, QPushButton, QVBoxLayout


HELPER = Path(__file__).resolve().parents[1] / 'board_support' / 'restart_fish.py'
TITLES = {'service': '重启服务', 'board': '重启控制板'}
IDENTITY = re.compile(r'[a-f0-9-]{36}:\d+:\d+')


def ssh_args(host, variant, action, peers=(), identity=''):
    """SSH 只接收固定动作和经过类型校验的地址；无密码、无交互、严格主机密钥。"""
    user = {'dual': 'root', 'single': 'orangepi'}[variant]
    address = IPv4Address(host)
    if address.is_loopback or address.is_multicast or address.is_unspecified:
        raise ValueError('目标不是机器鱼地址')
    if action not in ('check', 'probe', 'service', 'board'):
        raise ValueError('未知操作')
    args = ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=4', '-o', 'ClearAllForwardings=yes',
            f'{user}@{address}', '/usr/bin/python3', '-', variant, action]
    if action in TITLES:
        if not IDENTITY.fullmatch(identity):
            raise ValueError('未核实原服务')
        args.append(identity)
    for ip, port in peers:
        args.append(f'{IPv4Address(ip)}:{int(port)}')
    return args


class RestartMenu(QObject):
    """确认、检查、单次提交、只读等待、新实例重连；不复用旧控制状态。"""

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.button = QPushButton('重启')
        menu = QMenu(self.button)
        self.relaunch = None
        self.local_action = menu.addAction('重启地面站程序', self.request_local)
        menu.addSeparator()
        self.remote_actions = []
        for mode, title in TITLES.items():
            action = menu.addAction(title, lambda checked=False, key=mode: self.request(key))
            self.remote_actions.append(action)
        menu.aboutToShow.connect(self.refresh)
        self.button.setMenu(menu)
        self.button.setEnabled(False)
        self.phase = ''
        self.source = self.process = None
        self.last_state = None
        self.poll = QTimer(self, singleShot=True)
        self.poll.timeout.connect(self.probe)
        self.update = QTimer(self, interval=300)
        self.update.timeout.connect(self.refresh)
        self.update.start()
        self.dialog = QDialog(window, Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
        self.dialog.setWindowModality(Qt.WindowModal)
        layout = QVBoxLayout(self.dialog)
        self.message = QLabel()
        self.cancel = QPushButton('取消等待（不会撤回重启）')
        self.cancel.clicked.connect(self.dialog.reject)
        self.dialog.rejected.connect(self.cancel_wait)
        layout.addWidget(self.message)
        layout.addWidget(self.cancel)

    @property
    def busy(self):
        return bool(self.phase)

    def blocked(self, local=False):
        """动作提交前必须重新检查，不能仅凭按钮上次的颜色放行。"""
        w = self.w
        offline = local and w._fish_connection_state == 'disconnected' and w.communication is None
        if not offline and (w._fish_connection_state != 'connected' or not w.communication or not w.communication.connected):
            return '请先连接机器鱼'
        hub = w.axis_coordinator
        if w._control_armed or (hub and (hub.heading_enabled or hub.depth_enabled)):
            return '请先停止航向和深度控制'
        if w.variant == 'dual':
            if not local and not w._profile_verified:
                return '请先核对鱼号及板端驱动'
            if w.tail_trim.pending:
                return '请等待尾关节偏置写入完成'
            if (w.video_widget.recording or w.video_widget.board_rec_on or w.video_widget._record_finalizing or
                    w.top_camera_widget.recording or w.top_camera_widget.record_worker is not None or
                    w.depth_panel.recording):
                return '请先结束录像和数据记录，并等待保存完成'
        else:
            fish = w.video_widget.fish_camera_widget
            if (fish.recording or '正在机器鱼上保存' in fish.recording_label.text() or
                    w.video_widget.external_camera_widget.camera_thread.is_recording()):
                return '请先结束录像并等待保存完成'
        if offline:
            return ''
        if not self.last_state or self.last_state[0] is not w.communication or time.monotonic()-self.last_state[2] > 3:
            return '等待最新的板端状态'
        state = self.last_state[1]
        if w.variant == 'single':
            if state.get('control_armed') is not False:
                return '板端未确认停控'
        else:
            depth = state.get('depth_control')
            command = state.get('last_command')
            if not isinstance(depth, dict) or depth.get('enabled') is not False or 'last_command' not in state:
                return '请先确认板端定深已停止'
            if command is not None and (not isinstance(command, dict) or
                    (command.get('enabled') is not False and command.get('tail_amplitude') != 0)):
                return '请先确认板端摆尾已停止'
        return ''

    def refresh(self):
        busy = self.busy or self.relaunch is not None
        reason = '正在处理重启' if busy else self.blocked(local=True)
        remote = not busy and not self.blocked()
        self.local_action.setEnabled(not reason)
        for action in self.remote_actions:
            action.setEnabled(remote)
        self.button.setEnabled(not reason or remote)
        self.button.setToolTip(reason or ('重启地面站程序、服务或控制板' if remote else '仅重启本机地面站程序'))

    def request_local(self):
        """正常关闭成功后，由主入口在事件循环退出时启动一次新进程。"""
        if self.busy or self.relaunch is not None or self.blocked(local=True):
            return
        w = self.w
        source = w.communication
        state = w._fish_connection_state
        answer = QMessageBox.question(w, '重启地面站程序',
            '只重启电脑上的地面站，不重启机器鱼或板端服务。\n'
            '当前连接会断开，未保存的曲线和参数修改将丢失。\n'
            '重开后返回鱼型选择页，不自动连接或启动控制。确定重启？',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        if (self.busy or self.relaunch is not None or source is not w.communication
                or state != w._fish_connection_state or self.blocked(local=True)):
            w._log_message('地面站重启已取消：连接或运行状态发生变化')
            return
        self.relaunch = w.isMaximized()
        self.refresh()
        w._log_message('重启地面站程序：正在关闭本机窗口，返回鱼型选择页')
        if not w.close():
            self.relaunch = None
            self.refresh()
            return
        QApplication.quit()

    def endpoints(self):
        """从真实主连接取地址，只允许本窗口的主连接和可选深度连接。"""
        sock = self.w.communication.socket
        host, port = sock.getpeername()
        if port != 9999:
            raise ValueError('仅支持正式 9999 控制服务')
        peers = [sock.getsockname()]
        if self.w.variant == 'dual':
            depth = self.w.depth_panel.client.socket
            if depth is not None and depth.getpeername() == (host, port):
                peers.append(depth.getsockname())
        return host, peers

    def request(self, mode):
        if self.busy or self.relaunch is not None or self.blocked():
            return
        w = self.w
        source = w.communication
        try:
            host, peers = self.endpoints()
            title = TITLES[mode]
            detail = '整板将重启，其他板上程序也会中断。' if mode == 'board' else '将重新启动鱼端 ROS 服务组。'
            answer = QMessageBox.question(w, title,
                f'确认对 {host} 执行「{title}」？\n{detail}\n视频会断开，重连后控制保持关闭。',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            if (self.busy or source is not w.communication or self.blocked() or
                    (host, peers) != self.endpoints()):
                w._log_message('重启已取消：连接或运行状态发生变化')
                return
        except (AttributeError, OSError, ValueError) as exc:
            w._log_message(f'无法核验重启目标：{exc}')
            return
        self.mode, self.host, self.peers, self.source = mode, host, peers, source
        self.phase = 'check'
        self.identity = ''
        self.refresh()
        self.dialog.setWindowTitle(title)
        self.cancel.setEnabled(False)
        self.message.setText(f'正在核验 {host} 的服务与连接…')
        self.dialog.show()
        w._log_message(f'{title}：正在核验 {host}')
        self.run('check')

    def run(self, action):
        """异步调用系统 OpenSSH。每次进程有独立超时，不重发操作。"""
        try:
            args = ssh_args(self.host, self.w.variant, action,
                            () if action == 'probe' else self.peers, self.identity)
            payload = HELPER.read_bytes()
        except (OSError, ValueError) as exc:
            self.result('', str(exc))
            return
        process = self.process = QProcess(self)
        timer = QTimer(process, singleShot=True)
        timer.timeout.connect(process.kill)

        def completed(*_):
            if process is not self.process:
                return
            timer.stop()
            self.process = None
            response = bytes(process.readAllStandardOutput()).decode('utf8', 'replace').strip()
            error = bytes(process.readAllStandardError()).decode('utf8', 'replace').strip()
            process.deleteLater()
            if process.exitCode() == 0 and IDENTITY.fullmatch(response):
                self.result(response, '')
            else:
                reason = error.splitlines()[-1][:180] if error else 'SSH 无有效回执，请检查密钥和服务'
                self.result('', reason)

        process.finished.connect(completed)
        process.errorOccurred.connect(lambda code: completed() if code == QProcess.FailedToStart else None)
        process.start('ssh', args)
        process.write(payload)
        process.closeWriteChannel()
        timer.start(32000 if action == 'service' else 9000)

    def result(self, identity, error):
        """核验后再提交，随后只轮询。重启过程中 SSH 可能先于回执断开。"""
        w = self.w
        if self.phase == 'check':
            if error:
                self.finish('核验失败：' + error)
                return
            if self.source is not w.communication or self.blocked():
                self.finish('已取消：连接或控制状态已改变')
                return
            self.phase = 'submit'
            self.identity = identity
            self.message.setText('已核验，正在提交重启请求…')
            w._log_message(f'{TITLES[self.mode]}：向 {self.host} 提交一次请求')
            self.run(self.mode)
            return
        if self.phase == 'submit':
            if error and ('拒绝或未完成' in error or self.mode == 'service'):
                self.finish('未确认重启，请检查设备：' + error)
                return
            if error:
                w._log_message('整板重启未收到回执，将只读核验，不重复提交：' + error)
            self.phase = 'waiting'
            self.deadline = time.monotonic() + (180 if self.mode == 'board' else 60)
            if self.source is w.communication:
                w._handle_connection_changed(self.source, False)
                self.source.disconnect()
            self.cancel.setEnabled(True)
            self.message.setText(f'等待 {self.host} 的新服务，随后自动重连…')
            self.poll.start(3000)
            return
        if self.phase != 'waiting':
            return
        changed = identity and identity != self.identity
        if self.mode == 'board':
            changed = changed and identity.split(':')[0] != self.identity.split(':')[0]
        if changed:
            if w._fish_connection_state != 'disconnected' or w.communication is not None:
                self.finish('连接已变化，不替换现有连接')
                return
            self.phase = 'reconnect'
            self.cancel.setEnabled(False)
            self.message.setText('已确认新服务，正在重新连接…')
            w.ip_input.setText(self.host)
            w.port_input.setText('9999')
            w._connect_to_fish()
            self.finish('已重新连接，控制保持关闭' if w._fish_connection_state == 'connected'
                        else '检测到新服务，自动连接失败，请手动连接')
        elif time.monotonic() >= self.deadline:
            self.finish('等待超时，请检查设备、电源和 IP，手动重新连接')
        else:
            self.poll.start(3000)

    def probe(self):
        if self.phase == 'waiting':
            self.run('probe')

    def cancel_wait(self):
        if self.phase == 'waiting':
            self.finish('已取消自动重连，已提交的重启不会撤回')
        elif self.busy:
            self.dialog.show()

    def finish(self, text):
        self.poll.stop()
        if self.process is not None:
            process, self.process = self.process, None
            process.kill()
            process.finished.connect(process.deleteLater)
        self.phase = ''
        self.source = None
        self.dialog.hide()
        message = f'{TITLES[self.mode]} {self.host}：{text}'
        self.w._log_message(message)
        self.w.status_bar.showMessage(message, 8000)
        self.w._apply_main_ui_state()
