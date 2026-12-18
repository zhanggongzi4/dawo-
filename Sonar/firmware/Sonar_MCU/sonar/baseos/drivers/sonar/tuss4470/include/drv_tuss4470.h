#ifndef DAWO_DRV_TUSS4470_H
#define DAWO_DRV_TUSS4470_H

#include <stdint.h>
#include "bsp_gpio.h"
#include "bsp_spi.h"

/* 板级输出模式 2 的双路非重叠时序；clock_cycles 为完整周期数。 */
typedef int (*tuss4470_clock_burst_t)(const bsp_gpio_t *io1, const bsp_gpio_t *io2,
                                     uint32_t frequency_hz, uint8_t clock_cycles);

/* TUSS4470 驱动所需的板级资源，由 Board 初始化。 */
typedef struct
{
    bsp_spi_t spi;
    bsp_gpio_t chip_select;
    bsp_gpio_t io1;
    bsp_gpio_t io2;
    tuss4470_clock_burst_t clock_burst; /* 只读 SPI 通信 Demo 可留空。 */
} tuss4470_t;

/* 发射参数；周期数由 MCU 限定，驱动电压须结合电路和换能器确认。 */
#define TUSS4470_BURST_MIN_HZ 40000U
#define TUSS4470_BURST_MAX_HZ 1000000U

typedef struct
{
    uint32_t frequency_hz; /* 完整周期频率，40000~1000000 Hz；还须符合板级能力。 */
    uint8_t drive_voltage_v; /* VDRV 目标，5~20 V；VPWR 必须留有调节余量，芯片不升压。 */
    uint8_t pulse_count; /* MCU 输出 1~63 个完整周期；两路 IO 回到双高结束。 */
    uint16_t duty_permille; /* 仅支持 500，表示正负半周期时隙等长，时隙内含死区。 */
} tuss4470_burst_config_t;

typedef enum
{
    TUSS4470_RX_PROFILE_75KHZ = 0,
    /* 600 kHz、1 MHz 等高频回波可用此档，400 kHz 是高通截止频率。 */
    TUSS4470_RX_PROFILE_HPF_400KHZ = 1,
    TUSS4470_RX_PROFILE_1MHZ = TUSS4470_RX_PROFILE_HPF_400KHZ
} tuss4470_rx_profile_t;

/* 以下 API 在主循环/任务上下文串行调用，同一 SPI 总线由调用者独占，不能在 ISR 调用。
   返回 0 成功，-1 参数/传输错误，-2 器件报告上一帧控制器奇校验错误，
   -3 返回帧奇校验失败，-7 写帧地址回显不符。失败时不更新 read 的 *value。 */
int tuss4470_read_register(const tuss4470_t *device, uint8_t address, uint8_t *value);
int tuss4470_write_register(const tuss4470_t *device, uint8_t address, uint8_t value);
/* 探测器件，可选返回读取到的 ID。读到 0xB9 以外的值时返回 -5。 */
int tuss4470_probe(const tuss4470_t *device, uint8_t *device_id);
/* 设置接收滤波及 3.3 V VOUT 量程，并回读配置；-8 表示回读位不符。 */
int tuss4470_configure_receiver(const tuss4470_t *device, tuss4470_rx_profile_t profile);
/* 在 Listen 模式配置指定的高通截止档；仅支持 50/100/200/400 kHz。 */
int tuss4470_configure_highpass(const tuss4470_t *device, uint32_t cutoff_hz);
/* 在 Listen 模式按 Hz 选最近的标称带通档（27480~731090 Hz）。
   越界返回 -9，不访问 SPI；全部回读成功后才更新可选的 nominal_hz。 */
int tuss4470_configure_bandpass(const tuss4470_t *device, uint32_t requested_hz,
                               uint32_t *nominal_hz);
/* 配置 IO_MODE 2、全桥直驱和内部 VDRV 调节；VDRV 就绪超时返回 -4。
   调用前器件须在 Listen 模式；本函数不触发发射。 */
int tuss4470_prepare_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config);
/* 须先 prepare 成功并设置 clock_burst；传入相同配置，阻塞到供钟结束。 */
int tuss4470_trigger_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config);
/* 配置 VDRV；从 OUTA 高、OUTB 低相位开始输出 pulse_count 个完整周期。 */
int tuss4470_start_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config);
/* 将 IO1 和 IO2 恢复到空闲高电平。 */
int tuss4470_stop_burst(const tuss4470_t *device);
/* 发射停止后读取原始 DEV_STAT；模式 2 中 -6 表示驱动脉冲超时。 */
int tuss4470_check_burst(const tuss4470_t *device, uint8_t *status);

#endif


