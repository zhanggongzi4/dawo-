# BSP 接口层

本目录沿用本地 `stm32baseos/baseos/bsp_interface` 的分层方式，并针对当前 STM32F103RCT6 声呐板接入所需接口。

```text
bsp_interface/
├── include/   公共 BSP 接口
├── bsp_port/  STM32 HAL 端口实现
└── test/      BSP 功能验证 Demo
```

## 分层约定

- App 通过 BSP 接口使用 GPIO、SPI、UART、Tick 和 ADC DMA。
- Driver 通过 BSP SPI 和板级资源访问 TUSS4470，不直接调用 HAL。
- `bsp_port/` 将公共接口连接到 CubeMX 生成的 STM32 HAL 句柄。当前工程把 F103 所需的 ADC 校准、TIM8 采样触发和有限 GPIO 脉冲输出放在此处，不另建 `target/` 目录。
- `board/dawo_sonar/board.c` 只映射 SPI、GPIO、ADC 和 UART 资源，不负责 HAL 初始化。

ADC DMA Demo 位于 `test/bsp_adc_dma_demo.c`。运行步骤和本板已知限制见 `app/sonar_capture/README.md`。
