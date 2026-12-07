#include "bsp_uart.h"
#include "bsp_port_hal.h"
#include "sonar_uart_port.h"

#include <string.h>

#ifdef HAL_UART_MODULE_ENABLED

#define BSP_UART_WRITE_TIMEOUT_MS 1000U
#define BSP_UART_DMA_TX_BUFFER_SIZE 256U
#define BSP_UART_IDLE_RX_BUFFER_SIZE 64U

/* UART收发上下文：同时保留普通单字节RX和TO_IDLE批量RX所需的缓存。 */
typedef struct
{
    bsp_uart_t uart;
    bsp_uart_rx_callback_t callback;
    void *user_data;
    uint8_t rx_byte;
    volatile uint8_t tx_busy;
    uint8_t idle_rx_buffer[BSP_UART_IDLE_RX_BUFFER_SIZE];
    bsp_uart_rx_mode_t rx_mode;
    volatile bsp_uart_tx_stats_t tx_stats;
} bsp_uart_rx_entry_t;

/* 当前声呐工程只配置 USART1，共用端口逻辑只为该实例分配空间。 */
static bsp_uart_rx_entry_t g_uart_rx_entries[] = {
    { { BSP_UART_ID_1 } },
};

/* F103 的常规 SRAM 可供 DMA 访问。 */
static uint8_t g_uart_tx_buffer[BSP_UART_DMA_TX_BUFFER_SIZE];

static bsp_uart_rx_entry_t *bsp_uart_find_entry_by_handle(UART_HandleTypeDef *handle);
static void bsp_uart_port_tx_complete(UART_HandleTypeDef *handle);
static void bsp_uart_port_error(UART_HandleTypeDef *handle);

/* 将 BSP UART 编号映射到 CubeMX 生成的 UART 句柄。 */
static UART_HandleTypeDef *bsp_uart_resolve(bsp_uart_id_t id)
{
    return id == BSP_UART_ID_1 && BSP_PORT_WEAK_HANDLE_DEFINED(huart1) ? &huart1 : 0;
}

/* 按 BSP UART 编号查找收发上下文。 */
static bsp_uart_rx_entry_t *bsp_uart_find_entry(bsp_uart_id_t id)
{
    unsigned int index;

    for (index = 0U; index < (sizeof(g_uart_rx_entries) / sizeof(g_uart_rx_entries[0])); ++index)
    {
        if (g_uart_rx_entries[index].uart.id == id)
        {
            return &g_uart_rx_entries[index];
        }
    }

    return 0;
}

static uint8_t *bsp_uart_get_tx_buffer(bsp_uart_id_t id)
{
    return id == BSP_UART_ID_1 ? g_uart_tx_buffer : 0;
}

/* 按注册时选择的模式启动逐字节接收或空闲事件批量接收。 */
static int bsp_uart_start_rx_it(bsp_uart_rx_entry_t *entry)
{
    UART_HandleTypeDef *handle;
    HAL_StatusTypeDef status;

    if (entry == 0)
    {
        return -1;
    }

    handle = bsp_uart_resolve(entry->uart.id);
    if (handle == 0)
    {
        return -1;
    }
    if (entry->rx_mode == BSP_UART_RX_MODE_TO_IDLE_IT)
    {
        status = HAL_UARTEx_ReceiveToIdle_IT(handle, entry->idle_rx_buffer,
                                             BSP_UART_IDLE_RX_BUFFER_SIZE);
    }
    else
    {
        status = HAL_UART_Receive_IT(handle, &entry->rx_byte, 1U);
    }
    return ((status == HAL_OK) || (status == HAL_BUSY)) ? 0 : -1;
}

int bsp_uart_deinit(const bsp_uart_t *uart)
{
    UART_HandleTypeDef *handle;
    bsp_uart_rx_entry_t *entry;

    if (uart == 0)
    {
        return -1;
    }

    handle = bsp_uart_resolve(uart->id);
    entry = bsp_uart_find_entry(uart->id);
    if ((handle == 0) || (entry == 0) || (entry->tx_busy != 0U))
    {
        return -1;
    }

    (void)HAL_UART_AbortReceive(handle);
    return (HAL_UART_DeInit(handle) == HAL_OK) ? 0 : -1;
}

int bsp_uart_init(const bsp_uart_t *uart, uint32_t baud_rate)
{
    UART_HandleTypeDef *handle;
    bsp_uart_rx_entry_t *entry;

    if ((uart == 0) || (baud_rate == 0U))
    {
        return -1;
    }

    handle = bsp_uart_resolve(uart->id);
    entry = bsp_uart_find_entry(uart->id);
    if ((handle == 0) || (entry == 0))
    {
        return -1;
    }

    handle->Init.BaudRate = baud_rate;
    if (HAL_UART_Init(handle) != HAL_OK)
    {
        return -1;
    }

    entry->tx_busy = 0U;
    if ((entry->callback != 0) && (bsp_uart_start_rx_it(entry) != 0))
    {
        return -1;
    }
    return 0;
}

int bsp_uart_get_baud_rate(const bsp_uart_t *uart, uint32_t *baud_rate)
{
    UART_HandleTypeDef *handle;

    if ((uart == 0) || (baud_rate == 0))
    {
        return -1;
    }

    handle = bsp_uart_resolve(uart->id);
    if ((handle == 0) || (handle->Init.BaudRate == 0U))
    {
        return -1;
    }

    *baud_rate = handle->Init.BaudRate;
    return 0;
}

int bsp_uart_set_baud_rate(const bsp_uart_t *uart, uint32_t baud_rate)
{
    uint32_t current_baud_rate;

    if ((bsp_uart_get_baud_rate(uart, &current_baud_rate) != 0) ||
        (baud_rate == 0U))
    {
        return -1;
    }
    if (current_baud_rate == baud_rate)
    {
        return 0;
    }
    if (bsp_uart_deinit(uart) != 0)
    {
        return -1;
    }
    return bsp_uart_init(uart, baud_rate);
}

/* 阻塞式发送。 */
int bsp_uart_write(const bsp_uart_t *uart, const void *data, uint32_t size)
{
    UART_HandleTypeDef *handle;

    if ((uart == 0) || (data == 0) || (size == 0U))
    {
        return 0;
    }

    if (size > 0xFFFFU)
    {
        return -1;
    }

    handle = bsp_uart_resolve(uart->id);
    if (handle == 0)
    {
        return -1;
    }

    return (HAL_UART_Transmit(handle,
                              (uint8_t *)data,
                              (uint16_t)size,
                              BSP_UART_WRITE_TIMEOUT_MS) == HAL_OK) ? (int)size : -1;
}

/* 异步发送：有 DMA 时使用 DMA，否则退回 TX 中断。 */
int bsp_uart_write_dma(const bsp_uart_t *uart, const void *data, uint32_t size)
{
    UART_HandleTypeDef *handle;
    bsp_uart_rx_entry_t *entry;
    uint8_t *tx_buffer;
    HAL_StatusTypeDef status;

    if ((uart == 0) || (data == 0) || (size == 0U))
    {
        return 0;
    }

    if ((size > BSP_UART_DMA_TX_BUFFER_SIZE) || (size > 0xFFFFU))
    {
        return -1;
    }

    handle = bsp_uart_resolve(uart->id);
    entry = bsp_uart_find_entry(uart->id);
    if ((handle == 0) || (entry == 0))
    {
        return -1;
    }
    tx_buffer = bsp_uart_get_tx_buffer(entry->uart.id);
    if (tx_buffer == 0)
    {
        return -1;
    }

    if (entry->tx_busy != 0U)
    {
        return 0;
    }

    memcpy(tx_buffer, data, (size_t)size);
    entry->tx_busy = 1U;
    if (handle->hdmatx != 0)
    {
        status = HAL_UART_Transmit_DMA(handle, tx_buffer, (uint16_t)size);
    }
    else
    {
        status = HAL_UART_Transmit_IT(handle, tx_buffer, (uint16_t)size);
    }
    if (status != HAL_OK)
    {
        entry->tx_busy = 0U;
        return (status == HAL_BUSY) ? 0 : -1;
    }

    return (int)size;
}

/* 查询异步发送是否仍在进行。 */
int bsp_uart_tx_dma_busy(const bsp_uart_t *uart)
{
    bsp_uart_rx_entry_t *entry;

    if (uart == 0)
    {
        return 0;
    }

    entry = bsp_uart_find_entry(uart->id);
    return ((entry != 0) && (entry->tx_busy != 0U)) ? 1 : 0;
}

/* 兼容旧驱动：未指定模式时保持原来的逐字节中断接收。 */
int bsp_uart_register_rx_callback(const bsp_uart_t *uart, bsp_uart_rx_callback_t callback, void *user_data)
{
    return bsp_uart_register_rx_callback_mode(uart, callback, user_data,
                                              BSP_UART_RX_MODE_BYTE_IT);
}

/* 注册接收回调和接收模式；空闲模式仅改变底层收包方式，不改变逐字节回调契约。 */
int bsp_uart_register_rx_callback_mode(const bsp_uart_t *uart,
                                       bsp_uart_rx_callback_t callback,
                                       void *user_data,
                                       bsp_uart_rx_mode_t mode)
{
    bsp_uart_rx_entry_t *entry;
    int ret;

    if ((uart == 0) || (callback == 0) ||
        ((mode != BSP_UART_RX_MODE_BYTE_IT) &&
         (mode != BSP_UART_RX_MODE_TO_IDLE_IT)))
    {
        return -1;
    }

    entry = bsp_uart_find_entry(uart->id);
    if (entry == 0)
    {
        return -1;
    }

    entry->callback = callback;
    entry->user_data = user_data;
    entry->rx_mode = mode;
    ret = bsp_uart_start_rx_it(entry);
    if (ret != 0)
    {
        entry->callback = 0;
        entry->user_data = 0;
        entry->rx_mode = BSP_UART_RX_MODE_BYTE_IT;
    }
    return ret;
}

/*
 * 半双工发送期间接收器可能产生ORE，HAL也可能保留旧的BUSY接收状态。
 * DE切回接收后中止旧请求、清除ORE，再按该UART原有模式重新挂起接收。
 */
int bsp_uart_restart_rx(const bsp_uart_t *uart)
{
    UART_HandleTypeDef *handle;
    bsp_uart_rx_entry_t *entry;

    if (uart == 0)
    {
        return -1;
    }
    handle = bsp_uart_resolve(uart->id);
    entry = bsp_uart_find_entry(uart->id);
    if ((handle == 0) || (entry == 0) || (entry->callback == 0))
    {
        return -1;
    }

    (void)HAL_UART_AbortReceive(handle);
    __HAL_UART_CLEAR_OREFLAG(handle);
    return bsp_uart_start_rx_it(entry);
}

/* 注销接收回调；如之前已注册，则中止当前接收请求。 */
int bsp_uart_unregister_rx_callback(const bsp_uart_t *uart)
{
    UART_HandleTypeDef *handle;
    bsp_uart_rx_entry_t *entry;
    uint8_t was_registered;

    if (uart == 0)
    {
        return -1;
    }

    entry = bsp_uart_find_entry(uart->id);
    if (entry == 0)
    {
        return -1;
    }

    was_registered = (entry->callback != 0) ? 1U : 0U;
    entry->callback = 0;
    entry->user_data = 0;
    entry->rx_mode = BSP_UART_RX_MODE_BYTE_IT;

    handle = bsp_uart_resolve(uart->id);
    if ((was_registered != 0U) && (handle != 0))
    {
        (void)HAL_UART_AbortReceive(handle);
    }

    return 0;
}

/* HAL RX 完成回调：转发字节后继续投递下一次单字节接收。 */
void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
    bsp_uart_rx_entry_t *entry;
    unsigned int index;

    entry = 0;
    for (index = 0U; index < (sizeof(g_uart_rx_entries) / sizeof(g_uart_rx_entries[0])); ++index)
    {
        if (bsp_uart_resolve(g_uart_rx_entries[index].uart.id) == huart)
        {
            entry = &g_uart_rx_entries[index];
            break;
        }
    }

    if (entry == 0)
    {
        return;
    }

    if (entry->rx_mode != BSP_UART_RX_MODE_BYTE_IT)
    {
        return;
    }

    if (entry->callback != 0)
    {
        entry->callback(&entry->uart, entry->rx_byte, entry->user_data);
    }

    if (entry->callback != 0)
    {
        (void)bsp_uart_start_rx_it(entry);
    }
}

/* TO_IDLE模式在空闲或缓冲区满时批量收包，再按原接口逐字节转交上层。 */
void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *huart, uint16_t size)
{
    bsp_uart_rx_entry_t *entry;
    uint16_t index;

    entry = bsp_uart_find_entry_by_handle(huart);
    if ((entry == 0) || (entry->rx_mode != BSP_UART_RX_MODE_TO_IDLE_IT))
    {
        return;
    }
    if (size > BSP_UART_IDLE_RX_BUFFER_SIZE)
    {
        size = BSP_UART_IDLE_RX_BUFFER_SIZE;
    }
    if (entry->callback != 0)
    {
        for (index = 0U; index < size; ++index)
        {
            entry->callback(&entry->uart, entry->idle_rx_buffer[index], entry->user_data);
        }
        (void)bsp_uart_start_rx_it(entry);
    }
}

int bsp_uart_get_tx_stats(const bsp_uart_t *uart, bsp_uart_tx_stats_t *stats)
{
    bsp_uart_rx_entry_t *entry = uart != 0 ? bsp_uart_find_entry(uart->id) : 0;
    if (entry == 0 || stats == 0) return -1;
    *stats = entry->tx_stats;
    return 0;
}

int bsp_uart_abort_tx(const bsp_uart_t *uart)
{
    bsp_uart_rx_entry_t *entry = uart != 0 ? bsp_uart_find_entry(uart->id) : 0;
    UART_HandleTypeDef *handle = uart != 0 ? bsp_uart_resolve(uart->id) : 0;
    if (entry == 0 || handle == 0 || HAL_UART_AbortTransmit(handle) != HAL_OK) return -1;
    entry->tx_busy = 0U;
    return 0;
}

/* 普通模式的 DMA 全传输先于 USART 发送完成，进入 HAL 前读取该事件。 */
void sonar_uart_dma_irq(void)
{
    DMA_HandleTypeDef *dma = huart1.hdmatx;
    if (dma != 0 && __HAL_DMA_GET_IT_SOURCE(dma, DMA_IT_TC) &&
        __HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_TC_FLAG_INDEX(dma)) &&
        !(__HAL_DMA_GET_IT_SOURCE(dma, DMA_IT_HT) &&
          __HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_HT_FLAG_INDEX(dma)))) {
        ++g_uart_rx_entries[0].tx_stats.full;
    }
}

void sonar_uart_test_irq_enable(int enabled)
{
    if (enabled) {
        HAL_NVIC_ClearPendingIRQ(USART1_IRQn);
        HAL_NVIC_EnableIRQ(USART1_IRQn);
    } else {
        HAL_NVIC_DisableIRQ(USART1_IRQn);
    }
}

void HAL_UART_TxHalfCpltCallback(UART_HandleTypeDef *huart)
{
    bsp_uart_rx_entry_t *entry = bsp_uart_find_entry_by_handle(huart);
    if (entry != 0) ++entry->tx_stats.half;
}

/* HAL TX 完成回调：最后一位离开串口后才清除忙状态。 */
void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart)
{
    bsp_uart_port_tx_complete(huart);
}

/* HAL 错误回调：释放 TX 状态，并在需要时恢复 RX 接收。 */
void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
    bsp_uart_port_error(huart);
}

/* 从 HAL 句柄反查 UART 上下文。 */
static bsp_uart_rx_entry_t *bsp_uart_find_entry_by_handle(UART_HandleTypeDef *handle)
{
    unsigned int index;

    for (index = 0U; index < (sizeof(g_uart_rx_entries) / sizeof(g_uart_rx_entries[0])); ++index)
    {
        if (bsp_uart_resolve(g_uart_rx_entries[index].uart.id) == handle)
        {
            return &g_uart_rx_entries[index];
        }
    }

    return 0;
}

/* 发送完成时清除 busy 标志。 */
static void bsp_uart_port_tx_complete(UART_HandleTypeDef *handle)
{
    bsp_uart_rx_entry_t *entry;

    entry = bsp_uart_find_entry_by_handle(handle);
    if (entry != 0)
    {
        ++entry->tx_stats.done;
        entry->tx_busy = 0U;
    }
}

/* 错误发生时清除 busy，并尝试恢复已注册的 RX。 */
static void bsp_uart_port_error(UART_HandleTypeDef *handle)
{
    bsp_uart_rx_entry_t *entry;

    entry = bsp_uart_find_entry_by_handle(handle);
    if (entry != 0)
    {
        ++entry->tx_stats.error;
        entry->tx_busy = 0U;
        if (entry->callback != 0)
        {
            (void)bsp_uart_start_rx_it(entry);
        }
    }
}

#endif
