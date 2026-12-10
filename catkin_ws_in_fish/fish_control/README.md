# 旧单尾ROS1服务片段

该目录不是完整catkin包，需与原平台fish_control及消息包合并，不能在任意Orange Pi上直接启动整机。

| 文件 | 用途 |
|---|---|
| `scripts/socket_server.py` | 9999旧传感器JSON及四个单尾舵机话题发布；强依赖HIPNUC、nlink_parser、WF5803_MSG |
| `scripts/camera_stream_server.py` | 9998长度+类型封包JPEG与REC_START/REC_STOP机上录像协议 |
| `scripts/start_camera.sh` | 旧平台相机启动脚本 |
| `launch/camera_stream.launch` | 原相机单节点启动 |
| `launch/groundstation_keyboard.launch` | 原Socket、相机和servo_control，包含硬件输出，禁止用于本次新板 |
| `launch/sensor_socket.launch` | 原全传感器、Socket、相机和舵机组合启动，硬件配置需匹配 |

2026-12-10仅复用原相机脚本，使用相邻single_fish_server独立包启动，不更改本目录旧脚本。
