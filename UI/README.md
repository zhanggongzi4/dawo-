# 智能声呐探鱼器 · Python 串口助手

在 Windows PowerShell 启动程序。首次运行时安装依赖，之后直接执行最后一条命令。

```powershell
Set-Location 'D:\code\kaohe\dawo\new\sonar\UI'
python -m pip install -r requirements.txt
python serial_assistant.py
```

插上 USB 转串口，在左侧点击“刷新”并选择对应的 COM 口，再点“打开串口连接”。声呐固件默认使用 `115200` 波特率、`8` 数据位、`1` 停止位、`None` 校验。单向接收时，将 STM32 的 PA9（USART1_TX）接到 3.3 V USB 转串口的 RX，两端共地。

右上方显示 UTF-8 文本，勾选“十六进制显示”可切换到 HEX。接收区保留最近 64 KiB，左侧显示累计字节数。“保存接收”按原样保存当前缓冲区字节。“清空接收”或打开新连接会重置缓冲区和计数。

收到一帧候选回波时，指标卡显示峰值最大的候选回波。深度卡使用固件上报的距离估计并换算为米，强度卡显示 ADC 峰值。现有固件日志只包含摘要，实际目标大小和原始波形等待下位机提供。点击“注入模拟波形”可以查看合成的 ADC 曲线和演示指标。模拟数据单独标记，不计入串口接收或保存文件。

使用已配对且未占用的虚拟串口做回环验证：

```powershell
python test_serial_assistant.py COM11 COM12
```
