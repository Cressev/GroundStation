# 单目鱼安全服务包

## 2026-12-12 无线信号状态

2026-12-12 01:49执行权限修复：状态节点文件曾为664，导致重启后roslaunch无法启动、9999未监听。现在ref/start_server.sh取得单实例锁后、启动ROS前，明确对single_status_server.py和single_camera_stream.py设置所有者执行位；失败即退出。Git也记录这两个节点为可执行。复制/上传仍须检查权限，不能只验证已有进程在线。通过原入口重启服务，不改节点源码/协议/UART/cron，不发送控制帧；不等于整板冷启动或机械动作验收。

新增`scripts/network_status.py`，后台按实际TCP本地IP识别接口，约每秒查询iw link或/proc/net/wireless；状态线程只读缓存。node的state新增network（kind/interface/rssi_dbm/age_s）；CMakeLists增加辅助模块安装。没有扫描、重连、ping、控制指令或UART改动。

板上原源码与本地修改前版本一致，备份到`~/groundstation_data/network_backup_20261212_0008/`后更新node与辅助模块。独立采样实测-48/-47dBm；原PID1931与用户连接仍在，**未重启服务，新字段待停止控制后的安全重启或下次开机才生效**。不要重复启动或强停现有控制。

## 当前版本：单关节控制已接通（2026-12-10 23:57）

**不再仅只读。以[CONTROL.md](CONTROL.md)为最新使用/安全说明，下面早期只读部署记录仅保留作历史参考。** 现在ROS服务直接调用新增single_control.py，向/dev/ttyS3@115200发Fish_board的AA/BB/CC/DD…FF六字节帧，不启动不匹配的旧ASCII驱动，不改原fishproject0303或STM32。默认未arm不打开控制UART、不写PWM；勾选启用控制后会发初始停止和胸鳍1500。必须重开电脑UI加载新的单目arm/stop逻辑，EXE不用重编译。

2026-12-11接线对齐：橙线为Orange Pi物理19脚UART3_TX→STM32 PA10，尾鳍黄色信号线为PB3；默认端口从ttyS1修正为ttyS3，launch与节点回退一致。波特率、二进制协议和开机入口不变；绿色地线仍需确认共地，端口配置正确不等同机械动作验收。

新增/变化文件：scripts/single_control.py（协议、限幅、独占UART、会话/心跳安全）；single_status_server.py（TCP直接调用该适配并回传软件状态）；groundstation.launch（serial_port/server_port/bind_host/enable_control/enable_camera参数）；CMakeLists.txt（安装辅助模块）；package.xml（描述）；ref/start_server.sh（说明）；CONTROL.md（最新流程）。其余相机/IMU启动文件、supervisor、自启脚本保持原功能，逐项历史清单见下。

95项回归、真实UI至Orange Pi PTY虚拟串口、原Fish_board CMD_Handle解析通过；74完整帧/444字节。正式服务已部署且空闲状态UART写入0。**没有验证真实STM32接收、PWM或机械动作，也没有重新烧录固件。** 当前相机/IMU设备未枚举，保留驱动重试，不把它们称为本轮可用。

## 以下为早期部署历史（只读限制已由上节替代）

适用本次拉线单目鱼 Orange Pi 5，Wi-Fi MAC `40:d9:5a:fd:20:34`。**不是双目鱼 Pico，也不是旧实验用的另一块 Orange Pi。**

本包提供单目页面相机预览、原有机上录像协议，以及9999只读状态连接；23:12起已加入HIPNUC IMU驱动。**不提供舵机控制**：这块板原 `fishproject0303` 是双关节 ASCII 串口工程，尚未核对单尾实体固件。所有运动、解锁、停止请求均返回明确拒绝，不建立执行器发布器、不打开运动控制串口。IMU传感器串口/dev/ttyACM0会被驱动打开；不要因为地面站显示“已连接”就认为运动控制已验证。

## 文件清单

| 文件 | 用途 |
|---|---|
| `.gitattributes` | Linux执行脚本与ROS文件固定LF换行，避免Windows克隆后变CRLF |
| `package.xml` | ROS1包信息，依赖rospy、roslaunch、系统OpenCV及已有hipnuc_imu包 |
| `CMakeLists.txt` | 可选catkin安装规则；本次直接从源码ROS_PACKAGE_PATH运行 |
| `scripts/single_status_server.py` | 9999换行JSON状态，约20—21Hz独立推送；HIPNUC复合消息只取有效0x91角度转弧度、拒绝控制，无读数不填零 |
| `scripts/network_status.py` | 后台约1Hz只读网络信号，按TCP实际接口区分有线/无线，非阻塞缓存与单调采样年龄 |
| `scripts/single_camera_stream.py` | 包装相邻`fish_control/scripts/camera_stream_server.py`，沿用9998协议；明确选择V4L2并检查尺寸/首帧，避免本板默认GStreamer误报就绪 |
| `launch/groundstation.launch` | 启动相机/状态，并默认包含仅IMU驱动；enable_imu可关闭，不启动舵机 |
| `launch/imu.launch` | 复用原hipnuc_imu/serial_hipnuc_msg，/dev/ttyACM0@115200，明确发布/imu_0x91_package；flock防止两个驱动抢串口 |
| `ref/start_server.sh` | ROS环境、单实例锁、两个ROS节点执行位修复和独立日志目录；启动supervisor |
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

## IMU修复与使用

23:12通过现有开机入口重启服务，单独IMU驱动自动启动；没有运行含舵机的旧overall.launch。旧驱动默认话题/imu_package_hipnuc与桥不一致，现由imu.launch明确改为/imu_0x91_package。已有fishproject0303源码未改。

地面站IP不变，旧连接因服务重启断开后重新点“连接”。无需重新编译EXE或重新安装地面站；现有SocketCommunication已能解析姿态。ROS实测约100Hz，TCP约21Hz，15秒317条新鲜姿态，独立原生UI曲线非零。角度在TCP/画布中为弧度，不要当作度。深度/UWB及运动控制仍未验收。

查看驱动：`rostopic info /imu_0x91_package`应有/single_imu发布和/single_status_server订阅；`rostopic hz /imu_0x91_package`约100Hz。需要停用IMU时，在groundstation.launch把enable_imu默认值改false，再重启本服务。只停止/恢复本组PID，不全局pkill ROS。本轮验证的是同一开机入口的服务重启，未再次整板重启。

恢复：删除crontab中本服务标记行即可取消下次启动；只停止`run_service.py`对应PID（TERM会转发退出），不要全局pkill ros。原`~/fishproject0303`未更改，备份位置与实测结果见项目测试报告。
