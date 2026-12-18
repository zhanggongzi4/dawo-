#ifndef DAWO_SONAR_UART_PORT_H
#define DAWO_SONAR_UART_PORT_H

/* 在 USART1 TX 的 DMA 中断中、HAL 清除标志前调用。 */
void sonar_uart_dma_irq(void);
/* 测试专用，控制 USART1 IRQ，TX DMA IRQ 维持原状态。 */
void sonar_uart_test_irq_enable(int enabled);

#endif
