# 全局标定和录像

Windows 桌面地面站从当前目录加载采集模块。地面站中打开“全局标定和录像”，也可以单独运行本目录下的「启动采集界面.bat」。

## 首次配置

已有独立采集环境的电脑可以继续使用本机的运行环境、标定依赖和设备配置。仓库只包含采集源码和配置示例。请勿覆盖已有的 camera_config.json。

在新电脑上，先将 64 位 Python 3.11 安装到本目录的「运行环境」，包含 Tcl/Tk。将 32 位 Python 3.11 嵌入式发行包解压至「程序\_python32」。在本目录打开 PowerShell，运行以下命令。

~~~powershell
if (!(Test-Path -LiteralPath '.\程序\camera_config.json')) {
    Copy-Item -LiteralPath '.\程序\camera_config.example.json' -Destination '.\程序\camera_config.json'
}
New-Item -ItemType Directory -Force -Path '.\录像','.\标定结果'
& '.\运行环境\python.exe' -m pip install Pillow==12.1.1
& '.\运行环境\python.exe' -m pip install --target '.\标定依赖' numpy==2.2.6 opencv-python==4.14.0.94
& '.\运行环境\python.exe' -m pip install --target '.\程序\_deps' imageio-ffmpeg==0.7.0
& '.\运行环境\python.exe' -m pip install --target '.\程序\_daheng_av' av==15.1.0
& '.\运行环境\python.exe' -m pip install --target '.\程序\_ui_deps32' --platform win32 --python-version 3.11 --only-binary=:all: --no-deps pywin32==312 pywinauto==0.6.9 comtypes==1.4.17 six==1.17.0
~~~

将「程序\_python32\python311._pth」设为以下内容，让 32 位录像程序能加载相机模块。

~~~text
python311.zip
.
..
..\_ui_deps32
..\_ui_deps32\win32
..\_ui_deps32\win32\lib
..\_ui_deps32\pythonwin
..\_ui_deps32\pywin32_system32
import site
~~~

## 设备

- 大恒相机需要安装 Galaxy SDK 和 Python 示例 gxipy。使用前在 Galaxy Viewer 中关闭设备，设为连续采集、关闭触发。点“刷新相机”后选择设备，按现场光照设置曝光、增益和白平衡，应用后按序列号保存在本机。源码中的 DEMO_CAMERA_1、DEMO_CAMERA_2 为示例编号。
- 全局相机按 LRCP 0G05B10 检测，采用 2592 × 1944 MJPG。大恒只做内参标定，全局相机支持内外参标定。
- Cube4 依赖 MotionBLITZ。录制前请核对相机参数、录制时长及剩余空间。多路采用软件联动，不保证曝光同步。
- 默认目录为「录像」和「标定结果」。本机设备配置、运行库和实验数据均不纳入版本管理。
