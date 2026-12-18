## sonar_ui2 最新传输配置

sonar_ui2 默认浅水，921600 8N1，线上数据为 V5。0x06 SET_MODE 载荷为 1 字节。取值 1 时为浅水，600 kHz 单频激发、高通 400 kHz 档、500 kS/s、512 点、100 ms 周期。取值 2 时为深水，600 kHz 激发、高通 400 kHz 档、50 kS/s、8192 点、350 ms 周期。只接受 1 和 2，浅水锁定收发。行船抗干扰由上位机在浅水、深水中自动处理。实机用 g_sonar_ui_period_ms 和 g_sonar_ui_overruns 核对周期。沿用原控制应答格式，实际点数和采样率以随后的数据帧头为准。0x04 切回 4096 点调试档。以下 V1 说明适用于 sonar_ui 和旧固件。保留原控制命令，新增组合命令。

V5 在原 15 字节头的 tx_index 之后加入 ntc_adc 小端 u16，随后为 V2 格式的 12 位打包样点。版本号为 5，CRC 包含温度码，整帧 19 + 3 × sample_count / 2 字节。PA4 复用 ADC2_IN4，软件触发，239.5 周期，回波采集结束后取 16 次均值。失败发 0xFFFF。ADC1 仍由 TIM8 触发。旧上位机需同步升级。

旧 V2 帧头沿用 V1 布局，版本字节为 2。连续两个 12 位样点 a、b 组成 a | (b << 12)，按小端写入 3 字节。按实际 sample_count 计算，整帧为 17 + 3 × sample_count / 2 字节。CRC-16/CCITT-FALSE 覆盖版本到压紧后的最后一字节。发送复用 255 字节暂存区。旧 V1 上位机需同步升级。

Keil Watch 中 g_sonar_ui_period_ms 是最近两次任务采集起点间隔，g_sonar_ui_busy_ms 是本轮处理时间。g_sonar_ui_overruns、g_sonar_ui_capture_errors、g_sonar_ui_send_errors 分别累计超时、未进入发送和发送失败次数。g_sonar_ui_sent_frames 为成功发送总数。默认 1 kHz 内核节拍。实际周期受采样时长和通信耗时限制，超时后不补发。

# sonar_ui 下位机：原始 ADC 帧

在 [Keil 工程](../../../MDK-ARM/sonar.uvprojx) 选择 `sonar_ui`；目标是 STM32F103RCT6（Keil 设备名 `STM32F103RC`，STM32F1 HAL），独立输出至 `MDK-ARM/sonar_ui/`。`sonar` 目标继续保留现有日志、回波分析和自检。`sonar_ui` 仅发 V1 二进制帧，串口为 USART1 PA9 TX / PA10 RX，115200 8N1。接收端用 3.3 V TTL 电平并与板子共地。

## 数据流与可复用接口

同一个 RTOS 任务先采集，再发送；采满 4096 点即上传，不依赖是否有回波。调度和现有发射流程在 `app_sonar_capture.c`；采样时钟由 ADC DMA BSP 调整，原始帧继续用 `g_sonar_adc_samples`。`sonar_packet_build()` 只生成帧头和 CRC；`sonar_send_frame()` 复用 UART BSP，依次提交帧头、ADC 字节和 CRC，等每段 USART 完成才提交下一段。不会复制第二份采样数组，不会改写原始样本。以后改变帧格式或更换传输，只需调整对应模块，无需重写发射与采集。

V1 帧：`AA 55` + `01` + `frame_id:u32` + `sample_count:u16` + `sample_rate_hz:u32` + `tx_index:u16` + `4096 × u16 ADC` + `CRC:u16`。所有多字节字段按小端发送。包长 8209 字节，CRC-16/CCITT-FALSE（初始 `0xFFFF`，多项式 `0x1021`，不反射，最终异或 `0`），覆盖偏移 2 到 8206（含首尾），不含同步字和 CRC 自身。`tx_index=0xFFFF` 表示未发射；有发射时，BSP 在**首个非零差分半周期之前**读取 DMA 剩余点数得到近似索引，不是 PB0 的前导使能下降沿。发射参考的剩余偏移留给上位机标定。

失败或采不满不启动发送，帧号仍递增；若串口在一帧途中失败，线路上可能留有截断数据，接收端应按同步字和 CRC 恢复。USART 最后一个字节完成或发送确认中止后，任务才进入下一轮；中止本身失败则停住并等待复位。115200 8N1 的理论发送时间约 0.713 s，实际还包含分段间隙；缩短间隔不会补发，上一帧仍在发送时不会启动新一轮。

## Keil Watch

| 写入项 | 默认值及规则 |
|---|---|
| `g_sonar_ui_burst_enable` | `0`：仅采样；板上条件确认后写 `1`，下一轮发射。复位回 `0`。 |
| `g_sonar_ui_sample_rate_hz` | `600000`，请求范围 `10000–600000` Hz。TIM8 整数分频，帧头填取整到 Hz 的生效频率。非法请求保留上一有效值。 |
| `g_sonar_ui_ping_interval_ms` | `3000`，范围 `1–3600000` ms。按轮起点计算，下一轮读取；非法请求保留上一有效值。 |
| `g_sonar_burst_frequency_hz` / `g_sonar_bpf_center_hz` | 复用现有接口，当前源码默认均为 `100000` Hz；只在发射轮读取。周期数在 `feature_config.h`，默认 8。 |

接收端使用带通模式，按 `g_sonar_bpf_center_hz` 选择最近的标称档。二进制帧格式保持不变，不会在 UART 流中插入文本日志。

只读诊断：`g_sonar_ui_actual_sample_rate_hz`、`g_sonar_ui_actual_ping_interval_ms`、`g_sonar_ui_frame_id`、`g_sonar_ui_sent_frames`、`g_sonar_ui_send_result`（`1` 未发送或发送中，`0` 成功，`-1` 参数无效，`-2` UART 错误，`-3` 超时，`-4` 中止失败）。采集失败查看 `g_sonar_capture.stage/result` 和 `g_bsp_adc_dma_demo`；`result=-109` 表示未能配置任何有效采样率。调试暂停会打断发送时序，单步时不要以截断帧判断线路故障。

## 验证顺序

1. 选择 `sonar_ui` 构建，再保持发射开关为 0 烧录。用二进制接收工具确认帧长、CRC、4096 点、`600000` Hz 和 `tx_index=0xFFFF`，无中文日志混入。另构建 `sonar` 验证保留原日志流程。
2. Watch 写采样率 `300000`、间隔 `4000`，核对有效频率、帧头和轮间隔。分别写 `0` 和 `600001` 验证非法采样率不生效。必要时用调试器关 USART1 IRQ 触发超时（保持 RTOS 和 HAL 时钟运行），检查发送结果、恢复 IRQ 后下一帧是否重新通过 CRC；不要把未发完整的帧当成功帧。
3. 确认硬件后写 `g_sonar_ui_burst_enable=1`，用示波器核对发射，串口检查 `tx_index < 4096` 并保留原始帧。真实回波和测距由上位机用两个已知水深单独验收。

主机侧协议自检位于 `test/sonar_packet_host_test.c`。例如在本目录用主机 C 编译器执行 `cc -std=c99 -I. sonar_packet.c test/sonar_packet_host_test.c -o sonar_packet_test`，再运行生成的程序。Keil 构建、实板串口和实际测距均待验证。

## 收发组合命令

0x05 SET_PROFILE 的载荷为 9 字节，按小端依次存放激发频率 uint32 Hz、模式 uint8（0 带通、1 高通）、接收参数 uint32 Hz。带通接收参数为请求中心，高通接收参数为档位对应的 Hz。应答格式不变，带通回报标称中心。两项均成功后提交，硬件写入失败时禁止后续发射，直到重新成功应用配置。GET_CONFIG 返回软件保存的最后成功配置，不测量物理频响。

TUSS4470 表 7-7 的 BPF_BYPASS 位决定模式。高通 50/100/200/400 kHz 对应 0x10 寄存器值 0x60/0x70/0x40/0x50。100 kHz 带通取 0x10 的 0x10 档，600 kHz 带通取 0xAF 并将 0x11 的低四位设为 3。
