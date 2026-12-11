# 两鱼布局与无线信号

## 正常使用

1. 停止控制、保存录像/曲线后重新打开地面站；不强关现有窗口，EXE启动器无需重新编译。
2. 双关节右栏默认360逻辑像素，包含收起按钮。旧280/300附近默认宽度只迁移一次，自定义宽度和收起状态保留；迁移后手动设置300也会记住。窄屏时适当缩小，仍支持拖拽与滚动。
3. 单关节不提供自动转弯实验和相位差输入；原慢/快频率、幅值、转向偏置、胸鳍、停止与启用门闩不变。应用参数时保留内部相位兼容字段，不代表能控制第二尾关节。

| 网络状态 | 底部显示 |
|---|---|
| Wi-Fi且驱动有效 | 信号格＋负数dBm，例如Wi-Fi ▂▄▆ -58 dBm（示例） |
| TCP实际走物理以太网 | 网络：有线连接，不拿同时连接的Wi-Fi冒充控制链路 |
| Wi-Fi无有效dBm | Wi-Fi：信号未知 |
| 采样/接收累计超过3秒 | 网络：信号已过期，置灰并去掉旧值 |
| 旧服务没有network字段 | 网络：状态未提供 |
| 主连接断开 | 网络：未连接，清除前一连接的信号 |

RSSI越接近0越强，信号格阈值-55/-65/-75dBm仅粗略分级。它是鱼端收到热点的驱动估计，不能证明上行质量、视频帧率、控制延迟或距离；不同网卡可能存在偏差。

## 实现与安全

辅助模块按TCP连接的本地IPv4识别接口，不猜默认路由。后台约1Hz读取iw link（400ms超时），回退/proc/net/wireless的level列，绝不把quality列当dBm。仅查询现有连接，不扫描、不重连、不发ping、不改功率；控制/发送线程只取缓存。age_s是单调时钟采样缓存年龄，不是独立射频测量时间。

## 本轮部署边界

- 单关节10.213.149.196：板上原源码与修改前母本规范化比对一致后备份到`~/groundstation_data/network_backup_20261212_0008/`，更新node和采样器。独立采样实测-48/-47dBm。原服务PID1931及原TCP连接未变，**未重启运行服务，新state字段待停止控制后的安全重启或下次正常开机才生效**。
- 双关节Pico10.213.149.153：两次绑定物理WLAN源的SSH均超时，未上传/重启。本地母本与board_support/pico_control镜像已更新；恢复后先比对板上当前源码、备份并合并，再按原ROS2构建/launch流程安全重启。不得盲目覆盖未知版本或重复启动整鱼脚本抢连接。
- 未改STM32、UART协议、心跳、深度零点或网络配置。未验证运动中并发控制性能；不要把合成UI当实鱼端到端。

## 离线复现

在地面站目录、agentscope环境运行：

```powershell
python ref/verify_variant_network_ui.py
```

预期生成两鱼原生窗口与ui-metrics.json，输出sockets_opened=false、hardware_touched=false、personal_json_unchanged=true；双关节1400×900实际分栏420/586/360。截图中的-58dBm为合成值。

```powershell
python -c "import stereo_runtime,pytest; raise SystemExit(pytest.main(['-q','tests/test_variant_network_ui.py','tests/test_network_status.py']))"
```

预期新增回归全部通过。正式报告和板端证据位于工作区`docs/test-reports/pico/variant_network_20261212/`。不把用户配置、录像、标定和截图产物提交到Git。
