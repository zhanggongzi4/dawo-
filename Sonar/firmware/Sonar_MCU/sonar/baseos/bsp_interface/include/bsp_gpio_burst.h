#ifndef DAWO_BSP_GPIO_BURST_H
#define DAWO_BSP_GPIO_BURST_H

#include "bsp_gpio.h"

/* 模式 2 双路 GPIO 时序：空闲双高，发射先正相再反相。
   frequency_hz 为周期频率，cycles 为完整周期数；阻塞至结束，参数错误返回 -1。 */
int bsp_gpio_clock_burst(const bsp_gpio_t *io1, const bsp_gpio_t *io2,
                         uint32_t frequency_hz, uint8_t cycles);
/* 返回本次 Burst 起始附近记录的 ADC DMA 剩余点数。 */
uint16_t bsp_gpio_burst_adc_remaining(void);

#endif
