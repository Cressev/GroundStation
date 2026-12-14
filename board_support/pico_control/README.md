# 双关节控制桥配套镜像

| 文件 | 用途 |
|---|---|
| `gs_bridge_node.py` | 控制桥同版镜像，state附带网络缓存，按连接投递反馈；只读请求不代替控制端心跳 |
| `feedback_sender.py` | 每连接一个写线程；周期包同类只保留最新，定向回执有序，超32条或写超时关闭该连接 |
| `network_status.py` | 与单关节scripts/network_status.py完全相同，约1Hz、iw link超时400ms，无扫描或网络改写 |

工作区根目录没有Git，本镜像用于让板端改动随GroundStation原分支提交回溯。不是完整ROS包，依赖原gs_bridge.depth_control、ROS2和fish_interfaces，不可直接python启动。

2026-12-14 双目鱼2：已备份到板上 /root/imu_async_20261214_1209/backup，部署三份源码，保留原depth_control.py与launch。该机从 /root/catkin_ws/src/gs_bridge 直接导入，必须停止控制并保存数据后再重启服务或下次正常开机生效。不要覆盖其他板上未知版本。

只读验收：已有IMU驱动运行时，将本仓库ref下的feedback_probe.launch.py和verify_pico_feedback.py放入板上同一目录。双目鱼2已放在下列目录，SSH进入后依次运行：

```bash
cd /root/imu_async_20261214_1209
source /opt/ros/humble/setup.bash
source /root/catkin_ws/install/setup.bash
export PYTHONPATH=/root/catkin_ws/src/gs_bridge:$PYTHONPATH
ros2 launch /root/imu_async_20261214_1209/feedback_probe.launch.py
```

预期12秒后输出FEEDBACK_RESULT，closed为[true,true,false]，正常端约20Hz，最长间隔小于0.2秒。仅本机TCP，复用真实IMU订阅与生产回传方法，不创建运动发布者、不接管9999。不是正式客户端经Wi-Fi的端到端验收。

旧服务不提供network字段时，电脑显示状态未提供，不影响原控制。
