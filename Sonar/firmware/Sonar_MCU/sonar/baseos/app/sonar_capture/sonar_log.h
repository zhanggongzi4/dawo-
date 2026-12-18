#ifndef DAWO_SONAR_LOG_H
#define DAWO_SONAR_LOG_H

#include <stdint.h>

extern volatile uint32_t g_sonar_log_drop_count;

/* 创建日志队列，须在创建发送任务前调用。成功返回 0。 */
int sonar_log_init(void);
/* CubeMX 发送任务入口调用，从日志队列取数据并启动 USART DMA。 */
void sonar_report_task(void *argument);
/* 从任务提交一行 UTF-8 日志。支持 %s、%d、%u、%lu、%lX、%02X。 */
void sonar_log(const char *format, ...);
/* 将 DMA 自检交给独占串口的发送任务，阻塞到自检结束。 */
int sonar_test_uart_dma(void);

#endif
