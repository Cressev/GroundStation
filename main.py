#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
机器鱼地面站控制系统主程序
Fish Robot Ground Station Control System

普通启动和本机重启都先选鱼型；重启只保留最大化状态，不恢复连接或运动。
"""

import sys
import os
from pathlib import Path
import subprocess
import stereo_runtime  # Select private contrib before any UI module imports cv2.
from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox
from PyQt5.QtCore import Qt

# 添加项目路径到系统路径
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from ui.fish_variant_dialog import FishVariantDialog
from ui.main_window import MainWindow


def relaunch(maximized):
    """使用同一解释器重新读取磁盘代码，不将控制参数或旧连接传给新实例。"""
    entry = Path(__file__).resolve()
    if not entry.is_file():
        raise FileNotFoundError(str(entry))
    command = [sys.executable, str(entry), '--restart-groundstation',
               'maximized' if maximized else 'normal']
    # 启动器隐藏控制台并接收输出，显式传递输出流，避免重开时弹出黑框。
    subprocess.Popen(command, cwd=str(entry.parent), stdin=subprocess.DEVNULL,
                     stdout=sys.stdout, stderr=sys.stderr,
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def main():
    """主函数：先选版本，再启动对应配置的主窗口。"""
    # 在创建QApplication之前设置高DPI属性
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)

    dialog = FishVariantDialog()
    if dialog.exec_() != QDialog.Accepted or not dialog.selected_variant:
        print("未选择机器鱼版本，退出")
        return

    # 创建主窗口（按变体加载不同视频页/通信默认值）
    main_window = MainWindow(variant=dialog.selected_variant)
    # 兼容上一个版本传入的鱼型参数，但不据此跳过选择页。
    if sys.argv[1:2] == ['--restart-groundstation'] and sys.argv[-1] == 'maximized':
        main_window.showMaximized()
    else:
        main_window.show()
    code = app.exec_()
    if code == 0 and main_window.restart.relaunch is not None:
        try:
            relaunch(main_window.restart.relaunch)
        except OSError as exc:
            QMessageBox.critical(None, '重启地面站失败', f'无法启动新进程：{exc}\n请手动重新打开地面站。')
    sys.exit(code)

if __name__ == '__main__':
    main()
