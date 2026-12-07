# TUSS4470 SPI 通信验证 Demo

## 基本信息

- 作者：未记录
- 版本号：未单独编号
- 开发日期：2026-11-30
- 驱动开发状态：修订版已通过 Keil 构建和主机模拟验证。2026-11-30 实板 SPI 记录对应此前版本。

## 适用范围

- 外设型号：TUSS4470。
- 已验证 target/board：修订版 `sonar` 工程以 `STM32F103RCT6` 为目标完成编译及链接。此前版本已通过实板 SPI 读通信测试，实板 MCU 型号和板卡版本待确认。
- 理论适配范围：具有相同接线并实现相应 BSP 接口的 STM32F1 工程。本工程固件不作为 GD32F303 的烧录文件。

## 外设说明

- 关键特性：通过 SPI 读取设备 ID `DEVICE_ID`（`0x1D`）和设备状态 `DEV_STAT`（`0x1C`）。
- 关键参数：设备 ID 预期为 `0xB9`；`DEV_STAT` 记录原始值，不要求固定为某个值。
- 规格书/参考资料：TI《TUSS4470 数据手册》；[项目硬件与通信说明](../../../../../TUSS4470_GD32F303通信与硬件总结.md)中的接线及 SPI 协议章节。

## CubeMX 配置要求

- GPIO：PB12 为推挽输出，初始化为高电平，由驱动控制片选。
- SPI：SPI2 全双工主机，Mode 1（CPOL Low、CPHA 2 Edge）、MSB First、8 位、软件 NSS、硬件 CRC 关闭。每个 TUSS4470 帧用两字节发送，片选在两个字节之间保持低电平。
- Clock：APB1 为 36 MHz，SPI2 分频 `/128`，SCK 约为 281.25 kHz。
- Interrupt / DMA：SPI 使用阻塞式传输，不需要 SPI 中断或 DMA。Demo 不启动 PWM 或 ADC。

## 硬件连接

| TUSS4470 信号 | MCU 引脚 | 说明 |
| --- | --- | --- |
| NCS | PB12 | 软件片选，低有效，空闲为高 |
| SCLK | PB13 | SPI2_SCK |
| SDO | PB14 | SPI2_MISO，TUSS4470 输出 |
| SDI | PB15 | SPI2_MOSI，TUSS4470 输入 |
| GND | GND | MCU 和 TUSS4470 共地，按板卡原理图确认供电 |

## 驱动接口

| API | 说明 |
| --- | --- |
| `tuss4470_probe()` | 读取并核对设备 ID |
| `tuss4470_read_register()` | 读取指定寄存器并检查 SPI 帧奇校验 |
| `drv_tuss4470_comm_demo_run()` | 执行一次通信测试，结果写入 `g_tuss4470_comm_demo` |

## 使用示例

板级配置文件 `baseos/board/dawo_sonar/board.c` 提供 `g_board_tuss4470`。当前 `main()` 在 CubeMX 外设初始化完成后进入 App，由 `app_sonar_capture_init()` 调用：

```c
drv_tuss4470_comm_demo_run(&g_board_tuss4470);
```

## 测试代码

- Demo 文件路径：`test/drv_tuss4470_comm_demo.c`、`test/drv_tuss4470_comm_demo.h`（相对于 TUSS4470 驱动目录）。
- 测试入口：`drv_tuss4470_comm_demo_run()`；等待 20 ms 后读取设备 ID，通过后再读取状态寄存器。
- `feature_config` 开关：当前未配置，工程每次复位后执行一次，主循环不重复测试。

## 测试结果

- 测试人：zh。
- 测试时间：2026-11-30。
- 测试板卡：连接 TUSS4470 的实际测试板，MCU 型号和板卡版本待确认。
- 测试步骤：`main()` 调用 `app_sonar_capture_init()`，其中执行 `drv_tuss4470_comm_demo_run()`。函数返回后，通过 Keil 的 Watch 1 查看 `g_tuss4470_comm_demo`。
- 预期结果：`result = 0` 且 `device_id = 0xB9`；`device_status` 显示 `DEV_STAT` 原始值。
- 实际结果：Keil Watch 1 显示 `result = 0x00000000`、`device_id = 0xB9`、`device_status = 0x06`。已有 Keil 构建记录，编译及链接为 `0 Error(s), 0 Warning(s)`。
- 结论：驱动单独调试成功，设备 ID 与预期一致，SPI 帧奇校验通过。`DEV_STAT = 0x06` 同时置位 `PULSE_NUM_FLT` 和 `DRV_PULSE_FLT`，这是发射状态故障标志；本次只读通信 Demo 未验证发射链路。

| `result` | 含义 |
| ---: | --- |
| `1` | 测试尚未完成 |
| `0` | 设备 ID 和状态寄存器均读通 |
| `-1` | BSP 传输失败或参数无效 |
| `-2` | TUSS4470 报告上一帧发送奇校验错误 |
| `-3` | 收到的数据帧奇校验错误 |
| `-5` | 设备 ID 不匹配 |

若测试失败，用逻辑分析仪检查 PB12、SCK、MOSI 和 MISO：PB12 空闲为高，每次拉低期间应有 16 个 SCK 周期。`result` 非零时，不把 `device_status` 当作有效测量值。

2026-12-01 修订版验证：Keil 5.36 重建并链接通过，0 个错误、0 个警告。`test/drv_tuss4470_host_test.c` 使用模拟 BSP 验证同帧读写、校验错误、写回显异常、配置回读不符、VDRV 等待超时和引脚恢复。修订版实板通信和声呐收发待验证。

## 已知限制

- Demo 不写寄存器、不设置 VDRV，也不验证超声发射或 ADC 回波采集。
- ADC 和发射联调使用独立的 App 手动入口，见[声呐采集测试说明](../../../../app/sonar_capture/README.md)。
- 通过 CubeMX 重新生成工程后，应核对 Keil 工程中的 BaseOS 文件组与头文件搜索路径是否仍在。
