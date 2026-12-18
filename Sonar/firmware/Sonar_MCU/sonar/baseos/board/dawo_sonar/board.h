#ifndef DAWO_SONAR_BOARD_H
#define DAWO_SONAR_BOARD_H

#include "drv_tuss4470.h"
#include "bsp_adc_dma.h"
#include "bsp_uart.h"

/* 板级资源映射，硬件初始化由 CubeMX 和目标端口完成。 */
extern const tuss4470_t g_board_tuss4470;
extern const bsp_adc_dma_t g_board_echo_adc;
extern const bsp_adc_dma_t g_board_ntc_adc;
extern const bsp_uart_t g_board_sonar_uart;

#endif
