# 全局标定和录像 · Windows 64 位便携版

## 换电脑使用

1. 从 GitHub 选择本分支的 **Code → Download ZIP**，把压缩包完整解压到当前用户可以写入的目录，例如 `C:\Fish`。也可以只复制完整的「相机采集」文件夹。
2. 双击本目录的 **启动采集界面.bat**。无需联网下载依赖，也无需另装 Python 或 Conda。启动前请勿单独移动 BAT 或把它留在 ZIP 里运行。
3. 首次运行会从示例创建「程序\camera_config.json」以及「录像」「标定结果」目录。已有配置会保留。换电脑后如果配置中的旧路径不存在，请在界面重新选择录像文件夹。
4. 接好相机，点「刷新相机」。请先短录并检查画面、实际帧率和保存位置，再开始实验。

如果已配置好主地面站，也可以从「全局标定和录像」进入。该页面与 BAT 共用本目录的相机运行库和配置。便携环境只覆盖相机采集，主地面站的 PyQt5 等依赖按仓库根目录说明配置。请勿同时打开两处预览占用同一台相机。

## 硬件软件

- 使用大恒相机时，请在目标机安装 Galaxy SDK、对应驱动和 Python 示例 gxipy。安装到厂商默认位置后，先用 Galaxy Viewer 确认能出图，设置连续采集并关闭触发，再关闭设备释放占用。未安装 SDK 时仍可打开采集窗口和使用其他相机。
- 大恒标定支持内参。地面站页面可按序列号保存曝光、增益与白平衡。DEMO_CAMERA_1、DEMO_CAMERA_2 为示例编号。
- 全局相机按 LRCP 0G05B10 检测，使用 2592 × 1944 MJPG，支持内外参标定。
- 高速 Cube4 依赖原厂 MotionBLITZ 及对应驱动。多路录像采用软件联动，不保证硬件曝光同步。

## 随包组件

| 目录 | 用途 |
| --- | --- |
| 运行环境 | CPython 3.11 x64、Tcl/Tk、Pillow |
| 标定依赖 | NumPy、OpenCV |
| 程序\_python32、程序\_ui_deps32 | 32 位 CPython、pywinauto、pywin32、comtypes、six |
| 程序\_deps | imageio-ffmpeg 和 FFmpeg 7.1 可执行文件 |
| 程序\_daheng_av | PyAV 15.1 和视频编解码依赖 |

保留各组件随附的许可证。FFmpeg 可执行文件来自 [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) 的 Windows 发行包，使用 [Gyan](https://www.gyan.dev/ffmpeg/builds/) 7.1 essentials 构建。参阅 [FFmpeg 7.1 源码](https://github.com/FFmpeg/FFmpeg/tree/n7.1)、[PyAV 源码及构建说明](https://github.com/PyAV-Org/PyAV/tree/v15.1.0) 和随附的 [GPL v3](GPL-3.0.txt)。

## 自检和维护

在本目录打开命令提示符，运行 `启动采集界面.bat --self-test`。显示“界面初始化成功”表示可以加载界面，此操作不会打开设备。如果文件被移走，请重新完整解压。以下内容仅供需要手动重建运行环境的维护者参考。


手动重建请在空目录中进行，保留原有的 camera_config.json。

手动重建时，先将 64 位 Python 3.11 安装到本目录的「运行环境」，包含 Tcl/Tk。将 32 位 Python 3.11 嵌入式发行包解压至「程序\_python32」。在本目录打开 PowerShell，运行以下命令。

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
