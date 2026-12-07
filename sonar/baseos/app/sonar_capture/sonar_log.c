#include "sonar_log.h"
#include "board.h"
#include "cmsis_os2.h"
#include "sonar_uart_port.h"
#include "feature_config.h"

#include <stdarg.h>
#include <string.h>

#define SONAR_LINE_SIZE 256U
#define UART_TIMEOUT_MS 50U

typedef struct {
    osThreadId_t test_caller;
    char text[SONAR_LINE_SIZE];
} sonar_log_message_t;

static osMessageQueueId_t s_log_queue;
static uint8_t s_uart_fault;
#if APP_SONAR_TEST_ENABLE
static int s_uart_test_result;
#endif
volatile uint32_t g_sonar_log_drop_count;
volatile uint32_t g_sonar_uart_timeout_count;
volatile int g_sonar_uart_last_error;
volatile bsp_uart_tx_stats_t g_sonar_uart_tx_stats;

static int sonar_report_write(const char *line)
{
    bsp_uart_tx_stats_t before;
    bsp_uart_tx_stats_t after;
    uint32_t started = osKernelGetTickCount();
    uint32_t length = (uint32_t)strlen(line);

    if (s_uart_fault != 0U) return -3;
    (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &before);
    if (bsp_uart_write_dma(&g_board_sonar_uart, line, length) != (int)length) return -1;
    while (bsp_uart_tx_dma_busy(&g_board_sonar_uart) != 0) {
        if (osKernelGetTickCount() - started >= UART_TIMEOUT_MS) {
            ++g_sonar_uart_timeout_count;
            if (bsp_uart_abort_tx(&g_board_sonar_uart) != 0) s_uart_fault = 1U;
            return -2;
        }
        osDelay(1U);
    }
    (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &after);
    return after.done == before.done + 1U && after.error == before.error ? 0 : -1;
}

#if APP_SONAR_TEST_ENABLE
static int test_uart_on_report_task(void)
{
    bsp_uart_tx_stats_t before;
    bsp_uart_tx_stats_t after;
    int rc;

    (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &before);
    rc = sonar_report_write("【串口自检】测试行一\r\n");
    if (rc == 0) rc = sonar_report_write("【串口自检】测试行二\r\n");
    (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &after);
    g_sonar_uart_tx_stats = after;
    sonar_log("【串口自检】两行测试：DMA半传输=%lu，DMA全传输=%lu，发送完成=%lu",
              (unsigned long)(after.half - before.half), (unsigned long)(after.full - before.full),
              (unsigned long)(after.done - before.done));
    if (after.half - before.half != 2U || after.full - before.full != 2U ||
        after.done - before.done != 2U) rc = -1;
    if (rc == 0) {
        before = after;
        sonar_uart_test_irq_enable(0);
        rc = sonar_report_write("【串口自检】完成中断超时用例\r\n");
        sonar_uart_test_irq_enable(1);
        (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &after);
        rc = rc == -2 && after.half == before.half + 1U &&
             after.full == before.full + 1U && after.done == before.done ? 0 : -2;
    }
    if (sonar_report_write(rc == 0 ? "【串口自检】半传输、全传输、发送完成及超时恢复均通过\r\n"
                                  : "【串口自检】计数或超时验证失败，请查看观察窗口\r\n") != 0) rc = -3;
    return rc;
}
#endif

void sonar_report_task(void *argument)
{
    sonar_log_message_t message;
    bsp_uart_tx_stats_t stats;
    (void)argument;
    g_sonar_uart_last_error = sonar_report_write("【发送】串口已就绪，波特率=115200，编码=UTF-8\r\n");
    for (;;) {
        if (osMessageQueueGet(s_log_queue, &message, 0, osWaitForever) != osOK) continue;
#if APP_SONAR_TEST_ENABLE
        if (message.test_caller != 0) {
            s_uart_test_result = test_uart_on_report_task();
            (void)osThreadFlagsSet(message.test_caller, 2U);
        } else
#endif
        {
            g_sonar_uart_last_error = sonar_report_write(message.text);
        }
        (void)bsp_uart_get_tx_stats(&g_board_sonar_uart, &stats);
        g_sonar_uart_tx_stats = stats;
    }
}

int sonar_log_init(void)
{
    s_log_queue = osMessageQueueNew(8U, sizeof(sonar_log_message_t), 0);
    return s_log_queue != 0 ? 0 : -1;
}

void sonar_log(const char *format, ...)
{
    sonar_log_message_t message;
    va_list args;
    char *out = message.text;
    const char *const limit = out + sizeof(message.text) - 3U;

    message.test_caller = 0;
    va_start(args, format);
    /* MDK-Lite 的链接上限内仅保留日志用到的格式：字符串及整数。 */
    while (*format != '\0' && out < limit) {
        if (*format != '%') {
            *out++ = *format++;
        } else {
            ++format;
            if (*format == 's') {
                const char *value = va_arg(args, const char *);
                while (*value != '\0' && out < limit) *out++ = *value++;
                if (*value != '\0') break;
            } else {
                char digits[10];
                uint32_t count = 0U;
                uint32_t value;
                uint32_t width = 0U;
                unsigned int base;
                int wide;

                if (*format == '0' && format[1] == '2') {
                    width = 2U;
                    format += 2;
                }
                wide = *format == 'l';
                if (wide) ++format;
                base = *format == 'X' ? 16U : 10U;
                if (*format == 'd') {
                    int number = va_arg(args, int);
                    if (number < 0) *out++ = '-';
                    value = number < 0 ? 0U - (uint32_t)number : (uint32_t)number;
                } else if (*format == 'u' || *format == 'X') {
                    value = wide ? (uint32_t)va_arg(args, unsigned long) : va_arg(args, unsigned int);
                } else {
                    break;
                }
                do {
                    digits[count++] = "0123456789ABCDEF"[value % base];
                    value /= base;
                } while (value != 0U);
                while (count < width) digits[count++] = '0';
                if ((uint32_t)(limit - out) < count) break;
                while (count != 0U) *out++ = digits[--count];
            }
            ++format;
        }
    }
    va_end(args);
    if (*format == '\0') {
        *out++ = '\r';
        *out++ = '\n';
        *out = '\0';
        if (osMessageQueuePut(s_log_queue, &message, 0, 0) == osOK) return;
    }
    /* 多个任务可提交日志，保证溢出计数准确。 */
    (void)osKernelLock();
    ++g_sonar_log_drop_count;
    (void)osKernelUnlock();
}

#if APP_SONAR_TEST_ENABLE
int sonar_test_uart_dma(void)
{
    sonar_log_message_t message = {0};
    message.test_caller = osThreadGetId();
    (void)osThreadFlagsClear(2U);
    if (osMessageQueuePut(s_log_queue, &message, 0, 300U) != osOK) return -1;
    if ((osThreadFlagsWait(2U, osFlagsWaitAny, 500U) & osFlagsError) != 0U) return -2;
    return s_uart_test_result;
}
#endif
