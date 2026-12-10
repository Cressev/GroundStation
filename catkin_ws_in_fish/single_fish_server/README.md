# 单目鱼安全服务包

适用本次拉线单目鱼 Orange Pi 5，Wi-Fi MAC `40:d9:5a:fd:20:34`。**不是双目鱼 Pico，也不是旧实验用的另一块 Orange Pi。**

本包提供单目页面相机预览、原有机上录像协议，以及9999只读状态连接。**不提供舵机控制**：这块板原 `fishproject0303` 是双关节 ASCII 串口工程，尚未核对单尾实体固件。所有运动、解锁、停止请求均返回明确拒绝，不建立任何执行器发布器、不打开串口。不要因为地面站显示“已连接”就认为运动控制已验证。

## 文件清单

| 文件 | 用途 |
|---|---|
| `.gitattributes` | Linux执行脚本与ROS文件固定LF换行，避免Windows克隆后变CRLF |
| `package.xml` | ROS1包信息，依赖rospy、roslaunch、系统OpenCV |
| `CMakeLists.txt` | 可选catkin安装规则；本次直接从源码ROS_PACKAGE_PATH运行 |
| `scripts/single_status_server.py` | 9999换行JSON状态、可选订阅已有HIPNUC话题、拒绝控制；无读数不填零 |
| `scripts/single_camera_stream.py` | 包装相邻`fish_control/scripts/camera_stream_server.py`，沿用9998协议；明确选择V4L2并检查尺寸/首帧，避免本板默认GStreamer误报就绪 |
| `launch/groundstation.launch` | 仅启动上述两节点，失败3秒后重启；不启动任何串口、传感器或舵机驱动 |
| `ref/start_server.sh` | ROS环境、单实例锁和独立日志目录；启动supervisor |
| `ref/run_service.py` | 调用roslaunch，进程组退出；主日志2MiB×4；每分钟清理本服务ROS日志，仅保留最近3个会话，单个log超过2MiB截断 |
| `ref/install_autostart.sh` | 幂等安装当前用户cron @reboot，保留其他条目 |
| `launch/README.md` | launch参数与安全边界 |

## 按步骤使用

1. 将整个本包放在板上`/home/orangepi/groundstation_server/single_fish_server/`，原相机文件放到相邻`fish_control/scripts/camera_stream_server.py`。保留相对目录关系。系统已有ROS Noetic和`python3-opencv`，无需pip替换。
2. 首次后台启动：

```bash
setsid nohup bash ~/groundstation_server/single_fish_server/ref/start_server.sh >/dev/null 2>&1 &
tail -n 25 ~/groundstation_data/logs/server.log
```

预期9999只读就绪、摄像头实际1280×960/MJPG/30 FPS；Wi-Fi预览640×480、目标15 FPS。**目标档位不是实测吞吐保证**。默认相机会打开但不自动录像。

3. 安装开机启动：

```bash
bash ~/groundstation_server/single_fish_server/ref/install_autostart.sh
crontab -l
```

预期仅一条带`# single-fish-groundstation`的`@reboot`。无需sudo，不使用.bashrc，不依赖SSH窗口。重启后自动调用ROS launch；重复启动不会抢占摄像头。

4. 地面站选择“单尾单目鱼（orangepi）”，填当前IP（本次10.213.149.196），控制端口9999、相机9998；连接机器鱼后连接相机。可以预览/电脑本地录像，**不要启动运动控制**。机上录像保留`REC_START/REC_STOP`，文件在`~/groundstation_data/onboard_camera_videos/`，用户视频不会自动清除。

5. 排查：`ss -lntp | grep -E '9998|9999'`，`tail -n 50 ~/groundstation_data/logs/server.log`。无传感器驱动运行时，IMU/深度/UWB不可用是实际状态，不是测到0。

恢复：删除crontab中本服务标记行即可取消下次启动；只停止`run_service.py`对应PID（TERM会转发退出），不要全局pkill ros。原`~/fishproject0303`未更改，备份位置与实测结果见项目测试报告。
