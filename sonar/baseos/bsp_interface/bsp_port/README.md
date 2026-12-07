# BSP HAL 端口

普通 GPIO、SPI、Tick 和 UART 端口复用本地 `stm32baseos/baseos/bsp_interface/bsp_port` 实现。声呐工程另包含以下 STM32F103RCT6 端口能力：

| 文件 | 用途 |
| --- | --- |
| `bsp_adc_dma_port.c` | ADC1 DMA 事件转发、F103 校准、TIM8 采样触发启停和 DMA 故障注入测试 |
| `bsp_gpio_burst_port.c` | IO2 先保持高再拉低 PC6/IO1；IO2 首个下降沿启动 Burst，输出指定完整周期数；末下降沿后保持低半周期，先拉高 IO1 结束发射，再恢复 IO2 |

`bsp_gpio_burst_port.c` 使用 STM32 GPIO 寄存器和 DWT 周期计数器，以保持脉冲边沿时序；这是 BSP 端口实现，Driver 只通过 `bsp_gpio_clock_burst()` 调用。更换 MCU、定时器或 CubeMX 引脚分配时，需要对应调整该端口和 `board/dawo_sonar/board.c` 的资源映射。

Keil 工程由 `MDK-ARM/sonar.uvprojx` 引用本目录中的端口源文件。当前只做代码接入，脉冲末相位和 ADC 采样时序仍需上板实测确认。
