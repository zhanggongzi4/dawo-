#include "sonar_control_service.h"

static void control_rx(const bsp_uart_t *uart, uint8_t byte, void *user_data)
{
    sonar_control_service_t *service = (sonar_control_service_t *)user_data;
    uint8_t head, next;
    (void)uart;
    if (service == 0) return;
    head = service->rx_head;
    next = (uint8_t)(head + 1U);
    if (next == service->rx_tail) {
        ++service->rx_overflow;
        return;
    }
    service->rx_bytes[head] = byte;
    service->rx_head = next;
}

int sonar_control_service_init(sonar_control_service_t *service,
                               const bsp_uart_t *uart,
                               sonar_control_handler_t handler,
                               void *user_data)
{
    if (service == 0 || uart == 0 || handler == 0) return -1;
    service->uart = uart;
    service->handler = handler;
    service->user_data = user_data;
    service->rx_head = 0U;
    service->rx_tail = 0U;
    service->rx_overflow = 0U;
    sonar_ctrl_parser_init(&service->parser);
    return bsp_uart_register_rx_callback(uart, control_rx, service);
}

int sonar_control_service_poll(sonar_control_service_t *service)
{
    sonar_ctrl_message_t request, reply;
    uint8_t encoded[SONAR_CTRL_MAX_FRAME_BYTES];
    uint16_t length;
    int count = 0;
    int result;
    if (service == 0 || service->uart == 0 || service->handler == 0) return -1;
    for (;;) {
        uint8_t tail = service->rx_tail;
        if (tail == service->rx_head) break;
        service->rx_tail = (uint8_t)(tail + 1U);
        result = sonar_ctrl_parser_push(&service->parser, service->rx_bytes[tail], &request);
        if (result != 1) continue;
        reply.type = SONAR_CTRL_TYPE_REPLY;
        reply.sequence = request.sequence;
        reply.payload_length = 0U;
        result = service->handler(&request, &reply, service->user_data);
        if (result != 0) continue;
        if (sonar_ctrl_encode(&reply, encoded, sizeof(encoded), &length) != 0) continue;
        if (bsp_uart_write(service->uart, encoded, length) != (int)length) return -2;
        ++count;
    }
    return count;
}
