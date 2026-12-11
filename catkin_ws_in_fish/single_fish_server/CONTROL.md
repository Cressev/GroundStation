# 单关节拉线鱼当前控制说明

适用本次Orange Pi 5（wmd，MAC40:d9:5a:fd:20:34，当前orangepi@10.213.149.196）及src/Fish_board单关节固件。旧双关节ROS工程和STM32源码/闪存均未修改。

## 使用

1. 保存数据、关闭旧地面站，双击GroundStation.exe；选“单尾单目鱼”，IP填当前板地址、端口9999，连接。
2. 未勾选启用控制时，不打开运动UART、不写PWM；勾选后发control_arm并发送初始停止和胸鳍1500。**首次启用胸鳍可能回中位，请留运动空间。** 旧UI进程没有arm逻辑会被拒绝，必须重开。
3. 小写w/a/d慢速前进/左右，大写W/A/D快速，s或空格停止摆尾，q/e增减胸鳍；也可输入500—2500后设定。键盘是按一下保持状态，不是松开停。
4. 取消启用先发原兼容零摆幅命令（含胸鳍1500），再发stop锁存撤权。s停止仍可接着w。紧停、断线、心跳超时必须重新启用控制。

## 结构与文件

UI键盘→SocketCommunication换行JSON→single_status_server ROS节点→single_control.ControlLink→termios UART→STM32。**不经过旧servo_info_*话题，不运行旧servo_subscriber/overall.launch。** 这样不会把四话题的单尾UI错接到双关节ASCII驱动。

| 文件 | 当前职责 |
|---|---|
| scripts/single_control.py | 完整校验/限幅、六字节二进制编码、互斥同步写入、单控制者、去重、2秒心跳/断线/紧停停止 |
| scripts/single_status_server.py | TCP分包、IMU、状态回执、50ms独立安全定时器；控制失败及撤权回传UI |
| launch/groundstation.launch | serial_port默认/dev/ttyS3，server_port9999，bind_host0.0.0.0，enable_control/enable_camera/enable_imu默认true |
| launch/imu.launch | 原HIPNUC驱动，只读传感器；/dev/ttyACM0@115200→/imu_0x91_package |
| CMakeLists.txt/package.xml | 安装辅助模块和元数据，不需pip安装serial |
| ref/start_server.sh | source ROS、原传感器devel、flock单例、启动supervisor；开机cron入口不变 |

其余相机包装、原相机脚本、supervisor、自启安装脚本保持原功能，完整逐文件历史清单见README。

## UART协议和范围

默认/dev/ttyS3、115200、8N1。2026-12-11对照用户照片及Orange Pi 5B厂家手册第154页，橙线接物理19脚（GPIO1_C1，UART3_TX_M0）到STM32 PA10 RX；黄色尾鳍线接PB3，符合Fish_board的TIM2_CH2。旧/dev/ttyS1对应UART1，不是照片中的发送脚，因此launch和节点缺省值同步改为ttyS3。绿色地线接头被遮挡，不能凭照片确认导通；必须保证Orange Pi、STM32和舵机电源负极共地。这里只确认端口/引脚映射，不代表STM32收包或PWM已经实测通过。

| 参数 | 帧头 | 示例（十六进制，非ASCII） |
|---|---|---|
| 幅值0.25rad | AA | AA 00 00 19 00 FF |
| 频率1.5Hz | BB | BB 00 01 32 00 FF |
| 偏置-0.25rad | CC | CC 01 00 19 00 FF |
| 胸鳍1500μs | DD | DD 0F 00 00 00 FF |

四数据字节为百位/个位/前两位小数/后两位小数，CC第一数据字节改为0正1负。频率限0—4Hz、幅值0—0.5rad、偏置±1rad、胸鳍500—2500μs；NaN/Inf/缺字段拒绝，当前控制者非法命令时锁存停止。相位差和κ是双关节字段，不生成帧；深度闭环请求不支持。

## 安全和反馈

- UART在显式arm时懒开，flock/TIOCEXCL独占；一条TCP会话持控制权，其他会话不能抢arm但可紧停。禁止另开旧串口程序。
- 互斥保护整组帧，无应用层无界队列；同值重复不写UART。GUI键盘100ms检查变化，500ms心跳；约2秒无ping、断线或紧停先AA=0再BB=0，保持胸鳍。重新启用才恢复。
- control_applied表示程序完成write，**不是STM32应答或PWM测量**。actuator_feedback_available=false；可看command_sequence、uart_frames_written、applied_command和control_error。板端拒绝或已确认撤权时，UI取消启用并记录原因。
- **Fish_board没有本次新增的硬件看门狗。** Orange Pi掉电/卡死、kill -9、UART断线时软件无法保证STM32停止；本轮不改固件，不能宣称覆盖这些失效。正常网络断开保护只在服务和串口仍能运行时有效。

## 启动、回退、日志

2026-12-12执行权限修复：原开机入口在单实例锁之后、ROS启动前，自动为两个明确的ROS节点恢复所有者执行位；文件不存在或chmod失败将停止启动。Git同步记录节点执行位。不再把“旧进程还在线”当成新文件可由ROS启动的证据；上传后须核对stat及新启动日志。此次不改控制参数或协议。

正常开机由原用户cron入口自动加载。手动恢复：

```bash
setsid nohup bash ~/groundstation_server/single_fish_server/ref/start_server.sh >/dev/null 2>&1 &
tail -n 30 ~/groundstation_data/logs/server.log
```

预期binary_control=True、UART lazy-open；重复启动提示already running。改串口只改launch的serial_port默认值。只读回退enable_control=false后重启本组；停止需先核对run_service.py PID再TERM，不要全局pkill ROS。主日志2MiB轮转、3历史文件，专用ROS目录受约束；不会删录像。

## 验收

历史验收：95项回归；隔离ROS master11321/TCP19999，仅PTY虚拟UART，真实MainWindow 10组键盘输出在Fish_board原CMD_Handle中解析一致。74完整帧/444字节、无残帧，50次重复不增加写入；非法值、紧停、断线、约2.03秒无心跳停止通过。此前真实ttyS1只验证打开/115200/8N1，未调用write，不能代表照片中的UART3已经验证。2026-12-11新增端口一致性回归，正式服务改为ttyS3；本轮端口验证不发送运动指令，机械动作仍需现场验收。

复现工具位于GroundStation/ref：pty_single_control_server.py在板端隔离树运行，生成PTY并编译原CMD_Handle作解析器；verify_single_control_ui.py在电脑运行，仅允许19999和/dev/pts，拒绝真实UART。脚本顶部集中配置。完整报告在工作区docs/test-reports/orangepi/single_control_20261210/report.md，不能将软件验收称作真实收包/PWM/动作验收。
