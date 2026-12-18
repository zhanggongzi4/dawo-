#ifndef DAWO_SONAR_CONTROL_SERVICE_H
#define DAWO_SONAR_CONTROL_SERVICE_H

#include "bsp_uart.h"
#include "sonar_control_protocol.h"

typedef int (*sonar_control_handler_t)(const sonar_ctrl_message_t *request,
                                       sonar_ctrl_message_t *reply,
                                       void *user_data);

typedef struct {
    const bsp_uart_t *uart;
    sonar_ctrl_parser_t parser;
    sonar_control_handler_t handler;
    void *user_data;
    volatile uint8_t rx_bytes[256];
    volatile uint8_t rx_head;
    volatile uint8_t rx_tail;
    volatile uint32_t rx_overflow;
} sonar_control_service_t;

int sonar_control_service_init(sonar_control_service_t *service,
                               const bsp_uart_t *uart,
                               sonar_control_handler_t handler,
                               void *user_data);
/* 只能由拥有 UART 发送权的任务调用；会在当前帧发送完成后发送应答。 */
int sonar_control_service_poll(sonar_control_service_t *service);

#endif
