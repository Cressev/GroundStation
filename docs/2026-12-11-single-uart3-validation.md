# 单关节拉线鱼UART3接线对齐验证

- 时间：2026-12-11 00:25—00:31（电脑北京时间）。
- 对象：orangepi@10.213.149.196，Wi-Fi MAC40:d9:5a:fd:20:34，boot_id=15a80744-95bf-40a3-aa6a-dc69c26e3c52。
- 结论：实物橙线在物理19脚UART3_TX，但旧服务选ttyS1，存在端口错配。已改ttyS3并部署；ROS参数与电脑TCP均读回新端口。未发控制帧，不能宣称机械动作已修复。

## 接线及修改

| 通路 | 核对结果 |
|---|---|
| Orange Pi橙线 | 物理19脚GPIO1_C1、UART3_TX_M0，对应ttyS3；不是UART1物理5脚 |
| STM32橙线 | PA10 USART1_RX，符合Fish_board |
| STM32黄线 | PB3 TIM2_CH2，符合Fish_board尾鳍输出 |
| 绿色共地 | 接头遮挡，照片不能证明电气导通；Orange Pi、STM32及舵机电源负极必须共地 |

参考[Orange Pi 5B厂家手册印刷第154页](https://scripts.ixi.cat/GUIDES/ORANGE-PI/Doku/OrangePi_5B_RK3588S_User%20Manual_v1.0.pdf#page=161)。放大图和厂家PDF在工作区tmp/wiring_photo_inspection_20261211/，未修改用户原图。

只修改single_fish_server/launch/groundstation.launch与scripts/single_status_server.py的默认端口，同步说明和测试。不改STM32源码/闪存、原fishproject0303、115200/8N1、二进制协议、引脚复用、网络及开机cron。

## 备份与一致性

改前五个部署文件板端与本地按归一化行尾比较一致，无未知手工差异。本地备份tmp/single_uart3_20261211_0025/backup/；板端备份/home/orangepi/groundstation_backup_uart3_20261211_0025/single_fish_server/。上传后五文件SHA256与本地逐个一致。

| 部署文件 | SHA256 |
|---|---|
| launch/groundstation.launch | fcb660c2e798ec22236495ac7cfec9a036c9fb02f3bca95b6cc80d21bc1c153b |
| scripts/single_status_server.py | 5e6fa54dba5354a5164f8c517b281b7a6bb0ceb9db5ec453450d8b3d9d44b603 |

## 实测证据

1. 新增默认端口一致性测试，旧版本按预期失败（ttyS1不等于ttyS3）；修复后状态、协议、UI相关回归共47项通过。
2. 使用agentscope Python；其无pytest，测试进程临时从既有qt5 site-packages加载测试依赖并禁用插件自动加载，未安装/修改全局环境。
3. 板端AST语法及模块/类/函数docstring检查通过。
4. 使用现有SerialTransport仅open真实ttyS3、读termios、close：115200、8N1、无流控；没有调用write。
5. 核对9999无连接控制客户端，仅TERM本组supervisor12013；确认旧组退出，经原start_server.sh后台恢复，未重启整板。
6. 新supervisor22473、roslaunch22514、状态节点22542；ROS参数/single_status_server/serial_port为/dev/ttyS3，原@reboot入口保持。
7. 板内与电脑WLAN源10.213.149.126分别只读9999：serial_port=/dev/ttyS3、control_available=true、control_error为空、control_armed=false、serial_open=false、command_sequence=0、uart_frames_written=0。未arm、未发送控制帧。
8. 日志仍提示相机/dev/video0和IMU串口设备不存在，imu_available=false；这是独立问题，未扩展修改传感器配置。

服务重启日志副本：tmp/single_uart3_20261211_0025/server_after_restart.log。保留原始证据与备份，不按tmp目录名清理。

## 操作与验收边界

地面站选择单尾单目鱼，连接10.213.149.196:9999，重新启用键盘控制后以小幅参数检查动作；首次启用胸鳍可能回1500中位，预留空间。此次仅板端默认串口变化，地面站无需重装或重编译。

真实STM32收包、PWM变化、机械动作和共地连续性仍未验收。若仍不动，下一步测PA10串口与PB3 PWM，不能把UART打开成功当作STM32反馈。

恢复时先停控/断开客户端，再只停止本组supervisor，恢复板端备份文件后运行原start_server.sh。旧备份是ttyS1配置，不符合当前照片中的UART3接法，不建议正常使用时回退。
