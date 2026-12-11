# 双关节控制桥配套镜像

| 文件 | 用途 |
|---|---|
| `gs_bridge_node.py` | 工作区gs_bridge/gs_bridge/gs_bridge_node.py的完整同版镜像，state新增网络缓存，不改控制计算/心跳 |
| `network_status.py` | 与单关节scripts/network_status.py完全相同，约1Hz、iw link超时400ms，无扫描或网络改写 |

工作区根目录没有Git，本镜像用于让板端改动随GroundStation原分支提交回溯。不是完整ROS包，依赖原gs_bridge.depth_control、ROS2和fish_interfaces，不可直接python启动。

本轮Pico10.213.149.153无法SSH，未部署。恢复后先读取板上源码并与工作区母本比较，备份再合并用户修改；将同版node和network_status.py放入原gs_bridge包，colcon仅构建gs_bridge，停止控制后按原ros2 launch流程安全重启。不要覆盖未知板上版本，不改launch/cron/STM32，不在用户仍连接时擅自重启整鱼。

旧服务不提供network字段时，电脑显示状态未提供，不影响原控制。
