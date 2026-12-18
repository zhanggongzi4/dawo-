#include "board.h"
#include "bsp_gpio_burst.h"

const tuss4470_t g_board_tuss4470 = {
    {BSP_SPI_ID_2},             /* 公共 BSP 将该编号映射到 CubeMX 的 SPI2。 */
    {BSP_GPIO_PORT_B, 1U << 12}, /* PB12 软件片选，低有效。 */
    {BSP_GPIO_PORT_C, 1U << 6},  /* PC6 接 IO1，空闲时为高电平。 */
    {BSP_GPIO_PORT_B, 1U << 0}, /* PB0 接 IO2，普通推挽输出。 */
    bsp_gpio_clock_burst        /* BSP 输出模式 2 双路时序；Driver 不依赖 STM32 寄存器。 */
};

/* PA1，CubeMX ADC1_IN1。 */
const bsp_adc_dma_t g_board_echo_adc = {BSP_ADC_DMA_ID_1};
const bsp_adc_dma_t g_board_ntc_adc = {BSP_ADC_DMA_ID_2};

/* PA9/PA10，CubeMX USART1。 */
const bsp_uart_t g_board_sonar_uart = {BSP_UART_ID_1};
