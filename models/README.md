# 神经网络模型目录

本目录存放地面站目标识别和图像增强的本地模型产物。权重体积较大，不提交 Git；图像增强源码通过
`GROUNDSTATION_BASELINE_ROOT` 指向外部 `baseline` 目录。

当前路径约定：

| 路径 | 内容 | 生成方式 |
|---|---|---|
| `detection/*.onnx` | 左目 YOLO 检测权重；重开页面时扫描，也可点“选权重…”从其他目录加载 | YOLOv8/11 Detect 导出单输入、单输出、FP32、不含 NMS 的 ONNX |
| `detection/Brackish-v8n.pt`、`detection/Brackish-v8s.pt` | 已核验的六类水下生物模型，直接用 PyTorch 推理 | 已有 Brackish 原始训练检查点，不做格式转换 |
| `detection/*.pt` | 可信自训水下生物模型，首次启用时确认来源 | 标准 Ultralytics YOLOv8/11 Detect 完整检查点，最大 256 MiB |
| `ucolor/ucolor_256.onnx.zip` | Ucolor 256×256、RGB+GDCP 双输入 ONNX 外部张量压缩包 | 运行 `ref/convert_ucolor_to_onnx.py` |
| `ucolor/runtime/` | 解压后的 `__MODEL_PROTO.onnx` 和外部张量文件，供 ONNX Runtime 加载 | 解压上述 zip |

## 当前模型校验值

左目检测的本机示例源自已有的 Brackish 水下六类模型（DetectionBench）。权重来源、训练数据和许可证与地面站代码独立。下列两份 PT 按内容核验免确认，其他生物 PT 首次勾选识别时需确认可信来源。仅成功加载的摘要保存到本机 QSettings 的 `stereo/trusted_biology_sha256`，不按文件名信任。确认来源不代表已通过模型兼容性检查。

PT 支持的水下生物类别包括鱼、小鱼、蟹、虾、水母、海星、海参、贝壳、扇贝、海胆、珊瑚的指定中英文名称。全部类别均须受支持。仅使用 PyTorch 受限加载，不支持纯参数字典、自定义层、分割或其他任务。读取失败请查看系统信息；不要加载来源不明的文件。

| 模型文件 | 字节数 | SHA256 |
|---|---:|---|
| `detection/Brackish-v8n.pt` | 6,308,650 | `4EA0763F8DDDED74CAF177C12866C8000707320B131FD769C796CF97F19EA724` |
| `detection/Brackish-v8s.pt` | 22,579,562 | `2A96029DBBE0477E3CF6DC9F0427D0400037C884FF4D4B4573E4DFE0DE86090B` |
| `detection/Brackish-v8n.onnx` | 12,242,561 | `743E8036A7CD40B18C47A3BB9637E6D4E3F6BBE60D67C525E2E3211392370B9B` |
| `detection/Brackish-v8s.onnx` | 44,727,003 | `2EB0665D5B368CAC74EB4FC0C56CE67A14269E7699737A45884DDB86135C2A88` |
| `UIEC2Net.pth` | 2,145,026 | `C839F9980F3AD99BB397B945DF6F748C0FB64C05D157D3CA853B2524BFF05AFE` |
| `generator_795.pth` | 126,569,949 | `C595C2AA49CD9623D02379B3990AD955C46D65DD3095B2B1C5612744981D8FAE` |
| `ucolor_256.onnx.zip` | 595,704,322 | `5B601D3835094C969DFA22C3D3719F27BB1C56B959ECE1E514DD1BD237A604D1` |

当前 Ucolor 原始 TensorFlow 权重位于
`D:\PycharmProjects\Ucolor_final_model_corrected\checkpoint\coarse_128`。主数据文件
`coarse.model.data-00000-of-00001` 为 629,699,093 字节，SHA256 为
`CF0F8BF430E3239F8BC2776C011C56D1CF390F7E5648563CF685A7FF6D3EDE8D`。

## Ucolor 转换与解压

转换必须在兼容旧 TensorFlow 2.4 的 `ucolor_convert` 环境执行：

```powershell
conda run --no-capture-output -n ucolor_convert python ref\convert_ucolor_to_onnx.py `
  --source 'C:\Users\yiiixw\Documents\ChatGPT\图像增强\baseline\Ucolor' `
  --checkpoint-root 'D:\PycharmProjects\Ucolor_final_model_corrected\checkpoint' `
  --sample-image 'C:\Users\yiiixw\Documents\ChatGPT\图像增强\baseline\Ucolor\resolution_check_256\frame_08s_ucolor.png' `
  --output 'models\ucolor\ucolor_256.onnx.zip'

Expand-Archive -LiteralPath 'models\ucolor\ucolor_256.onnx.zip' `
  -DestinationPath 'models\ucolor\runtime'
```

`tf2onnx` 不支持 TensorFlow 的原生 `RGBToHSV`，转换脚本会换成基础算子等价实现；模型超过
2 GB 的 protobuf 限制，因此使用外部张量 zip。固定图像对齐结果：TensorFlow 与 ONNX 输出
最大像素差 1、平均绝对差 0.020、PSNR 65.08 dB。不能仅凭模型能够加载就视为转换成功。
