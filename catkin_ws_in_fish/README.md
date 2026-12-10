# 鱼上ROS1服务母本

| 目录/文件 | 用途 |
|---|---|
| `fish_control/` | 旧单尾平台服务器与launch片段；依赖原始完整fish_control工程及自定义消息包，不能盲目覆盖新板 |
| `single_fish_server/` | 单关节拉线鱼服务，9998相机、IMU及9999状态/Fish_board二进制UART控制；默认未arm不写串口，不运行旧双关节ASCII驱动，详见其README |
| `部署说明.md` | 原单尾平台部署及本次新板部署入口 |

本次新板已有的fishproject0303是另一种控制话题/串口工程，不能把相机/网络验收当成运动控制验收。完整逐文件说明见各项目README。
