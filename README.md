# 机器鱼地面站 GroundStation（PyQt5）

## 2026-12-17 双目鱼 2：连接还在但不能控制

1. 启用键盘航向后，在双关节控制区的数字框或收起的下拉框上也可按 W/A/D、S/空格、Q/E。大小写区分快慢，数字、上下箭头和 Ctrl+S 仍用于编辑和保存。不要在文件名或备注框里操作鱼。切换输入焦点不会自动停止已保持的运动。
2. 若提示控制桥状态中断、发布计数停滞或控制代数异常，地面站会取消两个控制开关并请求停止。**不代表舵机已停**。先确认安全和状态恢复；若 TCP 仍连通，关闭航向、定深两项后，手动重新勾选需要的控制，再下新指令。发送失败断开时需重新连接。不要同时使用两个控制端。
3. 系统信息和 `saved_data/logs/groundstation_dual.log` 记录鱼 2 的控制按键、控制代数变更与故障原因。心跳灯只代表本机发送。若桥仍有计数、鱼却不动，保留时间和日志核对板端 PWM。

实现：`ui/main_window.py` 管理按键、双轴共用一次显式启控和故障停控；`controllers/base.py` 按三位小数判断键盘目标变化，避免 κ=0.900 的反向值被拒绝；`communication/socket_client.py` 统一处理心跳、指令和接收故障；`communication/direct_link.py` 监测鱼 2 的 2 Hz 状态、发送后发布计数是否前进（2.5 秒超时）和可选的控制代数。旧 pair 服务不带代数，不能即时判断控制权被撤销。公共计数也可能由定深或其他控制端推进，不是逐条指令确认或 PWM 反馈。未改变 Pico 开机、紧停或失联策略。

离线验证：`python -m pytest -q tests/test_direct_link.py tests/test_xbox_send_rate.py`，分别覆盖直驱失控及恢复、手柄发送和紧停顺序；需安装 Qt 依赖。

## 2026-12-17 启动选鱼、各自保存参数与双尾标定

1. 在地面站目录执行 `python main.py`。启动页下拉选择“双目鱼 1 · STM32 驱动 · 共用偏置”或“双目鱼 2 · Pico 直驱 · 双偏置”，点“进入双关节控制”。主窗口标题会标出鱼号。单尾单目鱼仍用原按钮。选鱼不会自动连接或启动运动。
2. 看左上角地址再连接。上次成功连接的 IP、端口按鱼号恢复；没有记录就显示本档首项。双目鱼 2 的状态应含 `tail_trim`（未标定时为 null），鱼 1 的旧版状态不含该字段。不匹配时不允许启动航向或定深，也不更新成功地址。此检查只能区分驱动协议，不能代替核实物理设备。
3. 鱼 1 在“键盘控制 → 开环控制参数”调单一基础偏置，仍点“应用参数”或 Ctrl+S，走原 STM32 协议。鱼 2 在相同位置显示“尾1偏置”（前段 38）与“尾2偏置”（后段 40），各有“设定”，没有第三个共用偏置。
4. **鱼 2 设定会实际调整舵机**。确认尾部无阻挡，停止实验并关闭定深，启用键盘航向控制、点“停止/归中”，输入 ±0.500 rad 内的值，步长 0.001 rad。只点要调整的那行“设定”。另一行沿用已确认值，首次未标定时沿用原键盘基础偏置，不提交另一行的草稿。收到确认后若仍处于静止键盘控制，立即重发零幅值目标，保持胸鳍指令；不是单独给一路上电一秒。确认是参数写入成功，不是实测到位反馈。
5. 两个偏置保存在该 Pico 的 `~/.config/fish_pwm/tail_trim.json`，重连读回。标定后键盘、自动转弯、Xbox、自主控制均在各自关节中位上叠加转向量和摆动。“应用参数”和 Ctrl+S 不会代替行内“设定”。

### 分档位置（下列 N 为 1 或 2）

| 保存内容 | 文件或设置键 |
|---|---|
| 连接列表、最近成功地址 | `connections_dualN.json`、QSettings 的 `connection/last_successful/dualN` |
| 键盘、自动转弯 | `keyboard_params_dualN.json`、`keyboard_params_experiment_dualN.json` |
| Xbox、自主定时实验 | `xbox_params_dualN.json`、`autonomous_params_dualN.json`；自主参数编辑结束或开始实验时保存，不恢复运行状态 |
| 单闭环、并联双闭环 | `depth_pid_params_dualN.json`、`parallel_depth_pid_params_dualN.json` |
| 深度零点 | `depth_zero_dualN.json`，不继承旧共用零点；首次使用前分别在水面标定 |

本机文件不随 Git 上传。旧双目参数仅在对应新文件不存在时用于初始化，之后互不覆盖；新模式没有历史参数时使用默认值。旧 `connections.json` 保留，按明确备注筛出对应档案，未归类地址需人工核对后保存。下文涉及旧双目共用文件的历史说明以本节为准。

实现：`ui/fish_variant_dialog.py` 选档，`ui/connection_store.py` 管地址，`ui/main_window.py` 校验驱动并分配参数，`ui/depth_panel.py` 分开零点；`controllers/base.py`、`controllers/xbox.py`、`controllers/autonomous.py` 处理各自的输入与存储，`ui/tail_trim.py` 处理双偏置回执，`communication/socket_client.py` 传命令，`controllers/coordinator.py` 分离转向量。

“重启服务”保留当前运行工作区；“重启控制板”会按开机项启动。鱼 2 已配置下次开机使用 `/root/fish-pwm-trim`，当前 `/root/fish-pwm-pair` 也支持两行设定。重启前必须停控并结束录像；`ui/restart.py` 还会等待偏置写入，`board_support/restart_fish.py` 核验直驱或旧版启动入口。无实鱼回归：`python -m pytest -q tests/test_tail_trim.py tests/test_restart.py`。

## 2026-12-14 双目第一视角：可选左目目标识别

1. 双击本机 `GroundStation.exe`，选“双尾双目鱼”，照常连接、开启摄像头，进入“双目测距（本地）”。不需要改线、更新或重启 Pico。识别和测距各自独立，无 NPZ 时也能识别。
2. 在“双目实时画面”上方选权重。下拉框列出 `models/detection/` 里的 ONNX 和 PT，显示文件扩展名，也可点“选权重…”选择文件。鼠标悬停查看完整路径。记住最后选择并兼容旧版 ONNX 路径；重开或断开视频后识别默认关闭。
3. 勾选“左目识别”，等加载完成。左目框显示类别和置信度；旁边是 GPU/CPU、识别 FPS 和目标数量，显示帧率仍在“状态信息”。识别上限可选 5/10/15/20/30 FPS，默认 30，是上限而非实测帧率。建议先试本机 `Brackish-v8n`。本地测距默认关闭。右目、测距点击坐标、增强页、截图和录像不叠加识别框。
4. ONNX 支持 YOLOv8/11 Detect 的 FP32 RGB NCHW 单图输入、单输出 `[1,4+类别数,N]`，动态边长按 640，读取模型的 `names`，无名称时显示类别编号。不支持分割头、端到端输出或内置 NMS。从零安装时在地面站环境补装 `python -m pip install onnxruntime==1.20.1`，OpenCV 使用项目已有 4.11 版本。
5. PT 支持[两份已核验的 Brackish 模型和指定类别的自训水下生物模型](models/README.md)。首次启用新文件时，只有确实信任来源才选“是”，默认“否”。通过受限读取、类别检查和预热后，按文件内容记住确认，替换同名文件会重新询问。识别失败会自动关闭识别，原因显示在右侧系统信息和本机日志，也可悬停查看。PT 使用 PyTorch，ONNX 使用 ONNX Runtime。权重和依赖不上传 Git。

PT 在本机复用 PyTorch 2.5.1+cu124 和 Ultralytics 8.4.197。可选的本机配置 `.runtime/torch-vendor.txt` 是一行 UTF-8 的可信依赖目录绝对路径，目录包含 torch 和 ultralytics，只对 PT 子进程生效；没有此文件就使用当前环境。PT/ONNX 切换测试在 `tests/test_left_detection.py`，本机回放时设 `GS_TEST_BRACKISH_PT=1` 可追加两份 PT 并切回 ONNX。

本机已配置 GPU。其他电脑可在项目根目录、激活 agentscope 后，对空的隔离目录运行 `python -m pip install --target .runtime/onnx-gpu --no-deps onnxruntime-gpu==1.20.2`。Windows 下子进程默认使用同级 yolov8 环境中 `Lib/site-packages/torch/lib` 的 CUDA 12、cuDNN 9；也可用 `GS_CUDA_DLL_DIR` 指定自己的 DLL 目录。隔离目录不随 Git 上传。CUDA 初始化或预热失败会回退到 CPU，悬停状态可看原因。两者均无法加载或推理报错时只关闭识别。

实现：`ui/detection_bar.py` 管理选择、实际设备显示、设置和过期清理；`ui/stereo_camera_widget.py` 只向后台提交左目、在缩放后的实际图像区域描框；`stereo/detection.py` 通过独立子进程执行 CUDA，后台线程限速并只保留最新输入和最新结果，按类别执行 NMS（置信度 0.35，IoU 0.45）。框对应最近完成的检测，可能略滞后；从左目提交起超过 350 ms 的框不再显示。识别不改变上传或录制帧率设置，实际吞吐仍受电脑负载影响。`tests/test_left_detection.py` 覆盖识别开关、CPU 回退、失效、叠框隔离、切换和可选的本地回放对照。

## 2026-12-14 左右侧栏宽度自动保存

鼠标拖动左栏或右栏边缘的分隔条，松手后自动保存，不需要 Ctrl+S。关闭时也会同步；右栏折叠状态和上次展开宽度分开保存。窗口太窄会临时压缩侧栏，放大后恢复用户选定的宽度。切换并联双闭环时，表单需要的临时宽度不会覆盖偏好。

单关节和双关节分开记录。旧版双关节右栏挤到 170 逻辑像素时，首次更新会改回 360；新版主动拖到 170 也会保留。`ui/main_window.py` 使用本机 QSettings 的 `layout/sidebar_widths/鱼型` 与 `layout/right_sidebar_collapsed/鱼型`。`tests/conftest.py` 将测试窗口设置重定向到临时 INI；`tests/test_sidebar_collapse.py` 覆盖旧值迁移、拖动、缩放、重开和折叠。[实施计划](docs/plans/2026-12-14-侧栏宽度持久化.md)

## 2026-12-14 重启地面站程序

1. 更新电脑上的地面站代码后，先保存要保留的参数和曲线，停止控制、实验、录像和数据记录，等文件写完。未连接机器鱼时也可以重开，无需 SSH 或接线。
2. 在左侧“连接状态”点 **重启 → 重启地面站程序**，确认选“是”。连接切换中、正在远程重启或已连接但还没收到板端停控状态时，请等状态更新。选择“否”则保留原窗口。
3. 旧窗口正常断开并关闭，回到鱼型选择页。可重新选择双关节或单关节，或取消退出。选定后使用对应鱼型已保存的设置，保留上次是否最大化。未保存的曲线和参数修改不会保留。重开不会自动连接、启动控制、重启板端或拉取 Git 更新。

`ui/restart.py` 区分本机重开和远程操作，确认前后检查状态；`ui/main_window.py` 释放连接和相机；`main.py` 用原解释器重新启动磁盘上的入口；`tests/test_restart.py` 覆盖取消、拒绝关闭、录像保护和模拟连接断开。

## 2026-12-14 重启服务和控制板

1. 重开地面站，选择对应鱼型，直接连接该鱼的 9999 端口。要用同一台电脑的 OpenSSH，能以密钥免密登录并已核验主机指纹。双关节用 root，单关节用 orangepi。没有密钥、指纹不匹配、权限不足或代理改变连接地址时，不要关闭安全检查，请手动维护。单关节整板重启还需要现有的非交互重启权限。
2. 先停航向、定深和实验，确认设备静止，停止录像和深度记录，等文件写完。等板端最新状态到达，点“断开”左边的“重启”下拉菜单。该按钮不代替急停。还有其他控制客户端时会拒绝操作。
3. “重启服务”重启本鱼 ROS 服务组，包含相机、控制桥、传感器；“重启控制板”重启 Linux 设备，会中断板上其他程序。确认目标 IP 后选“是”，默认“否”。无需另装板端接口，地面站不保存 SSH 密码。
4. 确认发送后只查询新实例，服务约等 60 秒、整板约等 180 秒，检测成功后按原 IP 自动连接一次，不恢复运动控制。取消等待不能撤销重启。IP 改变、无开机自启或等待超时，请确认设备状态后手动连接。操作结果在系统信息和本机日志中。

`ui/main_window.py` 安装入口、传入当前连接状态；`ui/restart.py` 负责门禁、二次确认、异步 SSH、等待和重连；`board_support/restart_fish.py` 通过标准输入核验 Linux 端监听进程和客户端，仅操作已确认目标；`tests/test_restart.py` 是无实机重启的模拟回归。见[设计](docs/plans/2026-12-14-机器鱼重启-design.md)和[计划](docs/plans/2026-12-14-机器鱼重启.md)。

## 2026-12-14 控制参数保存和系统日志

1. 启动地面站，按原流程启用需要的控制。在键盘、Xbox、单闭环或并联双闭环输入框中改值，按 **Ctrl+S**（文件 → 应用并保存当前控制参数）。效果与该页的应用按钮一致，**会应用到运行中的控制**，不是只保存草稿。快捷键不会启动控制或实验，也不代替胸鳍“设定”。单独按 S 的含义不变。
2. 航向和深度均可保存时，先点要保存的一组输入框。焦点不明确会提示选择，不一次应用两组。自动转弯实验的五个输入仍自动保存，在实验区按 Ctrl+S 只确认实验设置，不应用开环输入。
3. 保存后底部提示 3 秒。系统信息仅列相对上次成功保存有变化的字段，例如“键盘控制：慢频 1.5 Hz 改为 2 Hz”。重复保存不写重复变更。保存表示本机文件写入成功，不是板端执行回执。
4. 地面站目录内，双关节查看 `saved_data/logs/groundstation_dual.log`，单关节查看 `saved_data/logs/groundstation_single.log`。系统信息消息（含变更、自动实验起止和切换）按电脑本地日期时间追加，UTF-8，每个文件约 2 MiB，另保留最近 5 个轮换文件。日志留在本机，含连接地址，分享前请检查。不是传感器原始记录，也不能补回旧版窗口的内容。

`ui/main_window.py` 分配快捷键和记录系统信息；`controllers/base.py` 负责原子保存、变更比较、键盘与实验反馈；`controllers/xbox.py`、`controllers/depth.py`、`controllers/parallel_depth.py` 对应手柄与两种 PID，`controllers/remote_depth.py` 在单闭环保存中一起提交周期。`tests/conftest.py` 隔离日志，`tests/test_parameter_save.py` 验证快捷键、参数区隔离、提示、日志和异常。[实施计划](docs/plans/2026-12-14-控制参数保存与日志.md)

## 2026-12-14 键盘页的自动转弯实验

双关节鱼选择“航向控制 → 键盘控制”，在“自动转弯实验”编辑速度、实验类型、偏置方向、直游时长、转弯时长。下拉选择立即保存；时长可用箭头，或输入后按回车或移开焦点确认。无需点“应用参数”，也无需启动实验。三个下拉框不响应滚轮改值。

设置在地面站目录的 `keyboard_params_experiment_dual1.json` 或 `keyboard_params_experiment_dual2.json`，仅本机保存。新安装没有文件时使用原默认值，单关节不读取。运行中修改只影响下一次，重开恢复五项输入但不会续跑。上方开环参数仍需单独应用，不影响另一个“自主控制”页面。

`controllers/base.py` 按鱼型独立读写、校验选项和0.1–300秒时长，写入失败保留旧文件并提示。测试见 `tests/test_keyboard_variant_persistence.py`，包括未应用值隔离、重启、损坏文件及运行快照。[实施计划](docs/plans/2026-12-14-自动转弯参数持久化.md)

## 2026-12-14 双目姿态反馈与时间序列

1. 先停止运动和录制，保存实验数据并断开地面站。Pico 双目鱼2已更新源文件，须下次安全重启板端服务或正常开机自启才加载；无需重刷STM32。不要在控制期间重复启动一键脚本。
2. 重开地面站，选择“双尾双目鱼”，连接正确的9999。底栏显示近2秒主连接接收的不同样本频率，正常约 IMU 20 Hz、深度 10 Hz（有数据时）。这是回传率，非IMU内部100Hz。等待时为 --，低于15/7Hz红色，已收到过但超过0.5/1秒没有新样本则显示超时。
3. 两种鱼的“数据可视化 → 时间序列”默认最近60秒，可改1–3600秒，切全局仍保留完整历史；系统状态页不变。双目采用本机单调接收时间，姿态和深度独立成行，中断后曲线留断点。CSV、Excel按画布范围导出，未更新的通道留空，不用位置默认值冒充Z深度。侧栏深度CSV和标定也忽略重复ID及过期包。

| 文件 | 用途 |
|---|---|
| `communication/socket_client.py`、`ui/sensor_samples.py` | 区分独立IMU、深度与state副本。连接独立队列最多512个待处理样本；GUI长期卡住会淘汰最早未处理项。无ID旧协议仅按实际包记录。 |
| `ui/main_window.py`、`ui/visualization.py`、`ui/depth_panel.py` | 批量接收、底栏频率、滑窗、导出和侧栏去重 |
| `board_support/pico_control/gs_bridge_node.py`、`feedback_sender.py`、`network_status.py` | 控制桥、独立发送器与无线采样器源码镜像，不是完整ROS包 |
| `ref/feedback_probe.launch.py`、`ref/verify_pico_feedback.py` | 板上只读订阅真实IMU，两个慢TCP端与正常端并行验收，见[控制桥说明](board_support/pico_control/README.md) |
| `tests/test_feedback_isolation.py`、`tests/test_sensor_samples.py` | 慢端、回执、心跳、接收率、绘图、CSV/XLSX及原生布局测试 |
| `tests/test_network_status.py`、`tests/test_parallel_depth.py`、`tests/test_visualization_time_modes.py` | 按连接入队、姿态元数据及60秒默认值回归 |
| [实施步骤](docs/plans/2026-12-14-双目鱼反馈隔离.md) | 复现与验收范围 |

## 2026-12-12 单双关节键盘参数独立保存

单关节使用`keyboard_params_single.json`，双关节使用`keyboard_params_dual1.json`、`keyboard_params_dual2.json`。两边点击“应用参数”只保存各自文件，重开后分别恢复，互不覆盖；Xbox/PID仍用原独立存储，不改控制算法、启停和胸鳍即时脉宽规则。

首次分离时，将旧`keyboard_params.json`的同一快照分别初始化缺少的新文件；已有独立文件绝不覆盖，旧文件不删除、不再由新版UI写入。旧文件后来变化不会重新覆盖两边；某一独立文件损坏只回退默认值并提示，不借另一条鱼的数据。临时文件原子替换可避免保存失败截断旧参数。

本机现有参数已备份并迁移，两份初值一致但文件独立，原文件SHA保持不变。**先停止控制、保存数据，再关闭并重新打开两种鱼的旧窗口；旧进程不会热加载新路径。无需更新或重启鱼端。** 两份新参数属于本机数据，已加入.gitignore，不提交个人调参。

| 本次文件 | 用途 |
|---|---|
| `controllers/base.py` | variant选文件、仅首次迁移、原子保存及保存失败提示；未指定variant的旧工具兼容原入口 |
| `ui/main_window.py` | 两种正式UI显式传入鱼型，并显示参数文件读取/迁移异常 |
| `tests/conftest.py` | 自动将键盘参数路径重定向临时目录，防止UI回归迁移用户文件 |
| `tests/test_keyboard_variant_persistence.py` | 迁移、互不覆盖/重启、已有文件优先、旧文件变化、损坏及保存失败测试 |
| `ref/verify_keyboard_variant_persistence.py` | 真Windows Qt、临时配置和假设备，保存1.7/2.7Hz后重建两鱼窗口，不联网 |
| `docs/plans/2026-12-12-按鱼型分离键盘参数.md` | 实施与安全验证计划 |

复现：在地面站目录、agentscope运行`python ref/verify_keyboard_variant_persistence.py`，预期`personal_json_unchanged=true`、`legacy_unchanged=true`，重启观测分别1.7/2.7Hz。正式软件验证报告在工作区`docs/test-reports/pico/keyboard_variants_20261212/report.md`。

## 2026-12-12 两鱼布局与实时无线信号

01:52单目服务连接故障已修复：状态节点失去执行位导致重启后9999未启动，原启动入口现自动修复两个ROS节点执行位，Git也保存执行位。9999/9998及IMU/Wi-Fi真实反馈恢复，默认未arm、UART写入0。无需重烧或重装，重新连接即可。[修复记录](docs/2026-12-12-single-permissions-validation.md)、[实施计划](docs/plans/2026-12-12-单目服务执行权限修复.md)。正式报告位于工作区docs/test-reports/orangepi/single_permission_fix_20261212/report.md；此前“单板待重启”仅为旧快照，本轮新字段已实测生效。

双关节右栏默认360逻辑像素（含收起轨道），旧280/300附近默认值首次迁移；保留自定义宽度及收起状态，窄屏保留中央画布空间。单关节键盘页不创建自动转弯实验及相位差输入，其他参数应用正常；双关节对应功能不变。

两种鱼底部新增信号格＋dBm：鱼端后台约1Hz采样，沿原9999状态连接上报，按实际TCP接口判断Wi-Fi/有线；UI每秒更新，超过3秒置灰，旧服务显示状态未提供。信号格不是延迟/吞吐/距离。未改STM32、UART协议或心跳。

**生效边界：** 停止控制、保存数据后重开地面站。单关节板源码已备份更新，但用户连接仍在，未重启运行服务，新字段待下次安全重启/正常开机生效；Pico本轮SSH超时，尚未部署。不能只更新电脑就取得鱼端信号。[使用与部署说明](docs/2026-12-12-variant-network.md)。

| 本次文件 | 作用 |
|---|---|
| `ui/main_window.py` | 右栏默认宽度迁移、按鱼型开启能力、信号标签及过期/断链处理 |
| `controllers/base.py` | 独立相位差/实验开关，不创建单关节不适用控件，保留参数兼容 |
| `catkin_ws_in_fish/single_fish_server/scripts/network_status.py` | Linux只读网络采样、后台缓存及采样年龄 |
| `catkin_ws_in_fish/single_fish_server/scripts/single_status_server.py` | 单关节state附带实际控制接口的network缓存 |
| `board_support/pico_control/` | 双关节控制桥及同版采样器镜像，用于部署与Git回溯 |
| `ref/verify_variant_network_ui.py` | 原生Windows离线窗口、临时配置、假通信/假手柄，不连接实鱼 |
| `tests/test_variant_network_ui.py` | 两鱼控件、迁移/手动记忆、Wi-Fi/有线/旧服务/过期/断链回归 |
| `tests/test_network_status.py` | dBm解析、质量值排除、缓存、接口选择及两种服务适配 |

复现：在本目录激活agentscope后运行`python ref/verify_variant_network_ui.py`，预期输出`sockets_opened=false`及`personal_json_unchanged=true`。截图位于工作区`docs/test-reports/pico/variant_network_20261212/assets/`，其中信号为合成值。

## 2026-11-22 恢复两条双尾鱼统一键盘方向

用户重新实测确认两条双尾鱼在上次反转后均左右相反，因此撤销双尾主窗口的反向选项，统一使用`turn_direction=1`：A/a、Shift+A为基础偏置−转向量，D/d、Shift+D为基础偏置＋转向量；仅κ/组合模式恢复左设定κ、右1−设定κ。W前进、停止、基础校准偏置、胸鳍、快慢幅频、Xbox、自主控制、单尾及自动实验直接数值均不变。不按Pico IP分支，不修改板端。停止控制、保存数据后重开地面站生效；无需重启Pico或烧录STM32。[当前说明和历史](docs/2026-11-21-keyboard-direction.md)、[实施计划](docs/plans/2026-11-22-restore-keyboard-direction.md)。

## 2026-11-07 双目采集帧率选择

2026-11-21深度缺失值刷屏修复：第一路null不再触发None格式化异常；双路原始/滤波状态分行显示，失效项为“无数据”，健康第二路与融合值继续更新。NaN/Infinity/坏类型不进入标定，CSV缺失项为空而非0，零点及控制逻辑不变。先停止控制并保存数据，再重开地面站生效；不需重启Pico。板端I2C无应答告警属于未修复的通信故障，不伪装成已恢复。[使用和验证](docs/2026-11-21-depth-missing-values.md)。

2026-12-14 更新：重开地面站，连接双尾鱼和视频。关闭摄像头后，在“分辨率 / FPS”选择每目尺寸和 15、30、60、120 FPS。只有该尺寸下相机未报告支持的 MJPEG 帧率才置灰，网络实测结果不参与筛选。

1. 可以直接点“开启摄像头”。地面站先发 `SET_CAPTURE_MODE`，即使尺寸和采集目标没变，也要求上传目标与所选 FPS 一致。同一请求收到匹配的尺寸、采集和上传回执后才发 `CAM_ON`。例如原来采集 60、上传 15，选 60 直接开机后应看到两个目标均为 60。若超时，只查询状态，不自动补开，请确认后重新点击。
2. “应用设置”仅配置，不会开机。打开相机后服务核对驱动读回；驱动值不是实测曝光帧率。高速原始录像沿用已选档位。旧服务保持原有开关行为，不能配置时请升级视频服务。
3. 在“状态信息”查看“双目实收”：按最近约一秒内收到的完整双目 JPEG 统计 FPS 和净载荷 Mbps，不含协议开销。显示帧率另计；网络、预览、录像和识别速度可能不同。实收偏低不会改变设置。

2026-12-14：双目预览使用 8 ms 高精度定时器，仅在视频连接且摄像头开启时取最新结果；没有新帧就不更新画面，关机或断开后停止轮询。重开地面站即可生效，不需要重启 Pico。“显示帧率”统计预览更新，不代表显示器物理刷新率。Windows 独立双目组件通过手机热点实测，每目 640×480 目标 60 FPS，实收 58.2 FPS，左目窗口绘制 56.2 FPS；不代表开启测距、识别、录像或控制时也能达到。显示画面录像仍固定 15 FPS，高速原始录像沿用接收帧和时间戳。[预览刷新实测](../../docs/test-reports/pico/preview_timer_20261214/report.md)。

## 2026-11-06 双目高帧率隔离试验

“高速原始双目录像”按板端读取时间戳封装原始左右拼接 JPEG，停止后后台生成 H.264 兼容 MP4；新版服务按用户选择的目标发送，旧版服务仍在录像时临时请求 30 FPS。转码和帧数、逐帧时间戳、总时长校验通过且兼容文件成功保存后，才删除本次临时 MJPEG 原片；失败则保留 `_原始.mp4` 并提示，原片清理失败也会提示。历史录像不会自动删除。H.264 为有损重编码，并非像素无损副本。转换使用电脑 CPU，实际耗时和控制并发影响取决于电脑，需自行验证。视频不含校正、亮度处理或测距点；分辨率是实际采集的左右横拼尺寸。原“显示画面录像”仍为固定 15 FPS。高速模式与顶部录像依赖 PyAV 和可用的 libx264 编码器。Pico 对应视频源码镜像在 `board_support/pico_video/`。

如果高速录像提示缺少 `av`，在地面站项目目录、实际启动地面站的 Python 3.10 环境中运行 `python ref/install_local_pyav_runtime.py`；该脚本安装 PyAV 17.0.0 到项目 `.runtime/pyav`，不会修改 Conda 环境，已有目录时拒绝覆盖。该运行库不随 Git 提交，其他电脑须自行安装。安装或更新代码后停止录像、保存数据并重启地面站即可，无需为本次界面修复重启 Pico。

双目和顶部跟踪页均可填写可选文件名；默认 `年月日_时分秒_用户文字`，留空仅使用时间戳；禁止路径分隔符、Windows 非法字符及保留名称。双目默认在 `saved_data/stereo_videos`，顶部跟踪默认在 `saved_data/top_camera_videos`，既有 `saved_data/videos` 不移动。双目停止时仍可在对话框选择位置；顶部直接保存到其默认目录。截图、时间序列和系统状态分别存到 `saved_data/images`、`saved_data/time_series`、`saved_data/system_status`。顶部录制的是页面处理后的显示画面与跟踪标记，页面目前约 10 Hz 更新，非原始相机最大分辨率或采集帧率；暂停画面时不提交新帧。用户数据不随 Git 提交。

最大分辨率（每目 1600×1200）下，旧 Pico 原 BGR 解码重编码视频服务的隔离实测约 15.75 FPS；原生 MJPEG 的一分钟原型收到 1740 帧、约 28.98 FPS。后续新版板端视频代码与地面站录像器实录约 28.33 FPS，逐帧时间轴和 MP4 解码通过；旧 Pico 板端源码已备份、部署，需重新启动视频服务才生效。录像与真实机器鱼控制的并发未验证；视频帧内容不同不等于证明每帧独立曝光。[集成测试报告](../../docs/test-reports/pico/stereo_high_fps_integration_20261106/report.md)。

## 2026-10-31 Xbox 指令延迟优化

Xbox 仍每 20 ms 采样并计算平滑运动，变化的普通目标最多每 100 ms 发送一次；X/B 紧停请求不受此限频，并锁存至用户重新启动控制。Pico 对普通目标只保留最新值；停止请求仍经同一 TCP 链路，不能保证断网或链路阻塞时即时到达。旧窗口需关闭重开，Pico 需使用配套新版控制桥和串口节点。10 Hz 是电脑发送上限，不是串口整组输出频率。[测试范围、备份与安全联调](../../docs/test-reports/pico/xbox_latest_20261031_side/report.md)。

## 自主定时转弯实验

双尾鱼在“航向控制 → 控制类型”选择“自主控制”，连接后启动航向控制。设置频率 f、关节幅值 A、基础偏置、带符号的转弯偏置 b、转弯 κ 和两段时长，点击“开始实验”。自主控制的关节相位差固定为 45°（π/4 rad）；直游使用基础偏置、κ=0.5；转弯使用基础偏置+b、界面设置的 κ；结束后停止。直游时长为 0 时直接转弯，转弯时长为 0 时只直游，两段不能同时为 0。参数在开始时固定，运行中修改输入框只影响下一次；可点“停止实验”或“全部停止”。b=0 用于单独比较 κ，κ=0.5 用于单独比较 b；正负实际转向需在水中确认。此功能是定时开环实验，不依赖双目、轨迹或障碍检测。日志记录阶段切换时间；首次使用需在固定鱼体下核对实际动作。

## 键盘转弯模式

双尾键盘参数中选择“仅偏置”“仅 κ”或“偏置 + κ”，点击“应用参数”生效并保存。基础偏置始终保留作为校准；仅偏置时 κ=0.5，仅 κ 时不叠加左右转向偏置，组合模式同时使用两者。前进时 κ=0.5。当前双尾主窗口左转发送设定κ，右转发送1−设定κ，例如设定0.7时左右分别为0.7和0.3；κ=0.5时快慢效果为零。此为2026-11-22用户对两鱼重新实测后要求恢复的统一映射，本轮只做无实鱼输出的软件回归。单尾保持原有偏置转向。

2026-10-30连接后底部裁切已修复：右侧整体可滚动，深度按钮与状态上下分行，原始/滤波/融合值各占一行；隐藏图像增强页不再撑高主窗口，时间序列双图有独立滚动、保存目标不变。左侧控制滚动区可随短窗口收缩，“全部停止”仍固定可见。原宽度记忆、右栏收放、控制/通信和零点不变。**先停止控制并保存数据，再重开地面站加载新代码，不用重启Pico。** [使用说明](docs/2026-10-30-connected-layout.md)。

本次代码：ui/main_window.py负责右栏/增强页滚动与收放，ui/depth_panel.py负责窄栏状态和数值排布，ui/visualization.py负责完整双图画布滚动。新增tests/test_connected_layout.py覆盖7项连接态布局/滚动/收放检查，ref/verify_connected_layout.py用真实Windows Qt、临时设置和假反馈/假手柄生成多尺寸截图及几何JSON，可加载内存中的备份源文件作同DPI对照，不覆盖用户文件。

## 2026-10-28 快摆慢回 κ

双尾键盘与Xbox新增“去程占比 κ”，默认0.5，范围0.1—0.9，步进0.01，两个尾关节共用；只改κ也会发送，应用后保存。κ=0.5对称，低于0.5去程快、回程慢，高于0.5相反。键盘实时区显示κ/f及(1−κ)/f秒；原有其他参数与保存文件保留。单尾隐藏κ。重开旧窗口才能加载新代码。

改动文件：config.py定义默认值；communication/base.py定义tail_kappa；communication/socket_client.py发送JSON；controllers/base.py管理键盘输入和保存；controllers/xbox.py管理Xbox；controllers/coordinator.py在独立深度控制时保留κ；ui/main_window.py按鱼型开关输入；data/recorder.py导出control_kappa。新增tests/test_tail_kappa.py覆盖本功能，ref/verify_tail_kappa.py以假通信和假手柄截取真实Windows面板。

Pico与STM32已同步更新，104项相关回归、消息与串口转换、五组真实CCR、驱动断心跳和GUI断线保护通过。机械和水中效果待测。[完整操作与报告](../../docs/test-reports/stm32/kappa_20261028_2043/report.md)。

双版本机器鱼地面站：启动时选择鱼体版本，按版本加载对应的视频、通信与控制页面。

数据可视化页顺序改为“时间序列 → XY轨迹图 → 姿态显示 → 系统状态”，默认进入时间序列。深度和姿态角图例采用8pt、小线段和紧凑间距，锚定各自绘图区左上角；全部名称/颜色及点击图例切换曲线显隐保留，不改数据、时间模式、导出或XY图例。[验证说明](docs/2026-10-26-time-series-legends.md)。

双目页“连接控制”分为连接与录像两行，不用横向滚动；录制按钮开始时绿色、录制中红色、不可用时灰色，并显示本次实际经过时长及输入画面帧数。“显示画面录像”模式按单调时钟生成15 FPS视频：无新画面时保持上一帧，帧率高时取最新帧，避免视频加速；重复帧不代表新画面。可选的“高速原始双目录像”按采集时间戳保存实际接收帧，不使用这种固定帧率补帧。停止后工具提示显示输入帧和编码帧，编码长时间跟不上会提示失败。[录制说明](docs/2026-10-26-recording-status.md)。右栏移除独立按键状态页，系统信息上移并显示当前键盘按键，原有 P/C 快捷键仍保留。

双目页单目画布已加大：默认高度720逻辑像素，可在“画布高度”输入320—2400并恢复默认；竖向图按比例放大、居中留黑边，不拉伸不裁剪。高度框滚轮只滚页面，原截图/录像像素尺寸、测距坐标和相机配置不变。不需重启Pico，保存当前数据后重开地面站加载新布局。[画布说明](docs/2026-10-26-stereo-canvas.md)。

双目测距页新增“采集分辨率”下拉和“应用分辨率”：连接新版视频服务后读取真实可用双目档位，关闭摄像头再应用，开启后核对实际尺寸。当前相机枚举的每目档位为320×240、640×480、800×600、1280×720、1600×1200；不混入原生单目模式。NPZ须与每目尺寸匹配，不匹配只预览原始画面、禁止测距；截图只保存左目，录像按首帧锁定左右目并排或单目布局。板端源码已备份更新，但现有运行服务未重启，保存当前数据后重启UI及原一键服务生效。[使用与验证](docs/2026-10-26-stereo-resolution.md)。

右侧栏顶部的向右箭头可收起整栏，将空间留给画布；右边缘向左箭头可展开。保留当前页面、日志和服务连接，记住收起状态及展开宽度，单双尾版本分别保存。[操作与离线验证](docs/2026-10-24-sidebar-collapse.md)。

2026-10-23双尾鱼左侧已改为独立的“航向控制”和“深度控制”：键盘/Xbox可与单闭环深度PID组合，
各自启停、选型和显示参数，系统信息移至右下角。[新版控制栏使用说明](docs/2026-10-23-independent-control-axes.md)。
参数框按各自启动状态开放：未启动置灰，启动成功后可调节；深度参数无需额外解锁。
参数名保持单行，数字框随侧栏宽度伸展；长说明才换行，极窄栏宽使用滚动，不再挤断中文参数名。

最终定深架构：单双环均在Pico本机计算，电脑只调参/启停/显示；双环两列并排，周期可调。
双环参数区采用9pt紧凑字号与较小间距，保持两列、完整参数名和单位；选择双环时按紧凑表单宽度调整侧栏，不沿用旧的过宽布局。
[Pico并联双环使用说明](docs/2026-10-23-pico-parallel-pid.md)。

“数据可视化 → 系统状态”：CPU/温度/内存独立画布、可调高度和滚动。顶部同排全局/滑动/窗口大小及清除/重置/保存数据/保存图像，窄屏自动换行；已删除实验标签和导出范围下拉。保存按最近手动查看/重置画布的真实可见范围（默认CPU）导出CSV/Excel，按钮提示当前参照；完整三图PNG和断线缺口保留，不改板端控制。[页面说明](docs/2026-10-23-system-status.md)。

- **双尾双目鱼（dual，当前主攻）**：Pico新节点`stereo_stream_node`经有线9998传同帧双目
  （默认1280×480横拼，每目640×480，支持在关相机时切换）与原标定。电脑执行SGBM192/WLS/Q，左右目并排显示；测距点击只作用于左目画面，
  标点及读当前帧距离；截图存左目，录像存左右目并排画面，不发送RANGE_ON。9999控制桥与舵机逻辑不变。
  旧视频服务只兼容预览。原start_dual_fish.sh已默认新视频，保留日志监控及其他服务。
- **单尾单目鱼（single，旧平台）**：机载 orangepi（ROS1）。视频连
  `camera_stream_server`（9998，机上录制），控制连 `socket_server`（9999，
  发布 /servo_info_*）。原功能不变。

2026-12-10新发现的拉线单目鱼（wmd，MAC40:d9:5a:fd:20:34，当前10.213.149.196）另用安全部署包：相机9998、只读状态9999，用户cron开机启动。原板工程的双关节串口与单尾UI不匹配，因此**不启动舵机驱动、不提供运动控制**；相机连接不能等同整鱼验收。安装、参数、日志和恢复见[单目服务包](catkin_ws_in_fish/single_fish_server/README.md)。新增`ref/verify_single_fish_server.py`使用真实地面站通信/视频类做两轮实机接收，仅ping不发运动命令，修改脚本顶部IP/输出目录后直接运行；`tests/test_single_status_server.py`为拒绝控制及传感器缺失/过期的离线回归。

## 快速启动

### 单关节拉线鱼控制已适配（2026-12-10 23:57，优先于早期只读记录）

Orange Pi 9999现支持Fish_board单关节二进制UART，不再拒绝所有control。**保存数据并重开UI**（双击GroundStation.exe即可），选单尾单目鱼，连10.213.149.196:9999，勾选启用控制后操作键盘。新UI先control_arm再发命令，取消时零指令+stop，收到拒绝/撤权回执会取消勾选。旧UI进程未加载arm逻辑会被拒绝；EXE自身无需重新编译。初次启用会发停止和胸鳍1500，请预留空间。

板端默认/dev/ttyS3、115200 8N1（2026-12-11按橙线实际接Orange Pi物理19脚UART3_TX修正，STM32端PA10、尾鳍PB3）；原双关节ROS工程和STM32固件未改，旧ASCII驱动不启动。默认未arm不开UART、不写PWM。95项历史回归、真实UI→网络→板端PTY→原Fish_board解析函数验证通过，74帧/444字节无残帧；正式真实UART仅测打开配置、未写入运动指令，**不代表实际收包/PWM或机械动作已验证**。硬件没有固件看门狗，Orange Pi掉电/卡死的软件保护无效。[最新控制说明](catkin_ws_in_fish/single_fish_server/CONTROL.md)。相机和IMU启动配置保留，本次板重启后其设备暂未枚举，不称本轮硬件全部正常。

本轮UART3端口修正的[实施计划](docs/plans/2026-12-11-单目鱼串口与实物接线对齐.md)与[验证记录副本](docs/2026-12-11-single-uart3-validation.md)随仓库存档；正式报告位于工作区docs/test-reports/orangepi/single_uart3_20261211/report.md。

| 本次源文件/工具 | 用途 |
|---|---|
| `catkin_ws_in_fish/single_fish_server/scripts/single_control.py` | Fish_board六字节编码、校验、独占termios UART、单控制会话和失联停止 |
| `catkin_ws_in_fish/single_fish_server/scripts/single_status_server.py` | ROS节点接收TCP、IMU推送和UART适配调用；独立看门狗；不走旧servo_info_*话题 |
| `communication/socket_client.py` | 新增单目stop撤权事件；沿用原JSON编码/心跳 |
| `ui/main_window.py` | 单目arm/stop及板端拒绝/撤权反馈；不改变双目控制分支 |
| `ref/pty_single_control_server.py` | 板上隔离ROS/PTY服务；读取原Fish_board源码编译CMD_Handle验证捕获字节，不碰真实UART |
| `ref/verify_single_control_ui.py` | 真实Windows单目MainWindow键盘→板上测试端口19999；必须确认/dev/pts才运行，输出saved_data/single_control_verification |
| `tests/test_single_control.py` | 编码黄金帧、非法值、安全门闩、并发、去重、串口异常回归 |
| `tests/test_single_control_ui.py` | 单目arm顺序、失败不启用、反馈取消勾选、stop撤权回归 |

复现板端测试先在独立目录放同版single_fish_server包、原Fish_board main.c命名Fish_board_main.c及pty_single_control_server.py；source ROS和原devel，设置SINGLE_TEST_ROOT为该独立目录，再运行脚本。电脑修改verify_single_control_ui.py顶部IP后直接`python ref/verify_single_control_ui.py`。仅测试，不要把其端口改成9999；普通使用不需这些命令。完整证据和当前限制见工作区docs/test-reports/orangepi/single_control_20261210/report.md。

2026-12-10 23:12：单目鱼IMU已实际接通（旧驱动未启动且话题不匹配已修复），同一开机入口默认启动只读IMU采集，不启用执行器。ROS约100Hz；15秒真实TCP接收317条姿态，原生UI曲线非零。原UI断开后重新连接即可，不必重编译EXE。新增`launch/imu.launch`（位于catkin_ws_in_fish/single_fish_server）明确复合消息话题和串口；`ref/verify_single_imu_live.py`使用原MainWindow/SocketCommunication，真实接收并截图，只有ping可发，配置顶部IP后直接运行。输出saved_data/single_imu_verification；`tests/test_single_status_server.py`扩为11项，覆盖非0x91过滤和只启动IMU的launch。深度/运动控制依然未验收。[使用说明](catkin_ws_in_fish/single_fish_server/README.md)。

### Windows双击启动与单目连接档案（2026-12-10）

直接双击本目录 **`GroundStation.exe`**：自动以agentscope的Python运行同目录main.py，先选择鱼体，不用cd/conda/python命令。它是本机轻量启动器（不是内含Python的独立安装包），请留在项目目录；可创建桌面快捷方式，不要只复制EXE。当前自动识别`D:\Programs\anaconda\envs\agentscope\python.exe`及用户目录下anaconda3/miniconda3的同名环境。换电脑或换路径时，可在同目录新建UTF-8的`launcher_python.txt`，只填python.exe完整路径。日志在`saved_data/logs/groundstation_launcher.log`，2MiB轮转保留一个历史文件，启动失败有提示。

单目现在与双目共用“已存连接、备注、保存、删除、IP、端口”界面。单目档案写`connections_single.json`（本机数据，不提交），双目分别用`connections_dual1.json`、`connections_dual2.json`，不相互混用。首次填地址/端口与备注后点击保存，下次可下拉选择；成功连接后自动记住该鱼体最后成功地址，启动时优先恢复。只恢复配置，不自动连接，不启用控制；错误端口不会保存。备注较长可以在输入框横向编辑，下拉悬停可看完整地址。

| 新增/修改文件 | 用途 |
|---|---|
| `GroundStation.exe` | 已编译Windows图形启动器，无控制台 |
| `ref/GroundStationLauncher.cs` | 启动器源代码：查找Python、设置工作目录和子进程PATH、日志轮转与错误提示 |
| `ref/build_launcher.ps1` | 使用Windows自带.NET Framework csc重建EXE；已有EXE先备份到saved_data/launcher_backups |
| `ref/verify_single_connection_profiles.py` | 独立真实Windows窗口验证档案保存/删除与启动恢复；临时INI/JSON，不联网、不改用户数据 |
| `tests/test_single_connection_profiles.py` | 单目档案、两鱼分文件、端口校验、连接中禁用及备注恢复回归 |
| `ui/connection_store.py` | 按variant选择档案文件，原显式path和双目默认调用兼容 |
| `ui/main_window.py` | 两鱼共用档案控件、端口校验和选择备注同步，原成功连接记忆保持 |

重建启动器（一般不需要，已有EXE可直接使用）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ref/build_launcher.ps1
```

复核连接UI：`python ref/verify_single_connection_profiles.py`，结果与截图在`saved_data/single_connection_profiles_verification/`。49项相关回归及原生窗口验证通过；EXE从C:\Windows作为工作目录实际启动到鱼体选择框并正常关闭，通过；未连接鱼或测试执行器。现有用户连接/标定/控制JSON保持不变。

单目新板本次实测范围和结果见[验收摘要](docs/2026-12-10-single-server-validation.md)，9项离线回归及重启前后4轮真实视频接收通过；运动与传感器未交付。

2026-10-21本地测距的操作与逐文件说明优先见下节；后面的旧板端协议保留作回退说明。

### 本地测距运行库与操作

```powershell
conda activate agentscope
python ref/install_local_stereo_runtime.py
python main.py
```

本机已将固定版本`opencv-contrib-python==4.11.0.86`安装到忽略目录`.runtime/opencv/`，
安装器拒绝覆盖已有目录，不替换全局OpenCV；无需重复安装。入口在首次导入cv2前引导私有库。
agentscope缺Qt时仅在当前进程复用相邻qt5环境已有GUI包；其他电脑需准备PyQt5/pyqtgraph等基础依赖。
缺WLS会明确报错，不静默改变算法。原fish_ui_gpu/qt5启动方式继续保留。

板上只启动新视频节点（确认9998和相机未被旧节点占用，不含运动控制）：

```bash
source /opt/ros/humble/setup.bash
ros2 launch /root/catkin_ws/src/pico_stereo/launch/stereo_stream.launch.py
```

预期`relay_listen`且`depth_compute=false`，相机默认关闭。连接主控、连接视频、开启相机后，
UI首次默认取板端NPZ；“加载本地NPZ”先检查格式、字段和数值，成功后记住文件路径，下次重开自动重新校验加载，
页面独立显示当前文件名、完整路径与生效状态；文件丢失/损坏则明确报错且不静默回退。
无需重新标定或上传到Pico。“使用板端NPZ”显式恢复默认并清除本地路径记忆。详见[NPZ选择说明](docs/2026-10-21-npz-selection.md)。
左右目并排显示：相机横装，画面不旋转，直接Gamma2.0提亮，等比居中留黑边；其他档位按其实际每目尺寸处理。
算法输入不提亮。点击黑边忽略；绿十字/圆圈有效，红色无效并清除旧XYZ。
D为三维距离，Z为光轴深度，单位cm，不是水面深度传感器数据；测点固定像素，不做物体跟踪。
“保存图像”选PNG路径（只存左目），绿色“开始录制”开始保存左右目并排视频，红色“停止录制”停止后选MP4，录的是带标记的显示画面（首帧锁定拼接/单目布局，之后右目缺失补黑保持尺寸），板上录制入口禁用。右侧实时显示录制时长和帧数，停止后保留；尚无新帧就停止不会导出空MP4。
地面站启动、视频重连、相机重新打开或切换标定后，默认只预览。NPZ 已生效不表示测距已开启：预览时仍解码、提亮，标定匹配时校正左目，但不计算视差和点云。
点击“开启本地测距”，待出现帧号和计算耗时再点击左目。点击“关闭本地测距”立即清掉测点、十字、距离和耗时，丢弃在途旧结果，不停止录像。按钮只控制电脑端；旧服务不提供同步双目/标定时只能预览。

| 新增/变更源文件 | 具体职责 |
|---|---|
| `tests/test_stereo_recording.py` | 录制绿/红/禁用样式、输入帧计数、冻结/清零/幂等、断线及关闭自动收尾、编码失败/无帧及窄屏、左右目拼接与首帧锁定布局回归 |
| `tests/test_pico_capture_fps.py` | 检查板端真实能力解析、分辨率/FPS 原子配置、驱动读回及错误保护；独立地面站仓库缺少 Pico 源码时跳过 |
| `tests/test_recording_timeline.py` | 实际MP4编码解码验证8 FPS、快速和抖动输入的视频时长，以及编码失败、编码落后保护 |
| `stereo/recording.py` | 15 FPS 显示录像、源时间戳 MJPEG 录像、顶部显示 H.264 编码及原片转码和时间轴核验 |
| `ref/verify_stereo_recording.py` | 真Windows合成帧录制两轮：各输入30帧，解码验证单目与320×480左右拼接内容、真实时长及按钮样式；不连接硬件 |
| `tests/test_stereo_resolution.py` | 预览定时器启停与空帧检查、能力下拉、开机前采集及上传双确认、实收统计与档位隔离、应用回执/超时/失败/重连、摄像头/录像门闩、标定失配预览及epoch旧帧过滤 |
| `ref/verify_stereo_resolution.py` | 仅合成相机的真实Windows Qt/TCP联调，检查高分辨率NPZ、720/960画布缩放及复位、点击距离、单目PNG及窄屏；不连接真实机器鱼 |
| `main.py`、`stereo_runtime.py` | 主入口先选择私有contrib；缺Qt时复用相邻qt5已装GUI依赖，不改Conda环境文件 |
| `stereo/__init__.py` | 本地双目包入口 |
| `stereo/transport.py` | 与板端逐字节一致的有界封包、原子元数据、半包跨timeout保留 |
| `stereo/calculation.py` | 所选NPZ与采集源SHA独立绑定，本地32MiB/解压32MiB及字段/数值校验；原SGBM192/WLS/Q/9×9中值；失配只预览原始左右目、JPEG尺寸检查、点击坐标直映射（相机横装不旋转）；结果同时携带左右目画面（image_right） |
| `stereo/worker.py` | 输入和输出各留最新项；关机/断链/换模型丢弃正在计算的旧帧，GUI不运行SGBM |
| `ui/stereo_camera_widget.py` | 能力分辨率选择及关机态带ID应用/超时核对、双目画布320紧凑默认（相机每次开启时自动复位）/320—2400可调及复位按钮（左右两目同步）、左右目并排显示/等比居中/黑边、同帧点击仅左目、PNG只存左目、MP4录左右目并排（首帧锁定布局，右目缺失补黑）；录制红绿按钮/右侧时长帧数/失败收尾；相机/录像门闩、旧epoch过滤，不发RANGE_ON/SET_POINT |
| `ui/main_window.py` | 本地测距与增强单目复用、独立航向/深度控制栏、单出口发送门闩、右栏幂等收放与按鱼体布局记忆、右下系统信息及关闭清理 |
| `tests/test_sidebar_collapse.py` | 双版本收放/中心扩展、幂等不干扰服务、重启宽度和状态、窄栏/缩窗、键盘操作、双环选型与非法偏好回归 |
| `ref/verify_sidebar_collapse.py` | 真Windows离线收放/重启截图及个人配置SHA核验，不连接板子或启动运动 |
| `docs/2026-10-24-sidebar-collapse.md` | 右栏箭头操作、布局保存与独立复现命令 |
| `ui/system_status.py` | 顶部同排/窄屏换行，无实验标签/导出下拉；三图独立跟随/范围/重置/滚动，按最近手动图可见范围导出CSV/XLSX，完整PNG与缺口 |
| `tests/test_system_status.py` | 十一项遥测/历史/导出、断线/连接门闩、独立图、控件移除、顶部同行、宽转窄不撑宽与自动导出参照回归 |
| `ref/verify_system_status.py` | 真Windows1200/640工具栏、独立三图/滚动/CSV/XLSX601行/PNG及640/1000视频居中截图；合成数据，不联网不写个人配置 |
| `docs/plans/2026-10-25-system-status-toolbar.md` | 本次顶部工具栏简化设计/备份/TDD/自适应布局/自动导出参照及离线验收计划，不涉及板端部署 |
| `docs/2026-10-23-system-status.md` | 系统页使用、遥测口径、四组散热实验设计及本轮未实测边界 |
| `docs/plans/2026-10-23-system-status-thermal.md` | 先UI再实验的分步计划、固定负载/起温条件与接线待确认项 |
| `ref/install_local_stereo_runtime.py` | 固定版本私有运行库安装器，已有目录拒绝覆盖 |
| `ref/install_local_pyav_runtime.py` | 为当前 Python 3.10 安装隔离 PyAV 到项目运行库，已有目录拒绝覆盖 |
| `ref/verify_npz_selection.py` | 不联网的真Qt验证：临时INI隔离真实偏好，三份真实NPZ、历史双目、后台计算、鼠标标点、单目PNG、启动恢复与丢失文件阻断、切回默认，输出摘要和截图 |
| `tests/test_host_stereo.py` | 半包/坏包/标定/失效generation、点击直映射、XYZ清理、可见标记、单目保存；左右目并排渲染/右目内容/右目点击不测距；画布默认/放大/复位、比例居中、滚轮/滚动、坐标及保存尺寸不变回归 |
| `tests/conftest.py` | NPZ偏好统一使用临时INI，键盘参数统一使用临时目录；不污染用户注册表或参数文件 |
| `ui/numeric_inputs.py` | 禁滚轮整数/浮点框及控制类型下拉框，滚轮转交最近滚动区；保留点击/Tab、键盘、数字按钮和编辑；集成控制区可选动态最小宽度，完整显示数字/单位并适应字体变化 |
| `tests/test_control_no_wheel.py` | 8项Qt事件回归：键盘9项、深度含键盘18项、Xbox13项数字参数禁滚轮，聚焦/未聚焦、文本子控件、触控板、键盘/按钮及父页面滚动 |
| `ref/verify_control_no_wheel.py` | 真Windows窗口离线验证三控制页40项数字参数，逐项检查页面滚动、数值不变、键盘与编辑；不启控制、不连板、不保存参数，输出截图和JSON |
| `controllers/coordinator.py` | 双尾鱼唯一完整指令合成出口：尾鳍取选中航向来源，胸鳍取PID或手动；独立启停、来源门闩、交接、全停及紧停 |
| `controllers/depth_axis.py` | 独立单闭环深度通道；只显示PID参数并输出胸鳍，复用原PID数学/限幅/超时，启动等待新样本，不绑定键盘 |
| `controllers/parallel_depth.py` | 并排双环视图及离线算法母本；正式UI只继承视图，不运行此电脑PID路径 |
| `controllers/remote_depth.py` | 正式单双环Pico配置代理：目标/参数/周期/启停、会话回执、超时撤权、板端实际PWM显示；不在电脑生成PID输出 |
| `tests/test_parallel_depth.py` | 并联算术、并排布局、样本身份、四元数、TCP完整帧及板端胸鳍仲裁 |
| `tests/test_board_depth.py` | Pico引擎、周期/失效/单双环、PC禁止PID计算、手动屏蔽和实际PWM交接 |
| `ref/verify_parallel_depth.py` | 真Windows Qt五场景、左右参数截图与独立模拟Pico回执，不连板、不改个人配置 |
| `docs/2026-10-23-pico-parallel-pid.md` | 最终Pico计算架构、两列参数、周期、单位、安全保护和验证边界 |
| `docs/plans/2026-10-23-parallel-depth-pid.md` | 并联双环计划及用户确认的板端计算架构修订 |
| `tests/test_control_axes.py` | 46项组合/安全/布局回归：键盘与Xbox组合、单路启停、PWM交接、新样本/超时、旧来源、X/B及断链（含仅深度运行）、参数启停锁、不同字体/栏宽下标签单行与输入完整、禁滚轮/幂等 |
| `ref/verify_control_axes.py` | 真Windows主窗口七场景假通信/假手柄验收，输出全窗/控制区截图、数字框几何和合成指令；可用--sidebar-width/--font-size验证不同布局，不联网、不启相机、不保存个人配置 |
| `tests/test_npz_selection.py` | 22项本地NPZ回归：来源绑定、重连、格式校验、安全切换、路径记忆、启动文件重新校验/丢失损坏阻断及独立进程恢复 |

新协议外层仍`[4字节大端长度][1字节类型][数据]`，最多16MiB。0xFD双目、0xFC原NPZ，
两者数据体为`[2字节JSON长度][JSON][二进制]`，JSON最多4096字节。帧绑定frame_id、
camera_epoch、采集单调时钟、尺寸、标定SHA256。0xFE状态，0xFF仅旧预览。
请求为GET_STATE、GET_CALIBRATION、CAM_ON/OFF、PING，新服务拒绝RANGE_ON/板上录制。
可信有线LAN使用，不提供外网认证防护。总入口已切换，详见仓库`docs/local-stereo/README.md`。

### 历史环境与旧节点说明

```bash
conda activate fish_ui_gpu
python main.py          # 先弹出版本选择对话框，选择后进入主窗口
```

当前电脑没有 `fish_ui_gpu` 环境时，可使用已验证的 `qt5` 环境运行传统增强与全部基础功能：

```powershell
conda activate qt5
python main.py
```

2026-10-15 新 Pico 已保存为连接档案“新板 ICS 固定 IP”，地址
`192.168.137.3:9999`。启动时选“双尾双目鱼 (pico)”，进入主窗口后下拉选择该档案并点击
“连接”；视频通道会自动连到 9998，再点击“开启摄像头”。

`fish_ui_gpu` 是启用 UIEC²-Net、U-shape Transformer 和 Ucolor 的推荐环境；`qt5` 环境仍可
运行传统增强和其余地面站功能，但无法运行三个 CUDA 模型。

服务端启动方式见 `catkin_ws_in_fish/部署说明.md`（单尾鱼）与
`pico_stereo/USAGE.md` + `gs_bridge`（双尾鱼，由代理部署在 pico 上）。

## 文件清单（逐文件）

| 文件 | 说明 |
|---|---|
| `tests/test_depth_missing_values.py` | 14项离线Qt回归：单路失效、两路缺失、NaN/Infinity/坏类型、大数、合法零/负数、连续恢复、标定及CSV空值 |
| `ref/verify_depth_missing_values.py` | 实际Windows Qt独立窗口重放合成/既有JSONL，抓取缺失/恢复图，检查槽异常和个人文件SHA，不连接硬件 |
| `docs/plans/2026-11-21-depth-null-values.md` | 本次缺失值容错的备份、TDD、双环境验证、限定提交及板端断网边界 |
| `docs/2026-11-21-depth-missing-values.md` | 缺失值显示语义、标定/CSV兼容、测试复现及板端真实故障限制 |
| `main.py` | 入口：高 DPI 设置 → 版本选择对话框 → 按变体构造 MainWindow |
| `config.py` | 单尾/双尾IP端口与控制限幅、键位、键盘/Xbox/PID默认参数及UI记录参数；STEREO_RANGING_UI_ENABLED是旧板端开关，不控制新本地测距；STEREO_PREVIEW_LAYOUT仅作旧流兼容 |
| `connections.json` | 本地连接档案；新板 `192.168.137.3:9999` 已置顶，原板 `.2` 和历史直连地址继续保留 |
| `ui/fish_variant_dialog.py` | **新增** 启动版本选择对话框（dual/single 卡片式选择） |
| `ui/connection_store.py` | **新增** 连接档案持久化（本地 connections.json 记录 备注+IP+端口，双尾鱼页面下拉直选） |
| `ui/heartbeat_light.py` | **新增** 心跳呼吸灯（状态栏左下角）：脉冲只由真实心跳发送事件驱动——通信层每成功发出一拍 ping 经 Qt 信号点亮、两拍间自然衰减，停发即沉暗，不做装饰性空闪；悬停显示累计拍数与最后时刻；断链转灰 |
| `ui/main_window.py` | 主窗口：双尾鱼独立航向(键盘/Xbox)与深度PID、单出口发送与独立类型锁、右下系统信息；主连接四状态/从属服务门闩，紧停/断链撤两路；双尾首次侧栏420/300px、单尾360/280px，保留分版本宽度与地址记忆 |
| `ui/stereo_camera_widget.py` | 双尾鱼本地测距组件：TCP接收同帧双目，后台计算；加载本地最终NPZ或切回板端参数，显示路径/尺寸/生效状态，坏文件保留原参数，录像期间禁止切换；左右目并排显示（不旋转、Gamma提亮），测距点击仅左目，PNG只存左目、MP4录左右目并排（首帧锁定布局，右目缺失补黑）；状态集中派生，旧服务只预览 |
| `ui/depth_panel.py` | 双尾鱼深度面板：`DepthTcpClient`（TCP 9999，接收 gs_bridge 深度推送）、实时深度、10秒零点标定、CSV记录；双路分别显示，None/非有限/坏类型为无数据且不进入标定，CSV缺失项为空。连接依赖主连接、可取消未完成连接；主链断开自动结束记录并保存到 `records/`。深度单位cm，IP跟随主连接 |
| `ui/image_enhancement_widget.py` | 双尾鱼图像增强对比页：原图/增强图左右等宽显示，复用同一路 9998 单目视频帧且默认对整帧增强；一级选择传统方法/神经网络/不处理，传统方法下含综合增强、CLAHE、Gamma、白平衡；支持本地 Mock 视频、实时 FPS/延迟/丢帧统计、单画面放大、截图、左右对比 MP4 录像和参数导出 |
| `enhancers/__init__.py` | 神经网络增强器工厂：按选项延迟导入对应适配器，避免启动界面时立即占用 GPU |
| `enhancers/base.py` | 神经网络统一接口，以及单目/双目拆分、等比例补边和原尺寸恢复工具 |
| `enhancers/model_paths.py` | UIEC²-Net、U-shape 外部源码/权重和 Ucolor 本地 ONNX 路径检查；支持 `GROUNDSTATION_BASELINE_ROOT` 覆盖默认 baseline 目录 |
| `enhancers/uiec2_enhancer.py` | UIEC²-Net PyTorch/CUDA 适配器，320×240/目，左右目合为一个 batch 推理 |
| `enhancers/ushape_enhancer.py` | U-shape Transformer PyTorch/CUDA 适配器，256×256/目，双目共享输出归一化范围 |
| `enhancers/ucolor_enhancer.py` | Ucolor ONNX Runtime/CUDA 适配器，包含 GDCP 透射率图预处理和 TensorFlow 转换模型推理 |
| `ref/convert_ucolor_to_onnx.py` | 在旧 TensorFlow 环境中把 Ucolor 检查点转换成外部张量 ONNX zip，并替换 ONNX 不支持的 RGB→HSV 算子 |
| `models/README.md` | 大模型本地路径、SHA256、Ucolor 转换/解压步骤和数值对齐结果；实际权重由 `.gitignore` 排除 |
| `ui/fish_camera_widget.py` | 单尾鱼机载相机组件（TCP 9998 客户端 + 机上录制控制），仅 single 变体使用 |
| `ui/video_display.py` | 笔记本外接 USB 相机监控（VideoDisplayWidget + VideoMonitorWidget 容器），仅 single 变体使用 |
| `ui/visualization.py` | 时间序列优先、XY轨迹/姿态/实时朝向；两张时间图紧凑8pt左上图例及小样例、保留显隐交互；全局保留完整历史，滑动仅筛选显示；双图X轴同步，按可见范围保存深度/姿态CSV或XLSX，保存画布PNG，清除/重置/保存同行 |
| `ui/keyboard_status.py` | 键盘按键状态面板与特殊功能键处理 |
| `ui/data_recording.py` | 历史持续记录控制面板源码，为保留旧功能未删除；当前主界面不再挂载，实际导出由时间序列页的按钮完成 |
| `controllers/base.py` | 键盘尾鳍控制与500–2500μs胸鳍直设/QE；保留输入不被定时器抢写，新增外部胸鳍归属门闩，PID占用时屏蔽QE/直设并同步合成PWM |
| `controllers/depth.py` | 原单闭环PID数学、参数持久化、限幅/超时及公共PID参数页；保留旧键盘组合类作兼容回归，新UI由depth_axis.py独立复用，不再把深度类型当成航向类型 |
| `controllers/xbox.py` | 双尾鱼 Xbox 控制器：直接调用 Windows XInput（不依赖 pygame），50 Hz 轮询；LT/RT 以无符号 8 位值连续映射 0～100%；左摇杆前半圆连续控制方向，进入后半圆保持进入前的尾鳍状态，重新进入前半圆时偏置按两个尾摆周期过渡；LT 连续加速，启停与加速同样按两个周期平滑；Y/A 匀速调胸鳍、RT 提速；Xbox 控制成功启用后长震 600 ms，X/B 紧停短震 250 ms，断连立即停尾但不震动；页面显示输入、尾鳍参数、胸鳍 PWM 与估算角度 |
| `xbox_params.json` | Xbox 控制参数：LT 松开/全按时的频率和摆幅端点、最大转向量、基础偏置、相位差、摇杆/扳机死区、胸鳍范围与普通/RT 调节速度 |
| `communication/base.py` | 通信抽象基类（FishState/ControlCommand/FishCommunicationInterface） |
| `communication/socket_client.py` | 双尾/单尾 TCP 控制客户端（9999，JSON 行协议）：state 回推走状态回调（遥测 + IMU 欧拉角并入 FishState.orientation 实时驱动姿态图），depth 推送装入 FishState.depth 供时间序列图，兼容旧版单尾鱼组合格式 |
| `communication/ssh_ros.py` | SSH 执行 ROS 命令的辅助（旧链路备用） |
| `data/recorder.py` | 历史持续传感器/控制数据记录器（CSV + metadata），当前主界面不调用 |
| `utils/graphics_exporter.py` | 历史全图导出器，当前时间序列 PNG 导出改由 `ui/visualization.py` 实现 |
| `catkin_ws_in_fish/` | 单尾鱼（orangepi ROS1）机载脚本母本：`camera_stream_server.py`（9998 视频流+机上录制）、`socket_server.py`（9999 控制+传感器推送）、launch 与部署说明 |
| `tests/test_ui_state_machine.py` | 主连接、控制锁定、Xbox 模式接入和无手柄拒绝启用、视频确认状态、失败重试、侧栏默认值与持久化的离线回归测试 |
| `tests/test_last_connection.py` | 12项地址记忆隔离测试：重开/跨进程、双鱼体隔离、失败不覆盖、坏记录回退、档案同步，不接真实网络 |
| `tests/test_xbox_controller.py` | Xbox 前半圆转向、后半圆保持及跨侧偏置过渡、两个周期启停、LT/RT 全量程无符号读取、LT 连续加速、Y/A/RT 胸鳍调节、启用成功长震、X/B 紧停短震和无手柄拒绝激活的离线回归测试 |
| `tests/test_visualization_time_modes.py` | 全局/滑动/幂等/双图时间轴/可见范围CSV/XLSX，页签顺序默认值、图例名称/尺寸/紧凑/锚定及点击显隐回归 |
| `ref/verify_time_series_layout.py` | 真Windows合成曲线窗口，1200/760尺寸检查图例锚定、输出PNG/CSV，验证个人JSON散列保持；无网络或硬件 |
| `tests/test_depth_controller.py` | PID 数学、参数锁、中位与限幅、方向切换、键盘并行控制和断流回中测试 |
| `docs/2026-10-13-ui-state-machine-design.md` | 本次 UI 状态机的状态、门闩、幂等规则和验证边界 |
| `docs/2026-10-21-npz-selection-plan.md` | 本地最终NPZ选择、独立来源绑定和事务式切换的实现计划 |
| `docs/2026-10-21-npz-selection.md` | 环境文件选择步骤、必需字段、尺寸限制、重连/重开规则及离线验证摘要 |
| `docs/2026-10-22-control-no-wheel.md` | 左侧数字参数禁滚轮的操作规则、覆盖范围、验证结果和可复现步骤 |
| `docs/2026-10-23-independent-control-axes.md` | 新控制栏布局、控制组合/执行器归属、启停/紧停/断链、验证与复现边界 |
| `docs/plans/2026-10-23-independent-control-axes.md` | 解耦实施计划及单出口架构决策，含故障策略与验收步骤 |
| `docs/XBOX_CONTROL_GUIDE.md` | Xbox 蓝牙连接检查、按键映射、参数含义、安全操作顺序和首次水池联调步骤 |
| `docs/README.md` | docs 文档目录逐文件索引 |
| `Change_log.md` / `TODO.md` | 变更记录与待办 |
| `fps_compare/`、`records/`、`temp_scripts/`、`image.png` | 历史测试素材与一次性脚本（非运行依赖） |

## UI 状态机与安全交互

左侧键盘、深度/PID和Xbox控制页所有数字输入框均禁用滚轮改值，包括获得焦点后也不例外。
鼠标停在参数输入框或数字文本上滚动，仍滚动左侧页面；点击输入框后可用键盘上下箭头、
输入框旁上下按钮或直接输入数字修改。“应用/保存/设定”流程不变；未启动的控制通道参数置灰，启动成功后开放编辑。
详见[数字输入防误滚说明](docs/2026-10-22-control-no-wheel.md)。

启动时按鱼体版本分别恢复最后一次成功连接的IP和端口，不自动连接或启用控制。
连接成功立即保存；失败、只编辑或选档案不覆盖记录。缺失/坏记录回退原档案或默认值，
不改connections.json顺序。旧版没有此记录，更新后先成功连接一次，之后启动即恢复。
详见[地址记忆说明](docs/2026-10-21-last-connection.md)。

双尾鱼页面采用严格依赖关系：`主控制连接 → 视频/深度服务连接 → 摄像头确认开启 → 录制`。
下一级只能在上一级真实就绪后操作；主连接断开会自动撤销控制、锁定视频和深度页，并停止相关
记录。TCP 工作线程的 `running` 只表示线程生命周期，不再冒充“已经连接”。连接中再次点击断开
会设置取消标记；旧线程没有退出前不会启动第二次连接。

双尾鱼航向和深度通道各自运行时锁定自己的类型；停用航向后可更换键盘/Xbox而不关闭PID。
航向只输出尾鳍，深度PID启动后独占胸鳍；单独关闭PID将最后合成的胸鳍指令值交给手动控制，
不会恢复旧手动值。全部停止/断链/关闭撤销两路并停尾回安全1500μs；Xbox X/B或手柄断开同样撤销两路，
但保持当时胸鳍指令。重连默认两路关闭。单尾版本仍为原单一键盘路径。
当前规则见 `docs/2026-10-23-independent-control-axes.md`；10月13日旧互斥模式文档仅保留历史说明。

## Xbox 控制

Xbox 控制只在“双尾双目鱼”页面出现。电脑先通过蓝牙连接并唤醒手柄，再连接机器鱼；在“航向控制”
中选择“Xbox 控制”，确认实时状态显示“手柄：已连接”后才能勾选“启动航向控制”；成功启用后，
手柄双电机长震 600 ms 作为确认，未检测到手柄或启用失败时不震动。左摇杆前半圆的
角度连续决定转向；进入后半圆不会倒退或停机，而是保持越过边界前一刻的尾鳍频率、摆幅和偏置。
若沿后半圆从最左侧转到最右侧，重新进入前半圆时，尾鳍偏置会在两个当前摆动周期内连续过渡，
不会从左极限突变到右极限。只有摇杆进入中心死区才触发平滑停止。LT 从松开到全按在普通档和
加速档参数间连续插值；启动、LT 加速和中心回中停止均使用两个尾摆周期的平滑过程。

深度控制未启动时，Y 增大胸鳍 PWM，A 减小胸鳍 PWM，RT提高调节速度；PID启动后手动胸鳍屏蔽，尾鳍/方向/LT仍有效。LT/RT 的完整
物理行程都线性显示为 0～100%。X 或 B 会绕过平滑过程，立即发送零尾鳍摆幅、保持当时胸鳍指令，
让当前手柄双电机短震 250 ms，并关闭航向和深度两路；手柄断开执行停尾路径但不震动。紧停后
必须确认摇杆回中，并在 UI 中分别重新勾选需要的通道。页面显示的胸鳍角度由 500–2500 μs 线性
换算为 0–180°，是指令估算值，不是位置传感器反馈。完整操作见 `docs/XBOX_CONTROL_GUIDE.md`。

## 深度闭环控制

深度闭环只在启动时选择“双尾双目鱼”后出现，不会启动双目测距。反馈量来自控制连接
`9999` 已有的 WF5803 融合深度，并使用深度页面同一个零点：
`控制深度 = fused - zero_offset`，单位始终为 cm。**水面为 0，水下为正数，越深数值越大**；
例如目标深度 20 cm 应填写 `20 cm`。

操作顺序：

1. 先连接机器鱼，确认“深度”页面持续显示有效数值；需要相对水面控制时先完成零点标定。
2. 左侧下方“深度控制”选择“单闭环PID”；上方“航向控制”独立选择键盘或Xbox，不再强制键盘。
3. 未启动时参数置灰。确认当前保存参数与实验条件安全后，勾选“启动深度控制”，按已保存参数启动；PID不依赖航向是否启动，等待启动后的新深度样本。
4. 启动成功后直接填写目标深度、Kp/Ki/Kd、中位脉宽、最小/最大脉宽等，点击“应用并保存参数”，无需额外解锁。参数文件只保存在本机，不上传 Git。
5. 需要尾鳍运动时独立勾选“启动航向控制”，对应参数才可编辑。PID期间QE/Y/A/RT等手动胸鳍不生效。
   单独停深度控制时从最后合成的PWM交回手动；仅停航向时PID继续。需全部停止请点常驻的“全部停止”。

首次下水默认按“目标更深时减小脉宽”输出，目标 15 cm，Kp=20，Ki=Kd=0，中位 1500 μs，
输出限制 1300–1700 μs。若鱼体响应方向相反，应先停止并确认执行器安全，参数只在对应控制启动时可编辑；
安全条件下修改“输出方向”为“目标更深时增大脉宽”并应用。Kp/Ki/Kd 均允许输入负值；通常建议增益保持正值，只用“输出方向”
选择执行器极性，避免“负增益 + 反向输出”发生两次反转。深度数据超过 0.5 秒未更新时，控制器清空 PID 状态并把胸鳍回到中位；
全部停止、紧停及通信断开具有最高优先级；已新增并联深度/俯仰双环，两种模式均在Pico计算且周期可调。
旧版 `negative_down_v1` 或未记录坐标约定的 `depth_pid_params.json` 会在加载时安全迁移：保留 PID 增益与脉宽范围，但将目标恢复为 15 cm、输出方向恢复为“目标更深时减小脉宽”，防止旧的反向参数被继续使用。

## 双尾鱼 TCP 协议（pico 侧由 pico_stereo + gs_bridge 实现）

历史视频/测距（旧9998，depth_node；以下RANGE_ON不是新界面操作）：

```
服务端->地面站: [4字节大端长度][1字节类型][数据]
  0xFF = JPEG：当前纯显示为 1280x720 原生单目帧；保留的测距模式为 1280x960 处理画布
  0xFE = UTF-8 JSON（{"type":"measurement","layout":"raw_single",...,"fps":..}
                     / {"type":"measurement","D":..,"Z":..,"X":..,"Y":..,"disp":..,"valid":..,"fps":..}
                     / {"type":"point_set","u":..,"v":..} / {"type":"pong"} / {"type":"error"}）
地面站->服务端: 文本行
  SET_POINT u v   点击测距（u,v 为左校正图像素坐标）
  RANGE_ON / RANGE_OFF   启动/停止板上测距程序（纯视频回传 <-> 测距模式）
  CAM_ON / CAM_OFF 开关板上摄像头（一键启动默认不开相机，板上回 {"type":"camera"} 确认）
  GET_STATE       查询板上真实状态（回 {"type":"node_state",...}，UI 连接时自动调用）
  PING            探活
```

**当前回传内容**（测距关闭时）：两路相机画面上下排布（各 640x480，canvas 640x960，
约 15~20 FPS，gamma 提亮），测点/视差/距离读数在点击"启动测距"后加入画布。

**保存视频**：双目页绿色“开始录制”按钮开始录制、红色“停止录制”结束，右侧显示实际时长/写帧数；单尾页原“保存视频”保留。停止后弹出
文件对话框选择保存位置与文件名（**仅支持 mp4**，mp4v 编码；取消则存到
records/ 下按时间戳命名）。板上相机曝光/增益需在 v4l2-ctl 预设好
（depth_node 已自动设置，室内默认 exposure_absolute=1300 + gain=120）。

## 图像增强对比页

双尾鱼模式下中央区域新增第三个标签页 `图像增强对比`。页面把同一视频帧的原图和增强图
左右等宽排列，不提供可拖动分隔线；窗口尺寸变化时两侧自动同步调整。增强处理在独立线程
中进行，队列只保留最新帧；
处理速度低于采集速度时主动丢弃旧帧，优先保证实时预览延迟不会持续累积。

- 实时模式：复用 `StereoFishCameraWidget.single_frame_ready`的电脑端单目帧，不再建立第二条9998连接。
- Mock 模式：页面内点击“加载 Mock 视频”，选择本地 mp4/avi/mov/mkv 并循环播放。
- 布局约束：左右视频窗固定等宽，使用自定义绘制画布而不是 `QLabel.setPixmap()`；画布只在
  布局已经分配的矩形内等比例绘图，视频原始分辨率不会参与页面尺寸计算。较长的状态文字
  和 Mock 文件名不会参与页面最小宽度计算，鼠标悬停可查看完整内容。
- 增强方法：传统图像增强、UIEC²-Net、U-shape Transformer、Ucolor、
  LightUcolorRetinex 或不处理。前三个开源网络已经接入并可选择；LightUcolorRetinex 在最终
  结构和权重确定前保持禁用。
- 传统模式：水下综合增强、CLAHE 局部对比度、Gamma 明暗校正和灰度世界白平衡。
  水下综合增强按“灰度世界→CLAHE→Gamma→饱和度→对比度”的固定顺序处理；单项模式
  只启用自身真正使用的高级参数。
- 参数：增强强度是所有已实现方法外层的原图混合比例；Gamma、对比度、饱和度和
  CLAHE 只属于传统方法。浑浊水体、清水、偏蓝绿色、低照度均明确标为“示例预设”，
  仅在水下综合增强中显示，尚未使用课题组真实水下数据完成标定。
- 处理区域：实时单目流默认处理整张画面；“仅旧双目画布上半部”只用于兼容历史 1280×960 素材。
- 输出：单画面放大/截图、左右对比截图、左右对比 MP4 录像、增强参数 JSON，以及
  输入/输出 FPS、处理耗时、丢弃旧帧数等实时指标。

“开始保存对比视频”会先要求选择 `.mp4` 路径；录像内容为严格同一时刻的原图在左、增强图
在右，并带 `ORIGINAL` / `ENHANCED` 标记。再次点击“停止并保存视频”后，后台线程会写完
录像队列并关闭文件，然后显示实际帧数、视频时长和录像队列丢帧数。编码使用 `mp4v`，
录像声明帧率取当前增强输出帧率且最高 25 FPS，避免增强处理略慢于输入时造成明显快放。

调试时也可以在启动前用环境变量指定 Mock 视频；程序会自动切到增强对比页：

```powershell
$env:GROUNDSTATION_MOCK_VIDEO = 'D:\桌面\1632b6b4313f804820195bfe22956b48.mp4'
python main.py
Remove-Item Env:GROUNDSTATION_MOCK_VIDEO
```

启动后选择“双尾双目鱼”。Mock 播放期间暂不显示 Pico 实时帧，点击“停止 Mock”后自动恢复
使用现有 Pico 单目视频流。`仅旧双目画布上半部（兼容）`用于 1280×960 历史测距画布，只增强上半部
左右校正图，保留下半部视差伪彩与测距叠加的原始含义。

### 三个开源网络的本机部署

默认从 `C:\Users\yiiixw\Documents\ChatGPT\图像增强\baseline` 读取 UIEC²-Net 与
U-shape 源码/权重；目录改变时，在启动前设置：

```powershell
$env:GROUNDSTATION_BASELINE_ROOT = '你的\baseline\绝对路径'
```

当前 `fish_ui_gpu` 由原 `pytorch` 环境克隆，保留 PyTorch 2.7.1+cu128，再安装 PyQt5、
pyqtgraph 与 ONNX Runtime。重建环境时使用下列顺序；ONNX Runtime GPU 构建与 CUDA 12.4
依赖必须同时固定，NumPy 固定 1.26.4 以兼容现有 SciPy：

```powershell
conda create -n fish_ui_gpu --clone pytorch
conda run -n fish_ui_gpu python -m pip install PyQt5==5.15.10 pyqtgraph==0.13.7
conda install -n fish_ui_gpu --override-channels -c defaults `
  'onnxruntime=1.22.2=py310h5bbf1a5_0_cuda' 'cuda-cupti=12.4.127' 'numpy=1.26.4' -y
conda install -n fish_ui_gpu -c conda-forge nomkl 'libblas=*=*openblas' -y
conda list -n fish_ui_gpu llvm-openmp   # 若能列出该包，再执行下一行
conda remove -n fish_ui_gpu llvm-openmp -y
```

最后两步用于避免 ONNX Runtime 的 `libomp.dll` 与 PyTorch 的 `libiomp5md.dll` 同进程冲突。
代码还会在 Ucolor 会话创建前预载 PyTorch CUDA/cuDNN，确保先选 Ucolor、后切换 PyTorch
模型也不会被 Conda CUDA DLL 遮蔽。不要用 `KMP_DUPLICATE_LIB_OK=TRUE` 绕过冲突。

本机 RTX 5060 Laptop GPU、Mock 视频实测如下；这是吞吐参考，不是固定承诺：

| 方法 | 内部输入 | 实测 |
|---|---|---|
| UIEC²-Net | 320×240/目，双目 batch | Mock 约 30 FPS，单次约 23 ms |
| U-shape Transformer | 256×256/目，双目 batch | Mock 约 20.8 FPS，单次约 51 ms |
| Ucolor | 256×256/目，固定 batch=1 | 单目约 305–310 ms（约 3.2 FPS）；双目约 558 ms（约 1.8 FPS） |

Ucolor 首次选择需约 35 秒完成 600 MB 权重加载和 cuDNN 预热，期间状态栏显示“正在加载”；
加载完成前界面保持响应。增强线程永远只保留最新帧，慢模型不会把旧帧排成长队。

控制（9999，gs_bridge）：

```
地面站->板上: {"type":"control","tail_frequency":Hz,"tail_amplitude":rad,
              "tail_offset":rad,"pec_angle":us}   （JSON 行）
板上->地面站: {"type":"state","ack_count":N,"last_command":{...},
              "telemetry":{"cpu_percent":..,"soc_temp_c":..,"mem_used_mb":..,
              "mem_total_mb":..,"cpu_freq_mhz":..},
              "imu":{"roll":rad,"pitch":rad,"yaw":rad}}（2Hz 回推，遥测供底栏、
              IMU 为后备快照；四元数由 gs_bridge 转欧拉角）
              {"type":"imu","sample_id":..,"age_s":..,"roll":..,"pitch":..,"yaw":..}（20Hz主姿态反馈）
              {"type":"depth","raw_1":..,"filtered_1":..,"fused":..}（10Hz，订阅
              /fish/sensors/depth 转发，供深度面板显示/记录）
```

gs_bridge 将 control 翻译为 `fish_interfaces/ActuatorCommand` 发布到
`/fish/control/actuator_command`（限幅见 gs_bridge/gs_bridge_node.py 的 CONTROL_LIMITS）。

## 双尾鱼板上服务启动（pico，root，ros2 launch 方式）

原路径现已默认新视频，保留监控、控制桥、深度传感器、串口桥和IMU。建议setsid nohup后台启动，
UI航向和深度两路先全部停止，服务重启后重新连接。重复启动不多开监控。

```bash
/root/catkin_ws/src/pico_stereo/scripts/start_dual_fish.sh
```

一键脚本 = 加载 ROS2 环境 + `ros2 launch`。launch 文件:
`pico_stereo/launch/stereo_stream.launch.py`（双目传输）、`gs_bridge/launch/gs_bridge.launch.py`
（控制桥）、`pico_stereo/launch/dual_fish_bringup.launch.py`（一键总成，绝对路径引用，
**从源码目录直跑**，不依赖 colcon install 产物）。Ctrl+C 停止全部节点。

注意：源文件 `depth_node.py`/`stereo_lib.py` 已加 `chattr +i` 不可变锁（修改前先
`chattr -i`）。板上另有并行 agent/用户共用节点，其测试前清场（pkill 等）
会停掉服务，重新运行上面的启动脚本即可。

