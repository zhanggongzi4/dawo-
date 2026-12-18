#ifndef DAWO_SONAR_SEND_H
#define DAWO_SONAR_SEND_H

#include "bsp_uart.h"
#include "feature_config.h"

enum {
    SONAR_SEND_NOT_RUN = 1,
    SONAR_SEND_OK = 0,
    SONAR_SEND_INVALID = -1,
    SONAR_SEND_UART_ERROR = -2,
    SONAR_SEND_TIMEOUT = -3,
    SONAR_SEND_ABORT_FAILED = -4
};

/* 仅由 USART 的独占任务调用。samples 含 count 点，函数返回前不得覆盖。
 * 成功表示末字节已离开 USART；中止失败时调用方必须停止后续采集。 */
int sonar_send_frame(const bsp_uart_t *uart, const uint16_t *samples,
                     uint16_t count, uint32_t frame_id, uint32_t sample_rate_hz, uint16_t tx_index, uint8_t version);

#endif


