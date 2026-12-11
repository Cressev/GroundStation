# 拉线单目鱼9999服务执行权限修复

时间：2026-12-12 01:49—01:53，北京时间。目标orangepi@10.213.149.196，MAC40:d9:5a:fd:20:34，boot_id=0551f6c3-f882-4773-8731-68851a91f322。

## 结论与原因

9999主连接已恢复；9998相机保持可用，IMU实际反馈和无线信号均有效。原状态节点文件权限664，缺执行位，roslaunch开机不能启动；不是IP改变、Wi-Fi断线或串口接线引起的连接拒绝。00:08的备份也为664，不能单凭mtime归因于最新一次上传。原来运行中的Python进程不会因源文件失去执行位而退出，因此仅测旧进程在线遗漏了重启问题。

## 修改、备份与安全

- 仅修改ref/start_server.sh：取得单实例锁后、加载ROS前，对明确的single_status_server.py和single_camera_stream.py执行chmod u+x，失败由set -e停止。保留其他权限，不递归chmod，不修改辅助模块。
- 两个ROS节点Git执行位同步设为100755。状态/相机节点正文、协议、UART3@115200、STM32、cron和网络未改。
- 本地备份：工作区tmp/single_permission_fix_20261212_0149/backup/；板端备份：~/groundstation_data/permission_backup_20261212_0149/single_fish_server/。
- 两个节点和启动脚本板端/本地正文一致后才处理。板端README与本地已有差异，未盲目覆盖板端文档；最新说明保存在本地Git仓库。
- 新启动脚本SHA256：5d279b1228f4d2e9472fd985a6ac1632f68209f29f81fee0bee2712b1bbc89ea。状态节点正文SHA256修复前后均为6a9237e6cd749f235b81f588cb787b58496fb4ce087cea071c1a5fc6ca03391a。
- 核对9998/9999无客户端后，仅TERM本组supervisor1123，确认旧launch1608及相机1823退出，通过原cron使用的start_server.sh恢复；未整板重启或发送控制命令。

## 验证

| 项目 | 实测结果 |
|---|---|
| 新增启动权限回归 | 旧脚本按预期失败；修复后状态/控制/UI/网络共65项通过 |
| 隔离真实Bash验证 | 板上/tmp/single-permission-check-ztob4tgk/内两个假节点设664；运行真实入口的ROS加载前缀，两次都变764并具执行位；无ROS、UART或相机操作 |
| 正式启动 | 状态节点权限664→764；相机仍755。supervisor4266、launch4309、状态4338、相机4340，9999/9998均监听 |
| 电脑真实网络 | 绑定WLAN源10.213.149.126，从9999连续读30包JSON；均未arm、serial_open=false、uart_frames_written=0、serial_port=/dev/ttyS3，无control_error |
| 传感器与信号 | 末包imu_available=true，姿态sample_id1578、age约0.006秒；Wi-Fi wlan0=-48dBm，age约0.439秒 |
| 相机启动日志 | 采集读回1280×960@30，首帧成功；本轮未请求视频负载或录像，不将其视为长期视频吞吐测试 |
| 重复启动 | 返回Single fish server already running；四个服务PID保持，未产生第二组 |
| 重启边界 | boot_id未变，验证的是相同开机入口的服务重启和权限恢复，不是整板断电冷启动 |

测试使用agentscope Python，测试进程临时从既有qt5 site-packages加载pytest等依赖，未安装/修改全局环境。日志副本：工作区tmp/single_permission_fix_20261212_0149/server_after_fix.log；备份及证据保留，不能按tmp名称清理。

## 用户使用与复查

地面站选单尾单目鱼，主连接10.213.149.196:9999，相机9998。直接重新连接，不需重新烧录STM32或重装地面站。此修复默认不启用控制，机械动作仍需用户独立验收；深度/UWB当前不可用，不填假零。

### 复查目的：确认节点可执行及两服务监听（2026-12-12已通过）

```bash
stat -c '%a %n' ~/groundstation_server/single_fish_server/scripts/single_status_server.py
ss -lntp | grep -E ':9998|:9999'
```

预期状态脚本具有所有者执行位（本轮764），9999和9998均监听。正常启动入口仍是包内ref/start_server.sh；重复执行只提示已有实例，不抢占当前连接。
