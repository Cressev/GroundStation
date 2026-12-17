#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
主窗口界面
Main Window Interface
"""

import sys
import os
import time
import math
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QMenuBar, QStatusBar, QAction, QTabWidget,
                             QGroupBox, QGridLayout, QLabel, QPushButton,
                             QComboBox, QMessageBox, QSplitter, QTextEdit,
                             QLineEdit, QScrollArea, QApplication, QCheckBox,
                             QSizePolicy, QActionGroup, QFormLayout, QAbstractSpinBox,
                             QToolButton)
from PyQt5.QtCore import Qt, QEvent, QSettings, QTimer, QPoint, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QFont, QKeySequence, QIcon
from controllers.remote_depth import RemoteParallelDepthController as ParallelDepthController

from ui.visualization import DataVisualizationWidget
from ui.sensor_samples import SensorSamples
from ui.keyboard_status import KeyboardStatusWidget
from ui.video_display import VideoMonitorWidget
from ui.stereo_camera_widget import StereoFishCameraWidget
from ui.image_enhancement_widget import ImageEnhancementWidget
from ui.top_camera_tracking import TopCameraTrackingWidget
from ui.depth_panel import DepthPanel
from ui.connection_store import ConnectionStore
from ui.heartbeat_light import HeartbeatLight
from ui.numeric_inputs import NoWheelComboBox
from ui.tail_trim import TailTrim
from ui.restart import RestartMenu
from controllers.base import KeyboardController, profile_path
from controllers.autonomous import AutonomousController
from controllers.depth import DepthController
from controllers.remote_depth import RemoteDepthController as DepthAxisController
from controllers.coordinator import ControlCoordinator
from controllers.xbox import XboxController
from communication.socket_client import SocketCommunication
from communication.direct_link import DirectLink
from communication.base import FishState, ControlCommand
from config import (UI_CONFIG, KEYBOARD_MAPPING, FISH_IP, SOCKET_PORT,
                    DUAL_FISH_CONFIG)

LOG_DIR = Path(__file__).resolve().parents[1] / 'saved_data' / 'logs'


class _SystemLog(RotatingFileHandler):
    """让窗口可以提示磁盘错误，而不是只往控制台输出 traceback。"""

    def handleError(self, record):
        raise


class MainWindow(QMainWindow):
    """主窗口类"""
    
    # 定义信号用于线程安全的UI更新
    connection_changed_signal = pyqtSignal(object, bool)  # 携带连接实例，可忽略旧线程的迟到信号
    board_state_signal = pyqtSignal(object, object, float)
    heartbeat_pulse_signal = pyqtSignal(int)      # 心跳拍信号（心跳线程→UI呼吸灯）
    
    def __init__(self, variant="single"):
        """按鱼体变体（dual/single）初始化主窗口与各面板。"""
        super().__init__()

        # 机器鱼变体: "dual"=双尾双目鱼(pico) / "single"=单尾单目鱼(orangepi)
        self.profile = variant
        self.variant = 'dual' if variant in ('dual1', 'dual2') else variant
        self._profile_verified = variant not in ('dual1', 'dual2')
        self._profile_warning = False
        self._pending_endpoint = None
        self._system_log = None
        self._log_failed = False
        # 两种鱼共用档案界面，持久化文件分开，保留原双目档案。
        self.connection_store = ConnectionStore(variant=self.profile)

        # 初始化组件
        self.communication = None
        self.sensor_samples = SensorSamples()
        self._fish_connection_state = "disconnected"
        self._control_armed = False
        self._direct = DirectLink() if self.profile == 'dual2' else None
        self._starting_heading = False
        self._single_remote_armed_seen = False
        self.axis_coordinator = None
        self._last_board_depth_state = None
        self._depth_handover_session = None
        self._force_safe_neutral = False
        self.current_controller = None
        self._current_controller_name = None
        self.controllers = {}
        self.connection_start_time = None  # 连接开始时间
        self._settings = QSettings("FishRobot", "GroundStation")
        
        # 初始化界面
        self._init_ui()
        self._init_controllers()
        self._init_connections()
        self._apply_main_ui_state()
        
        # 设置焦点策略以接收键盘事件
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()
        
        self._log_message("系统初始化完成")
        
        # 数据更新定时器
        self.data_timer = QTimer()
        self.data_timer.timeout.connect(self._update_data)
        if self._direct:
            self.data_timer.timeout.connect(self._check_direct_link)
        
        # 连接时间更新定时器
        self.connection_timer = QTimer()
        self.connection_timer.timeout.connect(self._update_connection_time)
        self.connection_timer.start(1000)  # 每秒更新一次
        
    def _init_ui(self):
        """初始化用户界面"""
        variant_title = ("双尾双目鱼" if self.variant == "dual" else "单尾单目鱼")
        variant_title = {'dual1': '双目鱼 1 · STM32', 'dual2': '双目鱼 2 · Pico 直驱'}.get(
            self.profile, variant_title)
        self.setWindowTitle(f'{UI_CONFIG["window_title"]} — {variant_title}')
        # 初始尺寸自适应屏幕(取配置值与屏幕可用区域80%的较小者)，窗口可自由拖拽缩放
        screen = QApplication.primaryScreen().availableGeometry()
        w = min(UI_CONFIG["window_size"][0], int(screen.width() * 0.8))
        h = min(UI_CONFIG["window_size"][1], int(screen.height() * 0.8))
        self.resize(w, h)
        
        # 创建菜单栏
        self._create_menu_bar()
        
        # 创建状态栏
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # 心跳呼吸灯（左下角）：脉冲只由真实心跳发送事件驱动，不做装饰性空闪
        self.heartbeat_light = HeartbeatLight()
        self.heartbeat_light.set_connected(False)
        self.heartbeat_pulse_signal.connect(self.heartbeat_light.trigger_pulse)
        self.status_bar.insertPermanentWidget(0, self.heartbeat_light)
        
        # 添加连接时间标签到状态栏右侧
        self.connection_time_label = QLabel("未连接")
        self.connection_time_label.setStyleSheet("color: gray; font-weight: bold;")
        self.status_bar.addPermanentWidget(self.connection_time_label)
        self.sensor_rate_label = QLabel()
        self.sensor_rate_label.setToolTip('近2秒接收的不同姿态/深度样本，不是传感器内部采样率')
        self.status_bar.addPermanentWidget(self.sensor_rate_label)

        # 控制板遥测标签（CPU/温度/内存，2Hz state 回推 + 1Hz 刷新显示）
        self.telemetry_label = QLabel("控制板: --")
        self.telemetry_label.setStyleSheet("color: #2a6496; font-weight: bold;")
        self.status_bar.addPermanentWidget(self.telemetry_label)
        self.network_label = QLabel("网络：未连接")
        self.status_bar.addPermanentWidget(self.network_label)
        self._last_network = None
        self._last_network_received_at = None
        self._refresh_network_label()
        self._last_telemetry = None
        self.telemetry_timer = QTimer(self)
        self.telemetry_timer.setInterval(1000)
        self.telemetry_timer.timeout.connect(self._refresh_telemetry_label)

        self.status_bar.showMessage("系统启动完成")
        
        # 创建中央组件
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        # 主布局
        main_layout = QHBoxLayout(central_widget)
        
        # 创建分割器
        self.main_splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(self.main_splitter)
        
        # 左侧控制面板
        control_panel = self._create_control_panel()
        self.left_panel = control_panel
        self.main_splitter.addWidget(control_panel)
        
        # 中央区域 - 包含数据可视化和视频显示
        center_widget = QWidget()
        center_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        center_layout = QVBoxLayout(center_widget)
        center_layout.setContentsMargins(0, 0, 0, 0)
        
        # 创建中央标签页
        center_tabs = QTabWidget()
        self.center_tabs = center_tabs
        
        # 数据可视化标签页
        self.visualization_widget = DataVisualizationWidget()
        center_tabs.addTab(self.visualization_widget, "数据可视化")
        self.system_status_widget = self.visualization_widget.system_status_widget
        
        # 视频页按变体: dual=机载单目流, single=原视频监控（外部+机载相机）
        if self.variant == "dual":
            self.video_widget = StereoFishCameraWidget()
            center_tabs.addTab(self.video_widget, "双目测距（本地）")
            self.top_camera_widget = TopCameraTrackingWidget()
            center_tabs.addTab(self.top_camera_widget, "顶部相机跟踪")
            mock_video_path = os.environ.get("GROUNDSTATION_MOCK_VIDEO", "")
            self.enhancement_widget = ImageEnhancementWidget(
                mock_video_path=mock_video_path or None)
            # Hidden QTabWidget pages also contribute minimum sizes. Keep the
            # comparison controls reachable without enlarging unrelated tabs.
            self.enhancement_scroll = QScrollArea()
            self.enhancement_scroll.setObjectName('enhancementPageScroll')
            self.enhancement_scroll.setFrameShape(QScrollArea.NoFrame)
            self.enhancement_scroll.setWidgetResizable(True)
            self.enhancement_scroll.setWidget(self.enhancement_widget)
            center_tabs.addTab(self.enhancement_scroll, "图像增强对比")
            # 复用现有 9998 视频连接，禁止为了增强页面再建立第二条视频流。
            self.video_widget.single_frame_ready.connect(
                self.enhancement_widget.push_live_frame, Qt.QueuedConnection)
            self.video_widget.stream_client.connection_status.connect(
                self.enhancement_widget.set_live_connection_status,
                Qt.QueuedConnection)
            if mock_video_path:
                center_tabs.setCurrentWidget(self.enhancement_scroll)
        else:
            self.video_widget = VideoMonitorWidget()
            center_tabs.addTab(self.video_widget, "视频监控")
        
        center_layout.addWidget(center_tabs)
        self.main_splitter.addWidget(center_widget)
        
        # 右侧面板 - 仅保留运行时状态；数据保存已移入时间序列页
        right_panel = QWidget()
        self.right_panel = right_panel
        self._right_sidebar_collapsed = False
        self._sidebar_widths = None
        self._right_sidebar_rail_width = 28
        sidebar_layout = QHBoxLayout(right_panel)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        rail = QWidget()
        rail.setFixedWidth(self._right_sidebar_rail_width)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(2, 2, 2, 2)
        self.right_sidebar_toggle = QToolButton()
        self.right_sidebar_toggle.setFixedSize(24, 28)
        self.right_sidebar_toggle.setArrowType(Qt.RightArrow)
        self.right_sidebar_toggle.setToolTip('向右收起侧栏')
        self.right_sidebar_toggle.setAccessibleName('向右收起侧栏')
        self.right_sidebar_toggle.setFocusPolicy(Qt.StrongFocus)
        self.right_sidebar_toggle.clicked.connect(self._toggle_right_sidebar)
        rail_layout.addWidget(self.right_sidebar_toggle)
        rail_layout.addStretch()
        sidebar_layout.addWidget(rail)
        # A sidebar must scroll, not impose every tab's minimum height on the
        # entire window (including currently hidden pages and wrapped labels).
        self.right_sidebar_scroll = QScrollArea()
        self.right_sidebar_scroll.setObjectName('rightSidebarScroll')
        self.right_sidebar_scroll.setWidgetResizable(True)
        self.right_sidebar_scroll.setFrameShape(QScrollArea.NoFrame)
        self.right_sidebar_scroll.setMinimumSize(0, 0)
        self.right_sidebar_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        sidebar_layout.addWidget(self.right_sidebar_scroll, 1)
        self.right_sidebar_content = QWidget()
        self.right_sidebar_content.setMinimumWidth(250)
        self.right_sidebar_content.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.right_sidebar_scroll.setWidget(self.right_sidebar_content)
        right_layout = QVBoxLayout(self.right_sidebar_content)
        right_layout.setContentsMargins(2, 2, 2, 2)
        right_panel.setMinimumWidth(170)   # 可拖窄到此为止，内容自适应
        control_panel.setMinimumWidth(170)
        
        # 创建右侧标签页
        self.right_tabs = QTabWidget()

        # 深度标签页（双尾鱼变体专属）
        if self.variant == "dual":
            from ui.depth_panel import ZERO_PATH
            self.depth_panel = DepthPanel(DUAL_FISH_CONFIG["fish_ip"],
                zero_path=profile_path(ZERO_PATH, self.profile, inherit=False))
            self.right_tabs.addTab(self.depth_panel, "深度")

        # 保留快捷键处理和清除曲线信号，不再占用一个标签页。
        self.keyboard_status_widget = KeyboardStatusWidget()
        self.keyboard_status_widget.update_timer.stop()
        self.keyboard_status_widget.hide()
        
        right_layout.addWidget(self.right_tabs)
        if not self.right_tabs.count():
            self.right_tabs.hide()
        self.system_info_group = QGroupBox('系统信息')
        info_layout = QVBoxLayout(self.system_info_group)
        self._pressed_keys = set()
        self.key_status_label = QLabel('当前按键：无')
        self.key_status_label.setWordWrap(True)
        info_layout.addWidget(self.key_status_label)
        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setMinimumHeight(100)
        self.info_text.setMaximumHeight(260)
        info_layout.addWidget(self.info_text)
        right_layout.addWidget(self.system_info_group, 1)
        # 拖窄时内容自适应面板宽度，而不是被 sizeHint 顶住
        self.right_tabs.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.main_splitter.addWidget(right_panel)
        self.main_splitter.setCollapsible(2, False)

        # 右栏含28px收放轨道；双关节预留适中的完整内容宽度。
        self.main_splitter.setSizes([360, 760, 360 if self.variant == 'dual' else 280])
        self.main_splitter.setCollapsible(0, False)
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        self._sidebar_sync = QTimer(self, singleShot=True, interval=200)
        self._sidebar_sync.timeout.connect(lambda: self._settings.sync())
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)
        QTimer.singleShot(0, self._restore_splitter_sizes)
        
    def _create_menu_bar(self):
        """创建菜单栏"""
        menubar = self.menuBar()
        
        # 文件菜单
        file_menu = menubar.addMenu('文件(&F)')
        self.save_parameters_action = QAction('应用并保存当前控制参数', self)
        self.save_parameters_action.setShortcut(QKeySequence.Save)
        self.save_parameters_action.setAutoRepeat(False)
        self.save_parameters_action.triggered.connect(self._save_current_parameters)
        file_menu.addAction(self.save_parameters_action)
        
        exit_action = QAction('退出(&X)', self)
        exit_action.setShortcut(QKeySequence.Quit)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        
        # 连接菜单
        connection_menu = menubar.addMenu('连接(&C)')
        
        self.connect_action = QAction('连接机器鱼(&C)', self)
        self.connect_action.triggered.connect(self._toggle_connection)
        connection_menu.addAction(self.connect_action)
        
        self.video_actions = {}
        # 视频菜单
        video_menu = menubar.addMenu('视频(&V)')

        if self.variant == "dual":
            start_video_action = QAction('连接视频流(&S)', self)
            start_video_action.triggered.connect(
                lambda: self.video_widget.connect_stream())
            video_menu.addAction(start_video_action)
            self.video_actions["connect"] = start_video_action

            stop_video_action = QAction('断开视频流(&T)', self)
            stop_video_action.triggered.connect(
                lambda: self.video_widget._disconnect())
            video_menu.addAction(stop_video_action)
            self.video_actions["disconnect"] = stop_video_action

            camera_action = QAction('开启摄像头', self)
            camera_action.triggered.connect(
                lambda: self.video_widget._toggle_camera())
            video_menu.addAction(camera_action)
            self.video_actions["camera_toggle"] = camera_action
        else:
            start_video_action = QAction('启动摄像头(&S)', self)
            start_video_action.triggered.connect(self._start_legacy_camera)
            video_menu.addAction(start_video_action)

            stop_video_action = QAction('停止摄像头(&T)', self)
            stop_video_action.triggered.connect(self._stop_legacy_camera)
            video_menu.addAction(stop_video_action)
        
        video_menu.addSeparator()
        
        # 视频记录
        start_video_record_action = QAction('开始录制(&R)', self)
        start_video_record_action.triggered.connect(self._start_video_recording)
        video_menu.addAction(start_video_record_action)
        self.video_actions["record_start"] = start_video_record_action
        
        stop_video_record_action = QAction('停止录制(&E)', self)
        stop_video_record_action.triggered.connect(self._stop_video_recording)
        video_menu.addAction(stop_video_record_action)
        self.video_actions["record_stop"] = stop_video_record_action
        
        video_menu.addSeparator()
        
        snapshot_action = QAction('保存快照(&P)', self)
        snapshot_action.triggered.connect(self._save_video_snapshot)
        video_menu.addAction(snapshot_action)
        self.video_actions["snapshot"] = snapshot_action
        
        # 控制菜单
        control_menu = menubar.addMenu('控制(&O)')
        
        self.controller_action_group = QActionGroup(self)
        self.controller_action_group.setExclusive(True)
        self.controller_actions = {}
        keyboard_action = QAction('键盘控制(&K)', self, checkable=True)
        keyboard_action.triggered.connect(
            lambda checked: checked and self._request_controller("keyboard"))
        self.controller_action_group.addAction(keyboard_action)
        self.controller_actions["keyboard"] = keyboard_action
        control_menu.addAction(keyboard_action)
        if self.variant == "dual":
            xbox_action = QAction('Xbox 控制', self, checkable=True)
            xbox_action.triggered.connect(
                lambda checked: checked and self._request_controller("xbox"))
            self.controller_action_group.addAction(xbox_action)
            self.controller_actions["xbox"] = xbox_action
            control_menu.addAction(xbox_action)
            autonomous_action = QAction('自主控制', self, checkable=True)
            autonomous_action.triggered.connect(
                lambda checked: checked and self._request_controller('autonomous'))
            self.controller_action_group.addAction(autonomous_action)
            self.controller_actions['autonomous'] = autonomous_action
            control_menu.addAction(autonomous_action)
            control_menu.addSeparator()
            self.depth_control_action = QAction('启动深度控制（单闭环PID）', self, checkable=True)
            self.depth_control_action.toggled.connect(self._set_depth_control_armed)
            control_menu.addAction(self.depth_control_action)
            stop_all_action = QAction('全部停止', self)
            stop_all_action.triggered.connect(lambda: self._stop_all_controls())
            control_menu.addAction(stop_all_action)
        
        # 帮助菜单
        help_menu = menubar.addMenu('帮助(&H)')
        
        about_action = QAction('关于(&A)', self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)
        
    def _create_control_panel(self):
        """创建控制面板"""
        panel = QWidget()
        panel.setMinimumWidth(320)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)
        
        # 连接状态组
        connection_group = QGroupBox("连接状态")
        connection_layout = QGridLayout(connection_group)
        
        # IP地址输入
        self.ip_input = QLineEdit()
        # 双尾鱼默认填 pico IP，单尾鱼默认填 orangepi IP
        self.ip_input.setText(
            DUAL_FISH_CONFIG["fish_ip"] if self.variant == "dual" else FISH_IP)
        if self.profile in ('dual1', 'dual2'):
            self.ip_input.clear()
        self.ip_input.setPlaceholderText("输入机器鱼IP地址")
        
        # 端口输入
        self.port_input = QLineEdit()
        self.port_input.setText(str(
            DUAL_FISH_CONFIG["socket_port"] if self.variant == "dual" else SOCKET_PORT))
        self.port_input.setPlaceholderText("端口")
        self.port_input.setMaximumWidth(60)
        
        self.connection_status_label = QLabel("未连接")
        self.connection_button = QPushButton("连接")
        self.connection_button.clicked.connect(self._toggle_connection)

        # 单目/双目：同一套连接档案（备注+IP+端口，下拉直选）。
        saved_layout = QHBoxLayout()
        self.saved_combo = QComboBox()
        self.saved_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.saved_combo.setMinimumContentsLength(10)
        self.saved_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.saved_combo.currentIndexChanged.connect(self._on_saved_selected)
        saved_layout.addWidget(self.saved_combo, 1)
        connection_layout.addWidget(QLabel("已存:"), 0, 0)
        connection_layout.addLayout(saved_layout, 0, 1)

        remark_row = QHBoxLayout()
        remark_row.addWidget(QLabel("备注:"))
        self.remark_input = QLineEdit()
        self.remark_input.setPlaceholderText("如: 实验室有线")
        remark_row.addWidget(self.remark_input, 1)
        self.save_conn_button = QPushButton("保存")
        self.save_conn_button.setFixedWidth(self.save_conn_button.fontMetrics().horizontalAdvance("保存") + 22)
        self.save_conn_button.setToolTip("以当前备注+IP+端口保存到本地连接档案")
        self.save_conn_button.clicked.connect(self._save_current_connection)
        remark_row.addWidget(self.save_conn_button)
        self.del_conn_button = QPushButton("删除")
        self.del_conn_button.setFixedWidth(self.del_conn_button.fontMetrics().horizontalAdvance("删除") + 22)
        self.del_conn_button.setToolTip("删除下拉中当前选中的连接档案")
        self.del_conn_button.clicked.connect(self._delete_saved_connection)
        remark_row.addWidget(self.del_conn_button)
        connection_layout.addLayout(remark_row, 1, 0, 1, 2)
        self._refresh_saved_combo()
        # 已保存档案的顺序不是最近连接顺序；成功连接记录必须最后恢复。
        self._restore_last_connection()
        
        # 布局：IP和端口在同一行
        ip_layout = QHBoxLayout()
        ip_layout.addWidget(self.ip_input)
        ip_layout.addWidget(QLabel(":"))
        ip_layout.addWidget(self.port_input)
        
        connection_layout.addWidget(QLabel("地址:"), 2, 0)
        connection_layout.addLayout(ip_layout, 2, 1)
        connection_layout.addWidget(QLabel("状态:"), 3, 0)
        connection_layout.addWidget(self.connection_status_label, 3, 1)
        self.restart = RestartMenu(self)
        connection_row = QHBoxLayout()
        connection_row.addWidget(self.restart.button, 1)
        connection_row.addWidget(self.connection_button, 1)
        connection_layout.addLayout(connection_row, 4, 0, 1, 2)
        
        layout.addWidget(connection_group)

        if self.variant == 'dual':
            self._create_axis_controls(layout)
            return panel
        
        # 控制方式选择组
        control_group = QGroupBox("控制方式")
        control_layout = QVBoxLayout(control_group)
        
        self.controller_combo = QComboBox()
        self.controller_combo.addItem("键盘控制", "keyboard")
        if self.variant == "dual":
            self.controller_combo.addItem("深度控制", "depth")
            self.controller_combo.addItem("Xbox 控制", "xbox")
        self.controller_combo.currentIndexChanged.connect(self._on_controller_changed)
        
        control_layout.addWidget(QLabel("选择控制方式:"))
        control_layout.addWidget(self.controller_combo)

        # 安全开关：勾选后控制命令才会真正发送，取消勾选会立即发送停止命令
        self.enable_control_checkbox = QCheckBox("启用控制 (默认关闭)")
        self.enable_control_checkbox.setToolTip(
            "勾选后才能控制机器鱼；\n取消勾选将立即发送停止命令")
        self.enable_control_checkbox.toggled.connect(self._on_enable_control_toggled)
        control_layout.addWidget(self.enable_control_checkbox)
        
        # 控制器专用界面容器
        self.controller_widget_container = QWidget()
        self.controller_widget_layout = QVBoxLayout(self.controller_widget_container)
        self.controller_widget_container.setMinimumWidth(240)

        controller_scroll = QScrollArea()
        controller_scroll.setWidgetResizable(True)
        controller_scroll.setWidget(self.controller_widget_container)
        controller_scroll.setMinimumHeight(320)
        controller_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        controller_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        control_layout.addWidget(controller_scroll)
        
        layout.addWidget(control_group)
        
        layout.addStretch()
        
        return panel

    def _create_axis_controls(self, layout):
        """Build one scrolling stack: independent heading first, depth second."""
        self.all_stop_button = QPushButton('全部停止')
        self.all_stop_button.setToolTip('关闭航向与深度两路控制，停尾并将胸鳍回到安全中位')
        self.all_stop_button.clicked.connect(lambda: self._stop_all_controls())
        layout.addWidget(self.all_stop_button)
        self.control_ownership_label = QLabel('航向和深度控制均未启动')
        self.control_ownership_label.setWordWrap(True)
        layout.addWidget(self.control_ownership_label)

        content = QWidget()
        controls_layout = QVBoxLayout(content)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        self.heading_group = QGroupBox('航向控制')
        heading_layout = QVBoxLayout(self.heading_group)
        heading_layout.addWidget(QLabel('控制类型'))
        self.controller_combo = NoWheelComboBox()
        self.controller_combo.addItem('键盘控制', 'keyboard')
        self.controller_combo.addItem('Xbox 控制', 'xbox')
        self.controller_combo.addItem('自主控制', 'autonomous')
        self.controller_combo.currentIndexChanged.connect(self._on_controller_changed)
        heading_layout.addWidget(self.controller_combo)
        self.enable_control_checkbox = QCheckBox('启动航向控制')
        self.enable_control_checkbox.setToolTip('仅启停尾鳍/手动输入通道，不关闭独立深度PID')
        self.enable_control_checkbox.toggled.connect(self._on_enable_control_toggled)
        self.heading_enable_checkbox = self.enable_control_checkbox
        heading_layout.addWidget(self.enable_control_checkbox)
        self.tail_trim = TailTrim(self)
        self.tail_trim.requested.connect(self._set_tail_trim)
        self.tail_trim.changed.connect(self._apply_main_ui_state)
        self.tail_trim.saved.connect(self._tail_trim_saved)
        self.tail_trim.error.connect(self._on_controller_status_changed)
        self.controller_widget_container = QWidget()
        self.controller_widget_layout = QVBoxLayout(self.controller_widget_container)
        self.controller_widget_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.addWidget(self.controller_widget_container)
        controls_layout.addWidget(self.heading_group)

        self.depth_group = QGroupBox('深度控制')
        depth_layout = QVBoxLayout(self.depth_group)
        depth_layout.addWidget(QLabel('控制类型'))
        self.depth_controller_combo = NoWheelComboBox()
        self.depth_controller_combo.addItem('单闭环 PID', 'pid')
        self.depth_controller_combo.addItem('并联双闭环 PID', 'parallel_pid')
        self.depth_controller_combo.currentIndexChanged.connect(self._on_depth_controller_changed)
        depth_layout.addWidget(self.depth_controller_combo)
        self.depth_enable_checkbox = QCheckBox('启动深度控制')
        self.depth_enable_checkbox.setToolTip('独立控制胸鳍；启动后屏蔽Q/E、Y/A/RT等手动胸鳍输入')
        self.depth_enable_checkbox.toggled.connect(self._set_depth_control_armed)
        depth_layout.addWidget(self.depth_enable_checkbox)
        self.depth_widget_container = QWidget()
        self.depth_widget_layout = QVBoxLayout(self.depth_widget_container)
        self.depth_widget_layout.setContentsMargins(0, 0, 0, 0)
        depth_layout.addWidget(self.depth_widget_container)
        controls_layout.addWidget(self.depth_group)
        controls_layout.addStretch()
        self.axis_control_scroll = QScrollArea()
        self.axis_control_scroll.setWidgetResizable(True)
        self.axis_control_scroll.setWidget(content)
        self.axis_control_scroll.setMinimumHeight(120)
        self.axis_control_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        layout.addWidget(self.axis_control_scroll, 1)
    
    def _init_controllers(self):
        """初始化控制器"""
        # 键盘控制器
        self.controllers['keyboard'] = KeyboardController(
            enable_kappa=self.variant == 'dual',
            turn_direction=1,
            enable_phase=self.variant == 'dual',
            enable_experiments=self.variant == 'dual',
            variant=self.profile)
        warning = self.controllers['keyboard']._parameter_storage_warning
        if warning:
            self._log_message(warning)
        if self.variant == "dual":
            from controllers.depth import DEFAULT_PARAMS_PATH
            from controllers.parallel_depth import PARAMS_PATH
            from controllers.xbox import PARAMS_FILE
            if self.profile == 'dual2':
                self.controllers['keyboard'].tail_trim = self.tail_trim
            self.controllers['depth'] = DepthAxisController(params_path=profile_path(DEFAULT_PARAMS_PATH, self.profile))
            self.controllers['parallel_depth'] = ParallelDepthController(params_path=profile_path(PARAMS_PATH, self.profile))
            self.controllers['xbox'] = XboxController(params_path=profile_path(PARAMS_FILE, self.profile))
            auto_path = (self.controllers['keyboard']._params_path.with_name(
                f'autonomous_params_{self.profile}.json') if self.profile in ('dual1', 'dual2') else None)
            self.controllers['autonomous'] = AutonomousController(params_path=auto_path)
            self.axis_coordinator = ControlCoordinator(
                {name: self.controllers[name] for name in ('keyboard', 'xbox', 'autonomous')},
                self.controllers['depth'], self)
            depth_widget = self.controllers['depth'].get_control_widget()
            self._prepare_axis_widget(depth_widget)
            self.depth_widget_layout.addWidget(depth_widget)
        
        # 默认选择键盘控制器
        self._switch_controller('keyboard')
        
    def _init_connections(self):
        """初始化信号连接"""
        # 控制器信号连接
        for controller in self.controllers.values():
            if self.variant != 'dual':
                controller.control_command_generated.connect(self._on_control_command)
            controller.status_changed.connect(self._on_controller_status_changed)
            controller.parameters_saved.connect(self._on_parameters_saved)
            if hasattr(controller, 'remote_fault'):
                controller.remote_sender = self._send_board_depth_request
                controller.remote_fault.connect(self._on_board_depth_fault)
        if self.axis_coordinator is not None:
            self.axis_coordinator.command_generated.connect(self._on_axes_command)
            self.axis_coordinator.state_changed.connect(self._apply_main_ui_state)
            self.axis_coordinator.status_changed.connect(self._log_message)
        xbox_controller = self.controllers.get("xbox")
        if xbox_controller is not None:
            xbox_controller.emergency_stop_requested.connect(
                self._on_xbox_emergency_stop)
        
        # 键盘状态组件信号连接  
        self.keyboard_status_widget.plot_cleared.connect(self._on_plot_cleared)
        
        # 连接状态变化信号（线程安全）
        self.connection_changed_signal.connect(self._handle_connection_changed, Qt.QueuedConnection)
        self.board_state_signal.connect(self._handle_board_state, Qt.QueuedConnection)
        if self.variant == "dual":
            self.video_widget.state_changed.connect(self._sync_video_actions)
            self.video_widget.detection.message.connect(self._log_message)
            self.video_widget.set_fish_connection_available(False)
            self.depth_panel.set_parent_connection_available(False)
        self._sync_video_actions()
    
    def _switch_controller(self, controller_name: str):
        """在未启用控制时切换控制器；重复选择保持幂等。"""
        if self.axis_coordinator is not None:
            if not self.axis_coordinator.select_heading(controller_name):
                self._sync_controller_selection()
                return False
            changed = controller_name != self._current_controller_name
            self.current_controller = self.axis_coordinator.heading
            self._current_controller_name = controller_name
            if changed:
                self._update_controller_widget()
                self.axis_coordinator._sync_pectoral_owner()
            self._sync_controller_selection()
            self._sync_tail_trim()
            return True
        if controller_name not in self.controllers:
            self._log_message(f"未知控制器: {controller_name}")
            self._sync_controller_selection()
            return False
        if self._control_armed:
            self._log_message("控制已启用，请先关闭控制再切换控制方式")
            self._sync_controller_selection()
            return False
        if controller_name == self._current_controller_name:
            self._sync_controller_selection()
            return True

        # 停用当前控制器
        if self.current_controller and self.current_controller.active:
            self.current_controller.deactivate()
            
        # 切换到新控制器
        self.current_controller = self.controllers[controller_name]
        self._current_controller_name = controller_name
        
        # 更新控制器界面
        self._update_controller_widget()
        
        self._sync_controller_selection()
        self._log_message(f"已切换到{controller_name}控制器")
        return True
    
    def _update_controller_widget(self):
        """更新控制器界面"""
        # 清空当前界面
        for i in reversed(range(self.controller_widget_layout.count())):
            self.controller_widget_layout.itemAt(i).widget().setParent(None)
        
        # 添加新的控制器界面
        if self.current_controller:
            widget = self.current_controller.get_control_widget()
            if self.variant == 'dual':
                first = widget.layout().itemAt(0).widget()
                if isinstance(first, QLabel):
                    first.hide()  # The outer heading group already names the selected type.
                self._prepare_axis_widget(widget)
            self.controller_widget_layout.addWidget(widget)

    def _prepare_axis_widget(self, widget):
        """Keep parameter names single-line and give spare width to editable fields."""
        if widget.property('integrated_axis_prepared'):
            return
        widget.setProperty('integrated_axis_prepared', True)
        for editor in widget.findChildren(QAbstractSpinBox) + widget.findChildren(QComboBox):
            editor.installEventFilter(self)
            if isinstance(editor, QAbstractSpinBox):
                editor.lineEdit().installEventFilter(self)
        compact = bool(widget.property('compact_parameter_view'))
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        for label in widget.findChildren(QLabel):
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        for grid in widget.findChildren(QGridLayout):
            for row in range(grid.rowCount()):
                item = grid.itemAtPosition(row, 0)
                label = item.widget() if item is not None else None
                field = grid.itemAtPosition(row, 1)
                # Parameter grids have a numeric field or the direct-PWM button row.
                if (isinstance(label, QLabel) and field is not None and
                        (isinstance(field.widget(), QAbstractSpinBox) or field.layout() is not None)):
                    label.setWordWrap(False)
                    label.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
                    grid.setColumnStretch(0, 0)
                    grid.setColumnStretch(1, 1)
        for form in widget.findChildren(QFormLayout):
            form.setRowWrapPolicy(QFormLayout.DontWrapRows)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.LabelRole)
                label = item.widget() if item is not None else None
                if isinstance(label, QLabel):
                    label.setWordWrap(False)
                    label.setMinimumWidth(0 if compact else 76)
                    label.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        for spin in widget.findChildren(QAbstractSpinBox):
            spin.setProperty('adaptive_parameter_width', True)
            spin.setProperty('compact_parameter_view', compact)
            spin.setMinimumWidth(0)
            spin.setMaximumWidth(16777215)
            spin.setSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.Fixed)
            spin.updateGeometry()
        for group in widget.findChildren(QGroupBox):
            if group.title() in ('控制按键说明', '控制映射'):
                group.hide()
                toggle = QPushButton('显示按键说明')
                toggle.setCheckable(True)
                toggle.toggled.connect(group.setVisible)
                widget.layout().insertWidget(0, toggle)
    
    def _on_controller_changed(self, index):
        """控制器选择改变事件"""
        controller_name = self.controller_combo.itemData(index)
        self._request_controller(controller_name)

    def _request_controller(self, controller_name):
        """统一处理下拉框与菜单发起的控制器选择。"""
        return self._switch_controller(controller_name)

    def _sync_controller_selection(self):
        """使下拉框、菜单和真实控制器永远指向同一项。"""
        if not self._current_controller_name:
            return
        index = self.controller_combo.findData(self._current_controller_name)
        if index >= 0 and self.controller_combo.currentIndex() != index:
            self.controller_combo.blockSignals(True)
            self.controller_combo.setCurrentIndex(index)
            self.controller_combo.blockSignals(False)
        for name, action in self.controller_actions.items():
            action.blockSignals(True)
            action.setChecked(name == self._current_controller_name)
            action.blockSignals(False)
    
    def _refresh_saved_combo(self):
        """用连接档案刷新下拉框（首项为占位提示）。"""
        if self.saved_combo is None:
            return
        self.saved_combo.blockSignals(True)
        self.saved_combo.clear()
        self.saved_combo.addItem("选择已存连接…", None)
        for e in self.connection_store.entries:
            self.saved_combo.addItem(
                f"{e.get('remark') or '未命名'}  [{e['ip']}:{e['port']}]", e)
        self.saved_combo.blockSignals(False)
        # 档案默认首条不代表最后成功连接；启动时随后恢复独立的成功记录。
        if self.connection_store.entries:
            self.saved_combo.setCurrentIndex(1)
            self._on_saved_selected(1)

    def _on_saved_selected(self, index):
        """下拉选择已存连接：填充 IP/端口输入框。"""
        if self.saved_combo is None:
            return
        entry = self.saved_combo.itemData(index)
        if not entry:
            return
        self.ip_input.setText(entry["ip"])
        self.port_input.setText(str(entry["port"]))
        self.remark_input.setText(entry.get("remark") or "")
        self.saved_combo.setToolTip(self.saved_combo.itemText(index))

    def _restore_last_connection(self):
        """恢复当前鱼体最后成功连接的地址；缺失/损坏时保留原默认或档案。"""
        endpoint = self._settings.value(f"connection/last_successful/{self.profile}")
        if not isinstance(endpoint, dict):
            return
        ip = endpoint.get('ip')
        try:
            port = int(endpoint.get('port'))
        except (TypeError, ValueError):
            return
        if not isinstance(ip, str) or not ip.strip() or not 1 <= port <= 65535:
            return
        self.ip_input.setText(ip.strip())
        self.port_input.setText(str(port))
        if self.saved_combo is not None:
            selected = 0
            for index in range(1, self.saved_combo.count()):
                entry = self.saved_combo.itemData(index)
                if entry and entry.get('ip') == ip.strip() and entry.get('port') == port:
                    selected = index
                    break
            self.saved_combo.blockSignals(True)
            self.saved_combo.setCurrentIndex(selected)
            self.saved_combo.blockSignals(False)
            entry = self.saved_combo.itemData(selected)
            self.remark_input.setText(entry.get('remark') or '' if entry else '')

    def _remember_last_connection(self, ip, port):
        """成功连接时立即落盘，按鱼体隔离；保存失败不打断实际连接。"""
        try:
            self._settings.setValue(f"connection/last_successful/{self.profile}",
                                    {'ip': str(ip).strip(), 'port': int(port)})
            self._settings.sync()
            if self._settings.status() != self._settings.NoError:
                self._log_message('连接已成功，但保存上次连接地址失败')
        except (TypeError, ValueError, OSError) as exc:
            self._log_message(f'连接已成功，但保存上次连接地址失败: {exc}')

    def _save_current_connection(self):
        """把当前 IP/端口 连同备注写入本地连接档案。"""
        ip = self.ip_input.text().strip()
        port = self.port_input.text().strip()
        if not ip:
            QMessageBox.warning(self, "保存失败", "IP 为空，无法保存")
            return
        try:
            port = int(port)
            if not 1 <= port <= 65535:
                raise ValueError('port out of range')
        except ValueError:
            QMessageBox.warning(self, "保存失败", "端口必须是1—65535之间的整数")
            return
        remark = self.remark_input.text().strip() if self.remark_input else ""
        try:
            self.connection_store.add(remark, ip, port)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", f"连接档案无法写入：{exc}")
            return
        self._refresh_saved_combo()
        self._log_message(f"已保存连接档案: {remark or '未命名'} {ip}:{port}")

    def _delete_saved_connection(self):
        """删除下拉中当前选中的连接档案。"""
        if self.saved_combo is None:
            return
        index = self.saved_combo.currentIndex()
        entry = self.saved_combo.itemData(index)
        if not entry:
            QMessageBox.information(self, "提示", "请先在下拉框选择要删除的连接")
            return
        self.connection_store.remove(index - 1)
        self._refresh_saved_combo()
        self._log_message("已删除连接档案")

    def _restore_splitter_sizes(self):
        """按鱼型读取首选宽度；旧版被压至最小值的布局只迁移一次。"""
        key = f'layout/sidebar_widths/{self.variant}'
        stored = self._settings.value(key)
        legacy = stored is None
        if legacy:
            stored = self._settings.value(f'layout/main_splitter/{self.variant}')
        default = (420, 360) if self.variant == 'dual' else (360, 280)
        values = stored.split(',') if isinstance(stored, str) else stored
        try:
            if not isinstance(values, (list, tuple)) or len(values) != (3 if legacy else 2):
                raise ValueError
            left, right = int(values[0]), int(values[-1])
            if not (170 <= left <= 16384 and 170 <= right <= 16384):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            left, right = default
        if legacy:
            if left == right == 170:
                left, right = default
            revision = self._settings.value(f'layout/right_sidebar_default_revision/{self.variant}', '0')
            if self.variant == 'dual' and (right == 170 or
                    (str(revision) != '2' and any(abs(right-old) <= 4 for old in (280, 300)))):
                right = default[1]
        self._sidebar_widths = [left, right]
        collapsed = str(self._settings.value(
            f'layout/right_sidebar_collapsed/{self.variant}', 'false')).lower() == 'true'
        self.set_right_sidebar_collapsed(collapsed, persist=False)
        self._fit_sidebar_widths()
        if legacy:
            self._persist_sidebar_preferences()

    def _fit_sidebar_widths(self):
        """压缩只影响显示；最大化或换回大屏时恢复用户选择。"""
        splitter = self.main_splitter
        total = splitter.contentsRect().width() - 2 * splitter.handleWidth()
        if total <= 0:
            return
        left, right = self._sidebar_widths
        # 普通窗口优先给右栏留出内容、收起轨道和滚动条，用户主动拖窄的除外。
        minimum = min(right, 300)
        left = min(left, max(170, total - 320 - minimum))
        right = (self._right_sidebar_rail_width if self._right_sidebar_collapsed
                 else min(right, max(170, total - left - 320)))
        splitter.setSizes([left, max(1, total - left - right), right])
        self._applied_sidebar_sizes = splitter.sizes()

    def resizeEvent(self, event):
        """窗口缩放不是用户拖动分栏。"""
        super().resizeEvent(event)
        if getattr(self, '_sidebar_widths', None) and not self.isMinimized():
            self._fit_sidebar_widths()

    def _on_splitter_moved(self, position, index):
        """只更新所拖动的一侧，不能把另一侧临时挤窄的值存下来。"""
        if self._sidebar_widths is None or index not in (1, 2):
            return
        sizes = self.main_splitter.sizes()
        if index == 1:
            self._sidebar_widths[0] = sizes[0]
        elif not self._right_sidebar_collapsed:
            self._sidebar_widths[1] = sizes[2]
        self._applied_sidebar_sizes = sizes
        self._persist_sidebar_preferences(sync=False)

    def _toggle_right_sidebar(self):
        """只切换侧栏可见性，不改变连接、控制器或标签页状态。"""
        self.set_right_sidebar_collapsed(not self._right_sidebar_collapsed)

    def set_right_sidebar_collapsed(self, collapsed, persist=True):
        """幂等收放右栏，将释放的宽度交给画布并记住展开宽度。"""
        collapsed = bool(collapsed)
        if collapsed == self._right_sidebar_collapsed:
            return
        if persist:
            self._capture_sidebar_sizes()
        if collapsed:
            self.right_sidebar_content.hide()
            self.right_sidebar_scroll.hide()
            self.right_panel.setFixedWidth(self._right_sidebar_rail_width)
        else:
            self.right_panel.setMaximumWidth(16777215)
            self.right_panel.setMinimumWidth(170)
            self.right_sidebar_content.show()
            self.right_sidebar_scroll.show()
        self._right_sidebar_collapsed = collapsed
        self.right_sidebar_toggle.setArrowType(Qt.LeftArrow if collapsed else Qt.RightArrow)
        label = '向左展开侧栏' if collapsed else '向右收起侧栏'
        self.right_sidebar_toggle.setToolTip(label)
        self.right_sidebar_toggle.setAccessibleName(label)
        if self._sidebar_widths:
            self._fit_sidebar_widths()
        if persist:
            self._persist_sidebar_preferences()

    def _capture_sidebar_sizes(self):
        """兼容直接 setSizes 的布局操作，不读取尚未显示或临时缩放的窗口。"""
        if not self._sidebar_widths or not self.isVisible() or self.isMinimized():
            return
        sizes = self.main_splitter.sizes()
        applied = self._applied_sidebar_sizes
        if sum(sizes) == sum(applied):
            if sizes[0] != applied[0]:
                self._sidebar_widths[0] = sizes[0]
            if not self._right_sidebar_collapsed and sizes[2] != applied[2]:
                self._sidebar_widths[1] = sizes[2]
        self._applied_sidebar_sizes = sizes

    def _save_splitter_sizes(self):
        """关闭时同步最后一次拖动，即使防抖计时尚未到期。"""
        self._capture_sidebar_sizes()
        self._persist_sidebar_preferences()

    def _persist_sidebar_preferences(self, sync=True):
        """只保存左右展开宽度，中央画布使用剩余空间。"""
        if not self._sidebar_widths:
            return
        self._settings.setValue(f'layout/sidebar_widths/{self.variant}',
                                ','.join(map(str, self._sidebar_widths)))
        self._settings.setValue(f'layout/right_sidebar_collapsed/{self.variant}',
                                self._right_sidebar_collapsed)
        if sync:
            self._sidebar_sync.stop()
            self._settings.sync()
        else:
            self._sidebar_sync.start()

    def _sync_video_actions(self):
        """使视频菜单与双目页面的真实状态保持一致。"""
        if not getattr(self, "video_actions", None):
            return
        if self.variant != "dual" or not hasattr(self, "video_widget"):
            return
        states = self.video_widget.get_action_states()
        for name, action in self.video_actions.items():
            action.setEnabled(bool(states.get(name, False)))
        camera_action = self.video_actions.get("camera_toggle")
        if camera_action is not None:
            camera_action.setText(states.get("camera_text", "开启摄像头"))

    def _active_legacy_video_widget(self):
        """返回单尾鱼视频页当前标签的实际组件。"""
        tabs = getattr(self.video_widget, "tabs", None)
        return tabs.currentWidget() if tabs is not None else self.video_widget

    def _start_legacy_camera(self):
        """安全转发单尾鱼当前视频页的启动操作。"""
        widget = self._active_legacy_video_widget()
        if hasattr(widget, "_start_camera"):
            widget._start_camera()
        elif hasattr(widget, "_toggle_connection"):
            widget._toggle_connection()

    def _stop_legacy_camera(self):
        """安全转发单尾鱼当前视频页的停止操作。"""
        widget = self._active_legacy_video_widget()
        if hasattr(widget, "_stop_camera"):
            widget._stop_camera()
        elif hasattr(widget, "_disconnect"):
            widget._disconnect()

    def _start_video_recording(self):
        """按鱼体变体启动录制，不调用不存在的组件方法。"""
        widget = self.video_widget if self.variant == "dual" \
            else self._active_legacy_video_widget()
        if self.variant == "dual" and not widget.recording:
            widget._toggle_recording()
        elif hasattr(widget, "_start_recording"):
            widget._start_recording()
        elif hasattr(widget, "_toggle_recording"):
            widget._toggle_recording()

    def _stop_video_recording(self):
        """按鱼体变体停止录制，重复操作保持幂等。"""
        widget = self.video_widget if self.variant == "dual" \
            else self._active_legacy_video_widget()
        if self.variant == "dual":
            if widget.recording:
                widget._stop_recording()
        elif hasattr(widget, "_stop_recording"):
            widget._stop_recording()

    def _can_set_trim(self):
        c = self.axis_coordinator
        return (self.profile == 'dual2' and self._profile_verified and c.connected
                and c.heading_enabled and c.heading_name == 'keyboard'
                and not c.depth_enabled and not self.restart.busy and
                self._fish_connection_state == 'connected' and
                self.tail_trim.source is self.communication and self.communication.connected)

    def _set_tail_trim(self, index):
        """只在用户启用键盘且已停摆时设定，不替用户解锁或终止实验。"""
        if not self._can_set_trim():
            return
        if not self.controllers['keyboard'].tail_is_idle():
            self._on_controller_status_changed('偏置保存失败：请先点击停止/归中，再设定')
            return
        self.tail_trim.submit(index)

    def _tail_trim_saved(self, title, changes):
        """板端持久化后立即刷新零幅值目标；不恢复已关闭的控制。"""
        self._on_parameters_saved(title, changes)
        if self._can_set_trim() and self.controllers['keyboard'].tail_is_idle():
            self.controllers['keyboard'].stop_motion()

    def _sync_tail_trim(self):
        """双尾键盘只展示两路，已标定时其余模式沿用同一对中位。"""
        if self.profile != 'dual2':
            return
        board_trim = self.tail_trim.confirmed is not None
        for controller in self.axis_coordinator.headings.values():
            paired = board_trim or isinstance(controller, KeyboardController)
            changed = getattr(controller, 'use_tail_trim', False) != paired
            controller.use_tail_trim = paired
            if changed and isinstance(controller, KeyboardController) and hasattr(controller, '_param_label'):
                controller._param_label.setText(controller._format_parameter_summary())
                controller._offset_label.setText('转向偏置: 0.000 rad')
            for widget in getattr(controller, 'legacy_bias_widgets', ()):
                widget.setVisible(not paired)
        self.tail_trim.refresh(self._can_set_trim())

    def _apply_main_ui_state(self):
        """根据主连接与总控制状态集中刷新主界面可操作性。"""
        state = self._fish_connection_state
        self._refresh_network_label()
        connected = state == "connected"
        if not connected:
            if self._direct:
                self._direct = DirectLink()
            self._profile_verified = self.profile not in ('dual1', 'dual2')
            self._profile_warning = False
            self._pending_endpoint = None
            self.sensor_rate_label.clear()
            self._depth_handover_session = None
        idle = state == "disconnected"
        busy = state in ("connecting", "disconnecting")

        if self.axis_coordinator is not None:
            self.axis_coordinator.set_connected(bool(connected and self.communication and self.communication.connected))
            self._control_armed = self.axis_coordinator.heading_enabled
            self._set_control_checkbox(self._control_armed)
            depth_enabled = self.axis_coordinator.depth_enabled
            if not self._control_armed:
                self._pressed_keys.clear()
                self.key_status_label.setText('当前按键：无')
                if not depth_enabled and self._direct:
                    self._direct.stop()
            if not connected or self.tail_trim.source not in (None, self.communication):
                self.tail_trim.reset()
            self._sync_tail_trim()
            for widget in (self.depth_enable_checkbox, self.depth_control_action):
                widget.blockSignals(True)
                widget.setChecked(depth_enabled)
                widget.blockSignals(False)
                widget.setEnabled(connected and self._profile_verified and not self.tail_trim.pending)
            self.depth_controller_combo.setEnabled(not depth_enabled)
            self.depth_widget_container.setEnabled(depth_enabled)
            self.axis_coordinator.depth._set_parameter_widgets_enabled(depth_enabled)
            self.all_stop_button.setEnabled(connected and self._profile_verified)
            self._refresh_control_ownership()

        self.restart.refresh()
        busy = busy or self.restart.busy
        self.connection_button.setEnabled(not busy)
        self.connection_button.setText(
            "断开" if connected else
            "连接中..." if state == "connecting" else
            "断开中..." if state == "disconnecting" else "连接")
        self.connect_action.setEnabled(not busy)
        self.connect_action.setText(
            "断开连接(&D)" if connected else "连接机器鱼(&C)")
        for widget in (self.ip_input, self.port_input):
            widget.setEnabled(idle)
        for widget in (self.saved_combo, self.remark_input,
                       getattr(self, "save_conn_button", None),
                       getattr(self, "del_conn_button", None)):
            if widget is not None:
                widget.setEnabled(idle)

        self.enable_control_checkbox.setEnabled(connected and self._profile_verified and (self._control_armed or not (
            self.axis_coordinator is not None and self.tail_trim.pending)))
        self.controller_widget_container.setEnabled(self._control_armed)
        self.controller_combo.setEnabled(not self._control_armed)
        for action in self.controller_actions.values():
            action.setEnabled(not self._control_armed)
        self._sync_controller_selection()
        self._sync_video_actions()

    def _set_control_checkbox(self, checked):
        """不触发回调地同步总控制复选框。"""
        self.enable_control_checkbox.blockSignals(True)
        self.enable_control_checkbox.setChecked(bool(checked))
        self.enable_control_checkbox.blockSignals(False)

    def _set_control_armed(self, armed, send_stop=True):
        """幂等地启用/停用当前控制器，停用前优先发安全停止帧。"""
        if armed and (not self._profile_verified or (self.axis_coordinator is not None and self.tail_trim.pending)):
            return False
        if armed and self._direct and not self._direct_ready():
            return False
        if not armed and hasattr(self, '_pressed_keys'):
            self._pressed_keys.clear()
            self.key_status_label.setText('当前按键：无')
        if self.axis_coordinator is not None:
            self.axis_coordinator.set_connected(bool(self._fish_connection_state == 'connected'
                and self.communication and self.communication.connected))
            previous = self.axis_coordinator.heading_enabled
            arm = getattr(self.communication, 'send_control_arm', None)
            self._starting_heading = bool(self._direct and armed and not previous and callable(arm))
            try:
                result = self.axis_coordinator.set_heading_enabled(armed, send=send_stop)
            finally:
                self._starting_heading = False
            if result and armed and not previous:
                if self._direct and self.axis_coordinator.depth_enabled:
                    self.axis_coordinator._publish(force=True)
                elif callable(arm):
                    if not arm():
                        self.axis_coordinator.set_heading_enabled(False, send=False)
                        self._log_message('控制重新启动请求发送失败，航向控制未启用')
                        result = False
                    else:
                        if self._direct:
                            self._direct.arm(time.monotonic())
                        self.axis_coordinator._publish(force=True)
            self._apply_main_ui_state()
            return result
        armed = bool(armed)
        if armed == self._control_armed:
            self._set_control_checkbox(armed)
            self._apply_main_ui_state()
            return True
        if armed and self._fish_connection_state != "connected":
            self._set_control_checkbox(False)
            self._log_message("未连接机器鱼，不能启用控制")
            self._apply_main_ui_state()
            return False
        if armed:
            self._single_remote_armed_seen = False
            arm = getattr(self.communication, 'send_control_arm', None)
            if callable(arm) and not arm():
                self._set_control_checkbox(False)
                self._log_message('控制启用请求发送失败，未启用控制')
                self._apply_main_ui_state()
                return False
            if not self.current_controller.activate():
                self._control_armed = False
                self._set_control_checkbox(False)
                self._apply_main_ui_state()
                return False
            self._control_armed = True
            if isinstance(self.current_controller, KeyboardController):
                self.current_controller.stop_motion()
            self._set_control_checkbox(True)
        else:
            if send_stop:
                self._send_stop_command()
            # 先撤销主窗口发送权，再让控制器清理内部状态。
            # 深度控制器关 PID 时会产生回中命令，此顺序可防止
            # 回中命令携带旧的尾鳍运动状态再次发出。
            self._control_armed = False
            if self.current_controller and self.current_controller.active:
                self.current_controller.deactivate()
            self._set_control_checkbox(False)
        self._apply_main_ui_state()
        return True

    def _set_depth_control_armed(self, armed):
        """Independently start/stop depth PID without arming or changing heading control."""
        if self.axis_coordinator is None or (armed and (not self._profile_verified or self.tail_trim.pending)):
            return False
        if armed and self._direct and not self._direct_ready():
            return False
        self.axis_coordinator.set_connected(bool(self._fish_connection_state == 'connected'
            and self.communication and self.communication.connected))
        previous = self.axis_coordinator.depth_enabled
        if (armed and not previous and self.axis_coordinator.connected and
                not (self._direct and self.axis_coordinator.heading_enabled)):
            arm = getattr(self.communication, 'send_control_arm', None)
            if callable(arm) and not arm():
                self._log_message('控制重新启动请求发送失败，深度控制未启用')
                self._apply_main_ui_state()
                return False
            if self._direct and callable(arm):
                self._direct.arm(time.monotonic())
        result = self.axis_coordinator.set_depth_enabled(armed)
        self._apply_main_ui_state()
        if result and previous != self.axis_coordinator.depth_enabled:
            message = '深度控制已启动（等待新深度样本）' if armed else '深度控制已停止，胸鳍已交回手动/保持'
            self._log_message(message)
            self.status_bar.showMessage(message)
        return result

    def _on_depth_controller_changed(self, index):
        """Switch the cached depth view and tagged source only when that axis is stopped."""
        if self.axis_coordinator is None:
            return
        name = self.depth_controller_combo.itemData(index)
        controller = self.controllers.get('parallel_depth' if name == 'parallel_pid' else 'depth')
        if controller is None or not self.axis_coordinator.select_depth(controller):
            self.depth_controller_combo.blockSignals(True)
            current = 'parallel_pid' if self.axis_coordinator.depth is self.controllers['parallel_depth'] else 'pid'
            self.depth_controller_combo.setCurrentIndex(self.depth_controller_combo.findData(current))
            self.depth_controller_combo.blockSignals(False)
            return
        for i in reversed(range(self.depth_widget_layout.count())):
            self.depth_widget_layout.itemAt(i).widget().setParent(None)
        widget = controller.get_control_widget()
        self._prepare_axis_widget(widget)
        self.depth_widget_layout.addWidget(widget)
        self._apply_main_ui_state()
        if name == 'parallel_pid':
            QTimer.singleShot(0, self._fit_parallel_depth_view)

    def _fit_parallel_depth_view(self):
        """Fit the compact two-column form without retaining an oversized old sidebar."""
        if self.depth_controller_combo.currentData() != 'parallel_pid':
            return
        widget = self.controllers['parallel_depth'].get_control_widget()
        sizes = self.main_splitter.sizes()
        required = widget.minimumSizeHint().width() + 60
        total = sum(sizes)
        right = self._right_sidebar_rail_width if self._right_sidebar_collapsed else sizes[2]
        left = max(320, min(required, max(320, total - right - 420)))
        self.main_splitter.setSizes([left, max(320, total-left-right), right])
        # 双列参数临时适配左栏，不将程序调整当作用户拖动。
        self._applied_sidebar_sizes = self.main_splitter.sizes()
        self.axis_control_scroll.widget().layout().activate()
        position = self.depth_group.mapTo(self.axis_control_scroll.widget(), QPoint(0, 0))
        self.axis_control_scroll.verticalScrollBar().setValue(position.y())

    def _refresh_control_ownership(self):
        """Display actual actuator ownership independently of which type is selected."""
        coordinator = self.axis_coordinator
        if coordinator is None:
            return
        heading = self.controller_combo.currentText() if coordinator.heading_enabled else '已停止'
        pectoral = self.depth_controller_combo.currentText() if coordinator.depth_enabled else '航向页手动' if coordinator.heading_enabled else '保持/安全中位'
        self.control_ownership_label.setText(f'尾鳍：{heading}\n胸鳍：{pectoral} · {coordinator.last_pwm} μs')

    def _on_axes_command(self, command):
        """Send only the coordinator's whole-frame snapshot; no independent source can send."""
        if not self._profile_verified or self._starting_heading:
            return
        if self.profile == 'dual1' and hasattr(command, 'tail_turn'):
            del command.tail_turn
        self._refresh_control_ownership()
        if self.axis_coordinator.depth_enabled:
            command.pectoral_owner = 'pico_depth'
        elif self._depth_handover_session is not None and not self._force_safe_neutral:
            command.pectoral_owner = 'pico_hold'
        if (self._fish_connection_state == 'connected' and self.communication and
                self.communication.connected and self.axis_coordinator.connected):
            try:
                if not self.communication.send_control_command(command):
                    self._log_message('组合控制指令发送失败')
                elif self._direct and (self.axis_coordinator.heading_enabled or self.axis_coordinator.depth_enabled):
                    self._direct.sent(time.monotonic())
            except Exception as exc:
                self._log_message(f'组合控制指令发送异常: {exc}')

    def _stop_all_controls(self, send_stop=True):
        """Stop both independent channels; not the same operation as stopping heading alone."""
        if self.axis_coordinator is not None:
            if send_stop:
                self._send_stop_command()
            else:
                self.axis_coordinator.stop_all(send=False)
            self._apply_main_ui_state()
        else:
            self._set_control_armed(False, send_stop=send_stop)

    def _toggle_connection(self):
        """切换连接状态"""
        if self._fish_connection_state == "disconnected":
            self._connect_to_fish()
        elif self._fish_connection_state == "connected":
            self._disconnect_from_fish()
    
    def _connect_to_fish(self):
        """连接到机器鱼"""
        if self.restart.busy and self.restart.phase != 'reconnect':
            return
        if self._fish_connection_state != "disconnected":
            return
        try:
            # 获取用户输入的IP地址和端口
            ip_address = self.ip_input.text().strip()
            if not ip_address:
                QMessageBox.warning(self, "输入错误", "请输入有效的IP地址")
                return
            
            try:
                port = int(self.port_input.text().strip())
            except ValueError:
                QMessageBox.warning(self, "输入错误", "请输入有效的端口号")
                return
            
            self._fish_connection_state = "connecting"
            self._apply_main_ui_state()
            self.status_bar.showMessage("正在连接机器鱼...")

            communication = SocketCommunication(
                ip_address=ip_address, port=port)
            self.communication = communication

            # 设置数据回调，实时更新UI
            self.sensor_samples = SensorSamples()
            communication.set_data_callback(self.sensor_samples.receive if self.variant == 'dual'
                                            else self._on_sensor_data_received)
            communication.set_connection_callback(
                lambda connected, source=communication:
                self._on_connection_changed(source, connected))
            communication.set_state_callback(
                lambda state, source=communication: self._on_board_state(source, state))
            # 心跳呼吸灯：心跳线程真实发出一拍 → 信号排队回 UI 线程点亮
            communication.set_heartbeat_callback(
                self.heartbeat_pulse_signal.emit)
            if communication.connect():
                self._finish_fish_connection(ip_address, port)
            else:
                communication.set_connection_callback(None)
                communication.disconnect()
                if self.communication is communication:
                    self.communication = None
                self._fish_connection_state = "disconnected"
                self.connection_status_label.setText("连接失败")
                self.status_bar.showMessage("机器鱼连接失败")
                self._log_message(f"机器鱼连接失败 ({ip_address}:{port})")
                self._apply_main_ui_state()
        except Exception as e:
            self._fish_connection_state = "disconnected"
            self.communication = None
            self._apply_main_ui_state()
            self._log_message(f"连接异常: {e}")
            QMessageBox.critical(self, "连接错误", f"连接失败: {e}")

    def _finish_fish_connection(self, ip_address, port):
        """幂等地完成主连接，再放行从属视频和深度连接。"""
        if self._fish_connection_state == "connected":
            return
        if self.profile in ('dual1', 'dual2'):
            self._pending_endpoint = (ip_address, port)
        else:
            self._remember_last_connection(ip_address, port)
        self._fish_connection_state = "connected"
        self.system_status_widget.set_connected(True)
        self.connection_status_label.setText("已连接" if self._profile_verified else "等待驱动确认")
        self.status_bar.showMessage(f"机器鱼连接成功 ({ip_address}:{port})")
        if self.variant == "dual" and self._profile_verified:
            self._connect_dual_services(ip_address)
        self.data_timer.start(50)
        self.telemetry_timer.start()
        self.connection_start_time = time.time()
        self._apply_main_ui_state()
        self._log_message(f"机器鱼连接成功 (Socket: {ip_address}:{port})")
        self.setFocus()
    
    def _connect_dual_services(self, ip_address):
        """编号档案核对驱动后才连接附属服务，避免占用另一条鱼的视频通道。"""
        self.video_widget.set_fish_connection_available(True)
        self.video_widget.connect_stream()
        self.depth_panel.set_parent_connection_available(True, host=ip_address, auto_connect=True)

    def _disconnect_from_fish(self):
        """断开机器鱼连接"""
        if self._fish_connection_state not in ("connecting", "connected"):
            return
        try:
            was_armed = self._control_armed
            if self.axis_coordinator is not None:
                self._stop_all_controls(send_stop=True)
            else:
                self._set_control_armed(False, send_stop=True)
            if not was_armed and self.axis_coordinator is None:
                # 即使当前未启用控制，主动断链前仍发送一次安全停止帧。
                self._send_stop_command()
            self._fish_connection_state = "disconnecting"
            self._apply_main_ui_state()
            # 停止数据定时器
            self.data_timer.stop()
            self.telemetry_timer.stop()
            self.telemetry_label.setText("控制板: --")
            self._last_telemetry = None
            self.system_status_widget.set_connected(False)
            
            # 双尾鱼：同步断开视频流与深度面板
            if self.variant == "dual":
                self.video_widget.set_fish_connection_available(False)
                self.depth_panel.set_parent_connection_available(False)

            communication = self.communication
            if communication:
                communication.disconnect()
            if self.communication is communication:
                self.communication = None
            self._fish_connection_state = "disconnected"
            # 清除连接时间
            self.connection_start_time = None
                
            self.connection_status_label.setText("未连接")
            self.status_bar.showMessage("已断开连接")
            self._apply_main_ui_state()
            self._log_message("已断开机器鱼连接")
            
        except Exception as e:
            self._log_message(f"断开连接异常: {e}")
    
    def _update_connection_time(self):
        """更新连接时间显示"""
        if self.connection_start_time is not None:
            elapsed_time = time.time() - self.connection_start_time
            hours = int(elapsed_time // 3600)
            minutes = int((elapsed_time % 3600) // 60)
            seconds = int(elapsed_time % 60)
            
            if hours > 0:
                time_str = f"已连接: {hours:02d}:{minutes:02d}:{seconds:02d}"
            else:
                time_str = f"已连接: {minutes:02d}:{seconds:02d}"
            
            self.connection_time_label.setText(time_str)
            self.connection_time_label.setStyleSheet("color: green; font-weight: bold;")
        else:
            self.connection_time_label.setText("未连接")
            self.connection_time_label.setStyleSheet("color: gray; font-weight: bold;")
    
    def _update_data(self):
        """更新数据"""
        if self.communication and self.communication.connected:
            try:
                fish_state = self.communication.get_fish_state()
                if fish_state:
                    remote = getattr(fish_state, 'depth_control', None)
                    if remote is not None and self.axis_coordinator is not None:
                        if (not remote.get('enabled') and remote.get('session_id') == self._depth_handover_session
                                and self._depth_handover_session is not None):
                            self.axis_coordinator.receive_remote_pwm(remote['pwm'], handover=True)
                            self._depth_handover_session = None
                        controller = self.axis_coordinator.depth
                        if self.axis_coordinator.depth_enabled and remote.get('session_id') == controller.remote_session:
                            self.axis_coordinator.receive_remote_pwm(remote['pwm'])
                            self._refresh_control_ownership()
                        controller.receive_remote_state(remote)
                    # 双目鱼：深度五路按零点补出标定后值（零点来自深度面板的
                    # depth_zero.json，未标定时零点为 0，标定后曲线=fused）
                    if fish_state.depth and fish_state.depth.get("fused") is not None:
                        zero = self.depth_panel.zero_offset \
                            if hasattr(self, "depth_panel") else 0.0
                        fish_state.depth["calibrated"] = \
                            fish_state.depth["fused"] - zero
                    if self.variant == 'dual':
                        for received, kind, sample in self.sensor_samples.drain():
                            self.visualization_widget.add_sensor_sample(
                                received, kind, sample, self.depth_panel.zero_offset)
                    else:
                        self.visualization_widget.update_data(fish_state)
            except Exception as e:
                # 降低错误日志频率避免刷屏
                import time
                import traceback
                if not hasattr(self, '_last_error_time') or time.time() - self._last_error_time > 5:
                    self._last_error_time = time.time()
                    self._log_message(f"数据更新异常: {e}")
                    traceback.print_exc()
    
    def _on_sensor_data_received(self, fish_state: FishState):
        """传感器数据接收回调（由Socket线程调用）"""
        # 注意：此方法在工作线程中调用，直接更新会有线程安全问题
        # 数据通过get_fish_state()获取，定时器_update_data会读取并更新UI
        pass

    def _send_board_depth_request(self, request):
        """Send only settings/start/stop intent; calibration offset is applied on Pico."""
        from copy import deepcopy
        if not self.communication or not self.communication.connected or not hasattr(self.communication, 'send_depth_control'):
            return False
        request = deepcopy(request)
        request['params']['zero_offset'] = self.depth_panel.zero_offset
        if request['action'] == 'start':
            self._depth_handover_session = None
        if request['action'] == 'stop' and not self._force_safe_neutral:
            self._depth_handover_session = request['session_id']
        return self.communication.send_depth_control(request)

    def _on_board_depth_fault(self, message):
        """Latch depth off on missing/rejected board state, without changing tail ownership."""
        self._set_depth_control_armed(False)
        self._log_message(message)

    def _on_board_state(self, source, state: dict):
        """Queue immutable packet data with its true local receipt time from the socket thread."""
        from copy import deepcopy
        self.board_state_signal.emit(source, deepcopy(state), time.monotonic())

    def _direct_ready(self):
        """禁止在已知状态超时后再次启控，直到新状态到达。"""
        reason = self._direct.check(time.monotonic())
        if not reason:
            return True
        if self.axis_coordinator.heading_enabled or self.axis_coordinator.depth_enabled:
            self._direct_fault(reason)
        else:
            self._apply_main_ui_state()
            self._on_controller_status_changed(reason + '，暂不启控，请等待状态恢复')
        return False

    def _check_direct_link(self, now=None):
        """周期检查只撤销本地启控，不自动解锁、重连或重放。"""
        c = self.axis_coordinator
        if self._direct and (c.heading_enabled or c.depth_enabled):
            reason = self._direct.check(time.monotonic() if now is None else now)
            if reason:
                self._direct_fault(reason)

    def _direct_fault(self, reason):
        """只请求当前所有者可执行的 stop，不给其他客户端发送全局急停。"""
        self._direct.stop(fault=True)
        self._stop_all_controls(send_stop=False)
        self._depth_handover_session = None
        stop = getattr(self.communication, 'send_control_stop', None)
        sent = callable(stop) and stop()
        message = (f'{reason}；本机已停控，' + ('已请求停止' if sent else '停止请求未发出') +
                   '，未确认实体停机。检查安全及连接后请手动重新启控')
        self._log_message(message)
        self.status_bar.showMessage(message)

    @pyqtSlot(object, object, float)
    def _handle_board_state(self, source, state, received_at):
        """Consume only the current connection's telemetry, exclusively on the GUI thread."""
        if source is not self.communication or self._fish_connection_state != 'connected':
            return
        if self.variant == 'dual':
            if state.get('type') == 'tail_trim_ack':
                self.tail_trim.acknowledge(source, state)
                return
            if self.profile in ('dual1', 'dual2') and not self._profile_verified:
                if (state.get('control_protocol') == 'fish_board_binary_v1' or
                        ('tail_trim' in state) != (self.profile == 'dual2')):
                    if not self._profile_warning:
                        self._profile_warning = True
                        self.connection_status_label.setText("驱动不匹配，请断开")
                        self._log_message('所选鱼号与板端驱动不符，控制已锁定，请检查 IP 或重选鱼号')
                    return
                self._profile_verified = True
                self.connection_status_label.setText("已连接")
                if self._pending_endpoint:
                    endpoint = self._pending_endpoint
                    self._pending_endpoint = None
                    self._remember_last_connection(*endpoint)
                    self._connect_dual_services(endpoint[0])
                self._apply_main_ui_state()
            if self.profile == 'dual2' and 'tail_trim' in state:
                c = self.axis_coordinator
                prior = self._direct.epoch
                reason = self._direct.observe(state, received_at, c.heading_enabled or c.depth_enabled)
                if reason:
                    self._direct_fault(reason)
                elif prior != self._direct.epoch:
                    self._log_message(f'控制桥代数 {self._direct.epoch}，发布计数 {self._direct.count}（非 PWM 反馈）')
                self.tail_trim.readback(source, state['tail_trim'],
                                        self.controllers['keyboard'].get_base_bias())
        self.restart.last_state = (source, state, received_at)
        self.restart.refresh()
        if self.variant == 'single' and state.get('control_protocol') == 'fish_board_binary_v1':
            if state.get('control_armed'):
                self._single_remote_armed_seen = True
            elif self._control_armed and (self._single_remote_armed_seen or
                                          state.get('event') == 'control_rejected'):
                self._set_control_armed(False, send_stop=False)
                self._single_remote_armed_seen = False
                self._log_message('板端控制已停止：' + str(state.get('control_error') or
                    state.get('control_reason') or state.get('message') or '未确认'))
        telemetry = state.get('telemetry')
        if 'network' in state:
            network = state['network']
            self._last_network = dict(network) if isinstance(network, dict) else None
            self._last_network_received_at = received_at
        self._last_telemetry = telemetry if isinstance(telemetry, dict) else None
        self.system_status_widget.add_sample(telemetry, received_at, state.get('timestamp'))

    def _refresh_telemetry_label(self):
        """刷新底栏控制板遥测显示（1Hz，GUI 线程内执行）。"""
        self._refresh_network_label()
        if self.variant == 'dual' and self._fish_connection_state == 'connected':
            imu, depth = self.sensor_samples.rates()
            def rate_text(value, limit):
                """等待、超时和实测值分开显示。"""
                if value is None:
                    return '--'
                if value == 0:
                    return '<span style="color:#bc2424">超时</span>'
                color = '#bc2424' if value < limit else '#237347'
                return f'<span style="color:{color}">{value:.1f} Hz</span>'
            self.sensor_rate_label.setText(f'IMU {rate_text(imu, 15)} | 深度 {rate_text(depth, 7)}')
        else:
            self.sensor_rate_label.clear()
        t = self._last_telemetry
        if not t:
            self.telemetry_label.setText("控制板: --")
            return
        cpu, temp = t.get("cpu_percent"), t.get("soc_temp_c")
        used, total = t.get("mem_used_mb"), t.get("mem_total_mb")
        freq = t.get("cpu_freq_mhz")
        cpu_txt = f"{cpu:.0f}%" if cpu is not None else "--"
        temp_txt = f"{temp:.1f}°C" if temp is not None else "--"
        mem_txt = f"{used}/{total}MB" if used is not None and total else "--"
        freq_txt = f"{freq}MHz" if freq else "--"
        self.telemetry_label.setText(
            f"CPU {cpu_txt} | {temp_txt} | 内存 {mem_txt} | {freq_txt}")

    def _refresh_network_label(self):
        """显示实际控制接口；过期、旧服务和驱动无效值不冒充实时信号。"""
        label, color = '网络：状态未提供', '#777777'
        data = self._last_network
        if self._fish_connection_state != 'connected':
            label = '网络：未连接'
            self._last_network = None
            self._last_network_received_at = None
            data = None
        elif data:
            try:
                age = float(data.get('age_s', math.inf))
                age += max(0., time.monotonic()-self._last_network_received_at)
            except (TypeError, ValueError, OverflowError):
                age = math.inf
            if not math.isfinite(age) or age < 0 or age > 3.:
                label = '网络：信号已过期'
            elif data.get('kind') == 'wired':
                label, color = '网络：有线连接', '#2a6496'
            elif data.get('kind') == 'wifi':
                label = 'Wi-Fi：信号未知'
                rssi = data.get('rssi_dbm')
                if isinstance(rssi, (float, int)) and not isinstance(rssi, bool) and -127 <= rssi < 0:
                    bars = '▂▄▆▇' if rssi >= -55 else '▂▄▆' if rssi >= -65 else '▂▄' if rssi >= -75 else '▂'
                    color = '#238636' if rssi >= -65 else '#a56a00' if rssi >= -75 else '#c0392b'
                    label = f'Wi-Fi {bars}  {rssi:.0f} dBm'
        self.network_label.setText(label)
        self.network_label.setStyleSheet(f'color: {color};')
        interface = data.get('interface', '--') if data else '--'
        self.network_label.setToolTip(
            f'当前控制连接接口：{interface}\n鱼端接收热点的驱动信号值，每秒采样；'
            '信号格仅作粗略分级，不代表控制延迟或实际上传速率。超过3秒置灰。')
    
    def _on_connection_changed(self, source, connected: bool):
        """连接状态变化回调（在socket工作线程中调用）"""
        # 只发射信号，不直接操作UI
        self.connection_changed_signal.emit(source, connected)
    
    @pyqtSlot(object, bool)
    def _handle_connection_changed(self, source, connected: bool):
        """处理连接状态变化（在主线程中执行）"""
        try:
            if source is not self.communication:
                return
            self.heartbeat_light.set_connected(connected)  # 呼吸灯随连接状态亮/灰
            if connected:
                self._finish_fish_connection(source.fish_ip, source.port)
            else:
                # 连接断开，重置UI状态
                self.communication = None
                if self.axis_coordinator is not None:
                    self.axis_coordinator.set_connected(False)
                self._set_control_armed(False, send_stop=False)
                self._fish_connection_state = "disconnected"
                self.data_timer.stop()
                self.telemetry_timer.stop()
                self._last_telemetry = None
                self.telemetry_label.setText('控制板: --')
                self.system_status_widget.set_connected(False)
                self.connection_start_time = None
                if self.variant == "dual":
                    self.video_widget.set_fish_connection_available(False)
                    self.depth_panel.set_parent_connection_available(False)
                self.connection_status_label.setText("连接断开")
                self.restart.refresh()
                self.status_bar.showMessage("连接已断开")
                self._apply_main_ui_state()
                reason = getattr(source, 'failure_reason', '')
                self._log_message("机器鱼连接已断开" + (f'：{reason}' if reason else ''))
        except Exception as e:
            print(f"处理连接状态变化异常: {e}")
    
    def _send_stop_command(self):
        """发送停止命令，确保机器鱼停止运动"""
        if self.axis_coordinator is not None:
            coordinator = self.axis_coordinator
            was_active = coordinator.heading_enabled or coordinator.depth_enabled
            self._force_safe_neutral = True
            self._depth_handover_session = None
            try:
                coordinator.stop_all(send=True, neutral=True)
                if not was_active:
                    coordinator._publish(force=True)
            finally:
                self._force_safe_neutral = False
            return
        if self.communication and self.communication.connected:
            stop_offset = 0.0
            if (self.current_controller is not None and
                    hasattr(self.current_controller, "get_base_bias")):
                stop_offset = self.current_controller.get_base_bias()
            stop_cmd = ControlCommand()
            stop_cmd.tail_frequency = 0.0
            stop_cmd.tail_amplitude = 0.0
            stop_cmd.tail_offset = stop_offset
            stop_cmd.pec_angle = 1500
            stop_cmd.timestamp = time.time()
            self.communication.send_control_command(stop_cmd)
            disarm = getattr(self.communication, 'send_control_stop', None)
            if callable(disarm):
                disarm()
            self._log_message("已发送停止命令")

    def _on_enable_control_toggled(self, checked: bool):
        """启用控制开关切换"""
        if not self._set_control_armed(checked, send_stop=True):
            return
        if self.axis_coordinator is not None:
            message = (f'航向控制已启动（{self.controller_combo.currentText()}）' if self._control_armed else
                       '航向控制已停止（深度控制仍运行）' if self.axis_coordinator.depth_enabled else '航向控制已停止')
            self._log_message(message)
            self.status_bar.showMessage(message)
            return
        if self._control_armed:
            self._log_message(
                f"控制已启用，{self._current_controller_name}控制器生效")
            self.status_bar.showMessage("控制已启用")
        else:
            self._log_message("控制已禁用")
            self.status_bar.showMessage("控制已禁用")

    def _on_control_command(self, command: ControlCommand):
        """处理控制命令"""
        if self.axis_coordinator is not None:
            return  # dual commands must enter through the source-tagged coordinator only.
        # 安全开关：未勾选"启用控制"时不发送任何控制命令
        if not self._control_armed:
            return
        if (self._fish_connection_state == "connected" and
                self.communication and self.communication.connected):
            try:
                # 添加胸鳍角度到命令
                if hasattr(self.current_controller, '_pec_angle'):
                    command.pec_angle = self.current_controller._pec_angle
                else:
                    command.pec_angle = 1500  # 默认值
                
                success = self.communication.send_control_command(command)
                if not success:
                    self._log_message("控制命令发送失败")
            except Exception as e:
                self._log_message(f"控制命令发送异常: {e}")
    
    def _on_controller_status_changed(self, message: str):
        """控制器状态改变事件"""
        self._log_message(message)
        if '保存失败' in message or '参数错误' in message:
            self.status_bar.showMessage(message, 3000)

    def _on_parameters_saved(self, title, changes):
        """成功提示独立于变更明细，重复保存不刷系统信息。"""
        self.status_bar.showMessage(f'{title}参数已保存' + ('' if changes else '（无变化）'), 3000)
        if changes:
            self._log_message(f'{title}：{changes}')

    def _save_current_parameters(self):
        """只触发当前已启用的参数区，不启动控制、实验或胸鳍设定。"""
        focus = self.focusWidget()
        if self.axis_coordinator and focus and self.tail_trim.owns(focus):
            self.status_bar.showMessage('请点击对应行的“设定”以调整并保存该关节', 3000)
            return
        heading = self.current_controller
        experiment = getattr(heading, '_experiment_group', None)
        if experiment and focus and experiment.isAncestorOf(focus) and experiment.isEnabled():
            if isinstance(focus, QAbstractSpinBox):
                # interpretText 可能触发实验自动保存，避免再保存一次。
                old = focus.value()
                focus.interpretText()
                if focus.value() != old:
                    return
            heading._save_experiment_inputs()
            return

        candidates = [(self.controller_widget_container, getattr(heading, '_apply_button', None))]
        if self.axis_coordinator:
            candidates.append((self.depth_widget_container, self.axis_coordinator.depth._apply_pid_button))
        enabled = [(area, button) for area, button in candidates if button and button.isEnabled()]
        if not enabled:
            self.status_bar.showMessage('当前没有可保存的控制参数', 3000)
            return
        if len(enabled) > 1:
            enabled = [(area, button) for area, button in enabled if focus and area.isAncestorOf(focus)]
            if not enabled:
                self.status_bar.showMessage('请先选择航向或深度参数输入框，再按 Ctrl+S', 3000)
                return
        area, button = enabled[0]
        if isinstance(focus, QAbstractSpinBox) and area.isAncestorOf(focus):
            focus.interpretText()
        button.click()

    def _on_xbox_emergency_stop(self, message: str):
        """接收 Xbox 紧急停止/断连事件，并锁定为未启用状态。"""
        if self._current_controller_name != "xbox":
            return
        if self.axis_coordinator is not None:
            if not (self.axis_coordinator.heading_enabled or self.axis_coordinator.depth_enabled):
                return
            emergency = getattr(self.communication, 'send_emergency_stop', None)
            if callable(emergency) and not emergency():
                self._log_message('紧停标记发送失败，不能确认 Pico 已收到；请勿依赖软件紧停')
            self.axis_coordinator.emergency_stop()
            self._log_message(message)
            self.status_bar.showMessage(message)
            return
        if not self._control_armed:
            return
        # Xbox 控制器先发送保持当前胸鳍位置的零摆幅帧，再请求主界面撤销发送权；
        # 此处禁止再次发送通用回中帧，避免紧急停止时胸鳍突然跳回中位。
        self._set_control_armed(False, send_stop=False)
        self._log_message(message)
        self.status_bar.showMessage(message)
    
    def _on_plot_toggled(self, enabled: bool):
        """绘图开关切换事件"""
        self.visualization_widget.set_plot_enabled(enabled)
        status = "开启" if enabled else "暂停"
        self._log_message(f"绘图状态已{status}")
    
    def _on_plot_cleared(self):
        """清空绘图数据事件"""
        self.visualization_widget.clear_data()
        self._log_message("绘图数据已清空")
    
    def _save_video_snapshot(self):
        """保存视频快照"""
        try:
            widget = self.video_widget if self.variant == "dual" \
                else self._active_legacy_video_widget()
            filename = widget.save_snapshot() \
                if hasattr(widget, "save_snapshot") else None
            if filename:
                self._log_message(f"视频快照已保存: {filename}")
                QMessageBox.information(self, "快照保存", f"快照已保存到: {filename}")
            else:
                self._log_message("保存快照失败: 没有可用的视频帧")
                QMessageBox.warning(self, "保存失败", "没有可用的视频帧")
        except Exception as e:
            self._log_message(f"保存快照异常: {e}")
            QMessageBox.critical(self, "保存错误", f"保存快照失败: {e}")
    
    def _log_message(self, message: str):
        """记录消息"""
        import datetime
        now = datetime.datetime.now()
        formatted_message = f"[{now:%H:%M:%S}] {message}"
        self.info_text.append(formatted_message)
        print(formatted_message)  # 同时输出到控制台
        try:
            if self._system_log is None:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                self._system_log = _SystemLog(LOG_DIR / f'groundstation_{self.variant}.log',
                                              maxBytes=2 * 1024 * 1024, backupCount=5, encoding='utf-8')
            self._system_log.emit(logging.LogRecord('groundstation', logging.INFO, __file__, 0,
                                  f'{now:%Y-%m-%d} {formatted_message}', (), None))
            self._log_failed = False
        except (OSError, UnicodeError) as exc:
            if not self._log_failed:
                self.info_text.append(f'系统日志写入失败：{exc}')
                self._log_failed = True
    
    def _show_about(self):
        """显示关于对话框"""
        QMessageBox.about(self, "关于", 
                         "机器鱼控制系统\n"
                         "Fish Robot Control System\n\n"
                         "版本: 1.0\n"
                         "作者: 开发团队")
    
    def eventFilter(self, watched, event):
        """控制区数字框和下拉框不吞运动键；自由文本、快捷键和弹出菜单不接管。"""
        if (event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and self._control_armed
                and isinstance(self.current_controller, KeyboardController)
                and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
                and QApplication.activePopupWidget() is None
                and event.key() in (Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_Q, Qt.Key_E, Qt.Key_Space)):
            if event.type() == QEvent.KeyPress:
                self.keyPressEvent(event)
            else:
                self.keyReleaseEvent(event)
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _normalize_key(self, event) -> str:
        """按键事件转控制键名
        方向键保留大小写: 小写w/a/d=慢速, 大写W/A/D(Shift或大写锁)=快速;
        其余键统一转大写; 无文本键(Space/方向键)用键值映射
        """
        if event.key() == Qt.Key_Space:
            return "Space"
        if event.key() == Qt.Key_S and event.modifiers() & Qt.ControlModifier:
            return ''
        raw = event.text()
        if not raw:
            key_map = {
                Qt.Key_Space: "Space",
                Qt.Key_Up: "Up",
                Qt.Key_Down: "Down",
                Qt.Key_Left: "Left",
                Qt.Key_Right: "Right"
            }
            return key_map.get(event.key(), "")
        upper = raw.upper()
        if upper in ("W", "A", "D"):
            return raw if raw.islower() else upper
        return upper

    def keyPressEvent(self, event):
        """键盘按下事件"""
        if (self._control_armed and
                isinstance(self.current_controller, KeyboardController)):
            key_text = self._normalize_key(event)

            if key_text:
                # 更新控制器
                if (self._direct and not event.isAutoRepeat() and
                        key_text in ('w','a','d','W','A','D','S','Space','Q','E')):
                    self._log_message(f'键盘输入 {key_text}，控制桥最近发布计数 {self._direct.count}')
                self.current_controller.handle_key_press(key_text)
                # 更新按键状态显示(状态面板统一用大写键名)
                self.keyboard_status_widget.update_key_state(key_text.upper(), True)
                self._pressed_keys.add(key_text.upper())
                self.key_status_label.setText('当前按键：' + '、'.join(sorted(self._pressed_keys)))
                # 处理特殊功能键
                self.keyboard_status_widget.handle_special_keys(key_text.upper(), True)

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        """键盘释放事件"""
        if (self._control_armed and
                isinstance(self.current_controller, KeyboardController)):
            key_text = self._normalize_key(event)

            if key_text:
                # 更新控制器
                self.current_controller.handle_key_release(key_text)
                # 更新按键状态显示
                self.keyboard_status_widget.update_key_state(key_text.upper(), False)
                if not event.isAutoRepeat():
                    self._pressed_keys.discard(key_text.upper())
                    self.key_status_label.setText('当前按键：' + ('、'.join(sorted(self._pressed_keys)) or '无'))

        super().keyReleaseEvent(event)
    
    def closeEvent(self, event):
        """窗口关闭事件"""
        if self.restart.busy:
            event.ignore()
            self.restart.dialog.show()
            return
        self._save_splitter_sizes()
        if hasattr(self, 'top_camera_widget'):
            self.top_camera_widget.shutdown()
        self.system_status_widget.status_timer.stop()
        self._stop_all_controls(send_stop=True)
        # 停用控制器
        if self.current_controller and self.current_controller.active:
            self.current_controller.deactivate()

        # 停止图像增强页的 Mock 与后台增强线程
        if hasattr(self, 'enhancement_widget'):
            self.enhancement_widget.shutdown()

        # 断开连接
        if self._fish_connection_state in ("connecting", "connected"):
            self._disconnect_from_fish()
        if isinstance(self.video_widget, StereoFishCameraWidget):
            self.video_widget.shutdown()
        elif self.restart.relaunch is not None:
            # 单关节两个视频页持有独立线程；先释放设备再让新进程枚举相机。
            self.video_widget.close()
        if self.variant == 'dual':
            self.controllers['xbox']._poll_timer.stop()
            self.controllers['xbox']._stop_vibration()
        
        if self._system_log is not None:
            self._system_log.close()
            self._system_log = None
            
        event.accept()
