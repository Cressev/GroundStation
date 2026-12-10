# 单目安全服务启动文件

`groundstation.launch`：启动`single_status_server.py`（9999只读连接）及`single_camera_stream.py`（9998相机），默认enable_imu=true包含`imu.launch`。采集1280×960@30，预览640×480@15，参数直接在launch修改。不启动旧`overall.launch`或舵机。用包内`ref/start_server.sh`启动，见[包说明](../README.md)。

`imu.launch`：只启动原hipnuc_imu包的serial_hipnuc_msg（节点/single_imu），port默认/dev/ttyACM0，baud默认115200；驱动读取全局imu_serial/baud_rate/imu_topic_costom/frame_id_costom。明确复合话题/imu_0x91_package，避免旧默认/imu_package_hipnuc无人订阅。进程带flock串口锁，失败3秒重启。原传感器包必须已构建且由包装脚本source devel环境；不需要复制或重编译原串口驱动。
