# 单目鱼安全服务验收摘要

23:57后控制版本已交付：新增Fish_board二进制适配、UI显式arm/stop，95项回归和真实UI至Orange Pi虚拟UART/原C解析验证通过（74帧444字节）。正式服务默认静止、未arm不开控制串口。下文早期“只读/控制未交付”是历史状态，现以[CONTROL.md](../catkin_ws_in_fish/single_fish_server/CONTROL.md)为准；物理接收/PWM/机械动作仍未验收。原工程和固件没改。验证报告在工作区docs/test-reports/orangepi/single_control_20261210/report.md。

2026-12-10部署于wmd上的Orange Pi 5，MAC40:d9:5a:fd:20:34，当前SSH orangepi@10.213.149.196。**相机、IMU与只读状态通过，不是完整运动控制服务。**

23:12补充修复：主launch默认包含仅IMU的imu.launch，/dev/ttyACM0@115200→/imu_0x91_package，复用已有驱动且不改原源码。ROS约100Hz，真实TCP/UI 15秒317条新鲜姿态、约21Hz，曲线非零，只有30条ping、无执行器请求。测试截图/CSV在saved_data/single_imu_verification，完整报告位于工作区docs/test-reports/orangepi/single_imu_fix_20261210/report.md。本轮验证同一开机入口服务重启，未再次整板重启。下面是22:35初次部署的历史验收，原“未验证传感器”不代表本次IMU仍无数据。

- 9项离线测试通过：5种控制请求拒绝、无传感器不填零、IMU角度单位/过期、无执行器API、日志边界与目录守卫。
- 新包使用ROS Noetic launch启动相机9998及只读状态9999，用户cron @reboot，flock防重复；没有串口打开或执行器发布。
- 实际重启前后boot_id从1ffa473a-5514-4133-9f44-7742d39436d9变为9ef5186e-0ac7-4cdd-a32d-041b4a2bac73；重启后自动就绪，不靠SSH启动。
- 现有地面站SocketCommunication/CameraStreamClient真实接收4轮、每轮10秒，帧数119/120/117/119，640×480、约11.8—12.0FPS。未宣称达到目标15FPS。满分辨率采集协商1280×960@30，未单独测实际采集FPS。
- 默认GStreamer设置相机后失败且旧脚本误报0×0成功；仅新包装入口显式用V4L2并核验首帧，旧文件不覆盖。
- 原fishproject0303的32个源文件与部署前tar逐字节核对不变；本地/板端均留备份。
- 未验收：实体STM32协议、舵机动作、真实传感器、机上录像、长时间稳定性。旧板工程是双关节ASCII，不能直接对应单尾UI四话题。
- 客户端主动关闭时旧接收类可能输出WinError10038，4轮均正常退出和重连，本次未扩改UI。

本机完整报告及图像：工作区根docs/test-reports/orangepi/single_server_20261210/report.md；证据tmp/single_server_20261210_2220/。这些目录位于GroundStation Git仓库外，本地保留，不冒充已推送。此摘要、部署脚本及逐文件[使用说明](../catkin_ws_in_fish/single_fish_server/README.md)随GroundStation提交。
