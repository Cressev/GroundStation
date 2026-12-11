# 鱼上ROS1服务母本

| 目录/文件 | 用途 |
|---|---|
| `fish_control/` | 旧单尾平台服务器与launch片段；依赖原始完整fish_control工程及自定义消息包，不能盲目覆盖新板 |
| `single_fish_server/` | 单关节拉线鱼服务，9998相机、IMU及9999状态/Fish_board二进制UART控制；默认未arm不写串口，不运行旧双关节ASCII驱动，详见其README |
| `部署说明.md` | 原单尾平台部署及本次新板部署入口 |

本次新板已有的fishproject0303是另一种控制话题/串口工程，不能把相机/网络验收当成运动控制验收。完整逐文件说明见各项目README。

2026-12-12执行权限修复：single_fish_server原启动入口会在roslaunch前恢复两个节点执行位；Git节点模式保存100755。已按原开机入口重启服务，9999、9998、IMU及RSSI反馈恢复，未发运动命令；不是整板冷启动验收。

2026-12-11：single_fish_server默认UART修正为/dev/ttyS3，匹配实际Orange Pi物理19脚UART3_TX→STM32 PA10；尾鳍输出PB3，保留115200/8N1及二进制协议。不改旧工程或固件，端口读回不代表机械动作验收。
