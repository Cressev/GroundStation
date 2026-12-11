# 单目安全服务启动文件

当前控制版优先：groundstation.launch默认enable_control=true、serial_port=/dev/ttyS3、server_port=9999、bind_host=0.0.0.0、enable_camera=true、enable_imu=true。2026-12-11按实际橙线物理19脚UART3_TX→STM32 PA10修正端口，115200/8N1不变。single_status_server通过single_control.py直写Fish_board二进制UART，显式arm后才开串口，启动不写；不运行旧ASCII驱动。只读回退enable_control=false。详见[CONTROL.md](../CONTROL.md)。以下两段为最初只读阶段说明，IMU/相机行为仍保持，关于“只读/不启动控制”限制已被此处替代。

`groundstation.launch`：启动`single_status_server.py`（9999只读连接）及`single_camera_stream.py`（9998相机），默认enable_imu=true包含`imu.launch`。采集1280×960@30，预览640×480@15，参数直接在launch修改。不启动旧`overall.launch`或舵机。用包内`ref/start_server.sh`启动，见[包说明](../README.md)。

`imu.launch`：只启动原hipnuc_imu包的serial_hipnuc_msg（节点/single_imu），port默认/dev/ttyACM0，baud默认115200；驱动读取全局imu_serial/baud_rate/imu_topic_costom/frame_id_costom。明确复合话题/imu_0x91_package，避免旧默认/imu_package_hipnuc无人订阅。进程带flock串口锁，失败3秒重启。原传感器包必须已构建且由包装脚本source devel环境；不需要复制或重编译原串口驱动。

2026-12-12：从原ref/start_server.sh启动会在roslaunch前恢复两个Python节点的所有者执行位，防止源码复制丢失+x后9999缺失。绕过入口直接roslaunch时，仍须自行确认两个节点具有执行权限。启动不arm、不写运动UART。
