#include "drv_tuss4470.h"
#include "drv_tuss4470_reg.h"
#include "bsp_tick.h"

/* 清除原校验位，计算使整帧中 1 的个数为奇数的填充值。 */
static uint8_t odd_parity_bit(uint16_t frame)
{
    uint8_t parity = 0U;
    uint8_t bit;
    frame &= 0xFEFFU;
    for (bit = 0U; bit < 16U; ++bit) parity ^= (uint8_t)((frame >> bit) & 1U);
    return (uint8_t)(parity ^ 1U);
}

/* 对收到的 16 位数据求异或，结果为 1 表示通过奇校验。 */
static uint8_t odd_parity_valid(uint16_t frame)
{
    uint8_t parity = 0U;
    uint8_t bit;
    for (bit = 0U; bit < 16U; ++bit) parity ^= (uint8_t)((frame >> bit) & 1U);
    return parity;
}

/* 读改写只更新掩码选中的位，保留同一寄存器的其他配置。 */
static int tuss4470_update_register(const tuss4470_t *device, uint8_t address, uint8_t mask, uint8_t value)
{
    uint8_t current;
    int result = tuss4470_read_register(device, address, &current);
    if (result != 0) return result;
    result = tuss4470_write_register(device, address,
                (uint8_t)((current & (uint8_t)~mask) | (value & mask)));
    if (result != 0) return result;
    /* 写帧的 ERR 只描述上一帧，读回才能检查本次写入及所设置的字段。 */
    result = tuss4470_read_register(device, address, &current);
    if (result != 0) return result;
    return (current & mask) == (value & mask) ? 0 : -8;
}

/* 模式 2 不用芯片的 BURST_PULSE 计数，周期数由板级输出时序限定。 */
static int tuss4470_burst_config_valid(const tuss4470_burst_config_t *config)
{
    return config != 0 && config->drive_voltage_v >= 5U && config->drive_voltage_v <= 20U &&
           config->frequency_hz >= TUSS4470_BURST_MIN_HZ &&
           config->frequency_hz <= TUSS4470_BURST_MAX_HZ &&
           config->pulse_count >= 1U && config->pulse_count <= TUSS4470_BURST_PULSE_MASK &&
           config->duty_permille == 500U;
}

/* 发送帧从高位依次包含读写位、6 位地址、奇校验位和 8 位数据。 */
static int tuss4470_transfer(const tuss4470_t *device, uint8_t address, uint8_t read, uint8_t value, uint8_t *received)
{
    uint16_t tx = (uint16_t)(((uint16_t)(read ? 1U : 0U) << 15) | ((uint16_t)(address & 0x3FU) << 9) | value);
    uint8_t bytes[2];
    uint8_t rx[2] = {0U, 0U};
    int count;

    if ((device == 0) || ((address & 0xC0U) != 0U)) return -1;
    tx |= (uint16_t)odd_parity_bit(tx) << 8;
    bytes[0] = (uint8_t)(tx >> 8);
    bytes[1] = (uint8_t)tx;
    bsp_gpio_write(&device->chip_select, BSP_GPIO_LEVEL_LOW);
    count = bsp_spi_transfer(&device->spi, bytes, rx, 2U);
    bsp_gpio_write(&device->chip_select, BSP_GPIO_LEVEL_HIGH);
    /* 每帧都结束片选并留出高电平间隔，错误退出也保持总线空闲。 */
    bsp_delay_us(2U);
    if (count != 2) return -1;
    /* 先验证整帧，再解释 ERR 和数据，避免把损坏的数据交给调用者。 */
    if (odd_parity_valid((uint16_t)(((uint16_t)rx[0] << 8) | rx[1])) == 0U) return -3;
    /* rx[0] 是返回帧高字节，bit7 对应完整 16 位帧的 bit15 ERR。 */
    if ((rx[0] & TUSS4470_SPI_ERR_MASK) != 0U) return -2;
    if (received != 0) *received = rx[1];
    return 0;
}

int tuss4470_read_register(const tuss4470_t *device, uint8_t address, uint8_t *value)
{
    if (value == 0) return -1;
    /* 手册图 7-10：同一 16 位帧先发送地址，再在低 8 位接收数据。
       延后一帧的是 ERR 状态，不是寄存器数据。 */
    return tuss4470_transfer(device, address, 1U, 0U, value);
}

int tuss4470_write_register(const tuss4470_t *device, uint8_t address, uint8_t value)
{
    uint8_t echoed = 0U;
    int result = tuss4470_transfer(device, address, 0U, value, &echoed);
    if (result != 0) return result;
    /* 图 7-10：写帧低字节回显 W(0)、6 位地址和固定 0，不是寄存器值。 */
    return echoed == (uint8_t)(address << 1) ? 0 : -7;
}

int tuss4470_probe(const tuss4470_t *device, uint8_t *device_id)
{
    uint8_t value = 0U;
    int result = tuss4470_read_register(device, TUSS4470_REG_DEVICE_ID, &value);
    if (result == 0 && value != TUSS4470_DEVICE_ID) result = -5;
    if (device_id != 0) *device_id = value;
    return result;
}

int tuss4470_configure_receiver(const tuss4470_t *device, tuss4470_rx_profile_t profile)
{
    /* 75 kHz 使用带通；600 kHz 等高频信号使用 400 kHz 高通。 */
    int result;
    if (profile == TUSS4470_RX_PROFILE_75KHZ) {
        result = tuss4470_update_register(device, TUSS4470_REG_BPF_CONFIG_1, 0xFFU,
                                          TUSS4470_BPF_75KHZ_CONFIG);
    } else if (profile == TUSS4470_RX_PROFILE_HPF_400KHZ) {
        result = tuss4470_update_register(device, TUSS4470_REG_BPF_CONFIG_1, 0xFFU,
                                          TUSS4470_HPF_400KHZ_CONFIG);
    } else return -1;
    if (result != 0) return result;
    return tuss4470_update_register(device, TUSS4470_REG_DEV_CTRL_2,
                                    TUSS4470_VOUT_SCALE_SEL, 0U);
}

int tuss4470_configure_highpass(const tuss4470_t *device, uint32_t cutoff_hz)
{
    uint8_t config;
    int result;
    if (cutoff_hz == 50000U) config = TUSS4470_HPF_50KHZ_CONFIG;
    else if (cutoff_hz == 100000U) config = TUSS4470_HPF_100KHZ_CONFIG;
    else if (cutoff_hz == 200000U) config = TUSS4470_HPF_200KHZ_CONFIG;
    else if (cutoff_hz == 400000U) config = TUSS4470_HPF_400KHZ_CONFIG;
    else return -9;
    if (device == 0) return -1;
    result = tuss4470_update_register(device, TUSS4470_REG_BPF_CONFIG_1, 0xFFU, config);
    if (result != 0) return result;
    return tuss4470_update_register(device, TUSS4470_REG_DEV_CTRL_2,
                                    TUSS4470_VOUT_SCALE_SEL, 0U);
}

int tuss4470_configure_bandpass(const tuss4470_t *device, uint32_t requested_hz,
                               uint32_t *nominal_hz)
{
    /* TI SLDS251A 表 7-1、7-2：下扩展、出厂微调常规档、上扩展，单位 Hz。 */
    static const uint32_t bandpass_hz[] = {
        27480U, 29440U, 30830U, 31190U, 32650U, 34190U, 35800U, 38810U,
        40640U, 44050U, 45600U, 48860U, 50580U, 52960U, 56750U, 60110U,
        62950U, 66680U, 71440U, 74810U, 79240U, 82030U, 86890U, 92040U,
        97490U, 103270U, 109400U, 114540U, 121330U, 128520U, 134580U, 142550U,
        151010U, 159940U, 167480U, 177410U, 185770U, 196780U, 206050U, 218260U,
        228540U, 244890U, 256430U, 271630U, 284430U, 301280U, 319130U, 338140U,
        353970U, 374950U, 397160U, 408170U, 420700U, 455630U, 472030U, 500000U,
        523560U, 554590U, 587450U, 622230U, 651580U, 690190U, 731090U
    };
    const unsigned int last = sizeof bandpass_hz / sizeof bandpass_hz[0] - 1U;
    const unsigned int factory_start = 8U, factory_end = factory_start + 0x2FU;
    unsigned int index = 0U;
    uint8_t config, trim = 0U;
    int result;

    if (device == 0) return -1;
    if (requested_hz < bandpass_hz[0] || requested_hz > bandpass_hz[last]) return -9;
    /* 索引按频率递增；等距时保留较低档。 */
    while (bandpass_hz[index] < requested_hz) ++index;
    if (index > 0U && requested_hz - bandpass_hz[index - 1U] <= bandpass_hz[index] - requested_hz) --index;

    if (index < factory_start) {
        config = TUSS4470_BPF_FORCE_TRIM;
        trim = (uint8_t)(0x08U + index);
    } else if (index > factory_end) {
        config = TUSS4470_BPF_FORCE_TRIM | 0x2FU;
        trim = (uint8_t)(index - factory_end);
    } else {
        config = (uint8_t)(index - factory_start);
    }
    /* 扩展档先写微调；保留 Q。普通档直接清除强制微调并启用带通。 */
    if (trim != 0U) {
        result = tuss4470_update_register(device, TUSS4470_REG_BPF_CONFIG_2, TUSS4470_BPF_TRIM_MASK, trim);
        if (result != 0) return result;
    }
    result = tuss4470_update_register(device, TUSS4470_REG_BPF_CONFIG_1, 0xFFU, config);
    if (result != 0) return result;
    result = tuss4470_update_register(device, TUSS4470_REG_DEV_CTRL_2, TUSS4470_VOUT_SCALE_SEL, 0U);
    if (result == 0 && nominal_hz != 0) *nominal_hz = bandpass_hz[index];
    return result;
}

int tuss4470_prepare_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config)
{
    uint8_t status = 0U;
    uint32_t started;
    int result;

    if (device == 0 || !tuss4470_burst_config_valid(config)) return -1;

    /* 先恢复空闲，再设置 IO 模式和 VDRV 目标。低 4 位以 5 V 为起点；
       VDRV_CTRL_MASK 同时清除 HI_Z，保留充电电流选择。VPWR 必须高于目标。 */
    result = tuss4470_stop_burst(device);
    if (result != 0) return result;
    result = tuss4470_update_register(device, TUSS4470_REG_DEV_CTRL_3,
                                      TUSS4470_IO_MODE_MASK, TUSS4470_IO_MODE_2);
    if (result != 0) return result;
    result = tuss4470_update_register(device, TUSS4470_REG_VDRV_CTRL, TUSS4470_VDRV_CTRL_MASK,
                                      (uint8_t)(config->drive_voltage_v - 5U));
    if (result != 0) return result;

    /* 轮询 VDRV_READY，超时交由 App 记录失败阶段。 */
    started = bsp_tick_get_ms();
    do {
        result = tuss4470_read_register(device, TUSS4470_REG_DEV_STAT, &status);
        if (result != 0) return result;
        if ((status & TUSS4470_VDRV_READY) != 0U) break;
        bsp_delay_ms(1U);
    } while ((uint32_t)(bsp_tick_get_ms() - started) < 100U);
    if ((status & TUSS4470_VDRV_READY) == 0U) return -4;

    /* 清预驱动和半桥位以选择全桥直驱；模式 2 忽略低 6 位的计数配置。 */
    return tuss4470_update_register(device, TUSS4470_REG_BURST_PULSE,
                                    TUSS4470_BURST_DRIVE_MODE_MASK,
                                    TUSS4470_BURST_FULL_BRIDGE_DIRECT);
}

int tuss4470_trigger_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config)
{
    int result;
    if (device == 0 || device->clock_burst == 0 ||
        !tuss4470_burst_config_valid(config)) return -1;
    /* BSP 处理两路启动边沿，随后从 OUTA 高、OUTB 低相位输出完整周期。 */
    result = device->clock_burst(&device->io1, &device->io2, config->frequency_hz,
                                 config->pulse_count);
    /* 端口已保持末相位并结束 Burst；此处仅作异常时的空闲电平兜底。 */
    (void)tuss4470_stop_burst(device);
    return result;
}

int tuss4470_start_burst(const tuss4470_t *device, const tuss4470_burst_config_t *config)
{
    int result;
    if (device == 0 || device->clock_burst == 0) return -1;
    result = tuss4470_prepare_burst(device, config);
    return result != 0 ? result : tuss4470_trigger_burst(device, config);
}

int tuss4470_stop_burst(const tuss4470_t *device)
{
    if (device == 0) return -1;
    bsp_gpio_write(&device->io1, BSP_GPIO_LEVEL_HIGH);
    bsp_gpio_write(&device->io2, BSP_GPIO_LEVEL_HIGH);
    return 0;
}

int tuss4470_check_burst(const tuss4470_t *device, uint8_t *status)
{
    int result = tuss4470_read_register(device, TUSS4470_REG_DEV_STAT, status);
    /* 状态寄存器为只读；仅奇校验失败时重读一次，不重发脉冲。 */
    if (result == -3) {
        bsp_delay_ms(1U);
        result = tuss4470_read_register(device, TUSS4470_REG_DEV_STAT, status);
    }
    if (result != 0) return result;
    /* 模式 2 不做脉冲个数诊断；保留原始状态，只以驱动脉冲超时判故障。 */
    return (*status & TUSS4470_DRV_PULSE_FLT) == 0U ? 0 : -6;
}


