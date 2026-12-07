#include "bsp_adc_dma.h"
#include "bsp_port_hal.h"

#ifdef HAL_ADC_MODULE_ENABLED

/* 复用 BaseOS 的 DMA 事件分发；本工程使用 TIM8 触发 ADC1。 */
/* 每个 ADC 仅保存一个 DMA 回调；HAL 回调负责按句柄转发。 */
typedef struct
{
    bsp_adc_dma_t adc;
    bsp_adc_dma_callback_t callback;
    void *user_data;
} bsp_adc_dma_entry_t;

static bsp_adc_dma_entry_t g_adc_dma_entries[] = {
    { { BSP_ADC_DMA_ID_1 }, 0, 0 },
    { { BSP_ADC_DMA_ID_2 }, 0, 0 },
    { { BSP_ADC_DMA_ID_3 }, 0, 0 }
};

/* 将 BSP ADC 编号映射到 CubeMX 生成的 ADC 句柄。 */
static ADC_HandleTypeDef *bsp_adc_dma_resolve(bsp_adc_dma_id_t id)
{
    switch (id)
    {
    case BSP_ADC_DMA_ID_1:
        return BSP_PORT_WEAK_HANDLE_DEFINED(hadc1) ? &hadc1 : 0;
    case BSP_ADC_DMA_ID_2:
        return BSP_PORT_WEAK_HANDLE_DEFINED(hadc2) ? &hadc2 : 0;
    case BSP_ADC_DMA_ID_3:
        return BSP_PORT_WEAK_HANDLE_DEFINED(hadc3) ? &hadc3 : 0;
    default:
        return 0;
    }
}

/* 查找保存指定 ADC 回调的上下文。 */
static bsp_adc_dma_entry_t *bsp_adc_dma_find_entry(bsp_adc_dma_id_t id)
{
    uint32_t index;

    for (index = 0U; index < (sizeof(g_adc_dma_entries) / sizeof(g_adc_dma_entries[0])); ++index)
    {
        if (g_adc_dma_entries[index].adc.id == id)
        {
            return &g_adc_dma_entries[index];
        }
    }

    return 0;
}

/* 从 HAL 句柄反查 BSP ADC 回调上下文。 */
static bsp_adc_dma_entry_t *bsp_adc_dma_find_entry_by_handle(ADC_HandleTypeDef *handle)
{
    uint32_t index;

    for (index = 0U; index < (sizeof(g_adc_dma_entries) / sizeof(g_adc_dma_entries[0])); ++index)
    {
        if (bsp_adc_dma_resolve(g_adc_dma_entries[index].adc.id) == handle)
        {
            return &g_adc_dma_entries[index];
        }
    }

    return 0;
}

/* 在 HAL DMA 回调中转发事件，应用回调必须保持极短。 */
static void bsp_adc_dma_dispatch(ADC_HandleTypeDef *handle, bsp_adc_dma_event_t event)
{
    bsp_adc_dma_entry_t *entry = bsp_adc_dma_find_entry_by_handle(handle);

    if ((entry != 0) && (entry->callback != 0))
    {
        entry->callback(&entry->adc, event, entry->user_data);
    }
}

/* 本工程使用 STM32F1 HAL 的 ADC 校准接口，BSP 对上统一返回 0/-1。 */
int bsp_adc_dma_calibrate(const bsp_adc_dma_t *adc)
{
    ADC_HandleTypeDef *handle;

    if (adc == 0)
    {
        return -1;
    }

    handle = bsp_adc_dma_resolve(adc->id);
    if (handle == 0)
    {
        return -1;
    }

    return HAL_ADCEx_Calibration_Start(handle) == HAL_OK ? 0 : -1;
}

/* 每个逻辑 ADC 只保存一个上层回调，重复注册会替换原回调。 */
int bsp_adc_dma_register_callback(const bsp_adc_dma_t *adc,
                                  bsp_adc_dma_callback_t callback,
                                  void *user_data)
{
    bsp_adc_dma_entry_t *entry;

    if (adc == 0)
    {
        return -1;
    }

    entry = bsp_adc_dma_find_entry(adc->id);
    if (entry == 0)
    {
        return -1;
    }

    entry->callback = callback;
    entry->user_data = user_data;
    return 0;
}

/* TIM8 产生首个采样触发前，ADC 和普通模式 DMA 必须已就绪。 */
int bsp_adc_dma_start(const bsp_adc_dma_t *adc, uint16_t *samples, uint32_t sample_count)
{
    ADC_HandleTypeDef *handle;

    if ((adc == 0) || (adc->id != BSP_ADC_DMA_ID_1) || (samples == 0) ||
        (sample_count == 0U) || (sample_count > UINT16_MAX))
    {
        return -1;
    }

    handle = bsp_adc_dma_resolve(adc->id);
    if ((handle == 0) || (handle->DMA_Handle == 0) ||
        (HAL_DMA_GetState(handle->DMA_Handle) != HAL_DMA_STATE_READY))
    {
        return -1;
    }

    if (HAL_ADC_Start_DMA(handle, (uint32_t *)samples, sample_count) != HAL_OK)
    {
        return -1;
    }

    __HAL_TIM_SET_COUNTER(&htim8, 0U);
    if ((HAL_DMA_GetState(handle->DMA_Handle) != HAL_DMA_STATE_BUSY) ||
        (HAL_TIM_Base_Start(&htim8) != HAL_OK))
    {
        (void)bsp_adc_dma_stop(adc);
        return -1;
    }
    return 0;
}

/* 停止指定 ADC 的 HAL DMA 采集。 */
int bsp_adc_dma_stop(const bsp_adc_dma_t *adc)
{
    ADC_HandleTypeDef *handle;
    HAL_StatusTypeDef timer_status;

    if ((adc == 0) || (adc->id != BSP_ADC_DMA_ID_1))
    {
        return -1;
    }

    handle = bsp_adc_dma_resolve(adc->id);
    if (handle == 0)
    {
        return -1;
    }

    timer_status = HAL_TIM_Base_Stop(&htim8);
    return (HAL_ADC_Stop_DMA(handle) == HAL_OK && timer_status == HAL_OK) ? 0 : -1;
}

/* 同时读取 ADC 和关联 DMA 的错误位。 */
int bsp_adc_dma_get_error(const bsp_adc_dma_t *adc, uint32_t *adc_error, uint32_t *dma_error)
{
    ADC_HandleTypeDef *handle;

    if ((adc == 0) || (adc_error == 0) || (dma_error == 0))
    {
        return -1;
    }

    handle = bsp_adc_dma_resolve(adc->id);
    if (handle == 0)
    {
        return -1;
    }

    *adc_error = handle->ErrorCode;
    *dma_error = (handle->DMA_Handle != 0) ? handle->DMA_Handle->ErrorCode : 0U;
    return 0;
}

/* 以下三个 HAL 回调统一按 ADC 句柄转发到已注册的 BSP 回调。 */
void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef *hadc)
{
    bsp_adc_dma_dispatch(hadc, BSP_ADC_DMA_EVENT_HALF);
}

void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
    bsp_adc_dma_dispatch(hadc, BSP_ADC_DMA_EVENT_COMPLETE);
}

void HAL_ADC_ErrorCallback(ADC_HandleTypeDef *hadc)
{
    bsp_adc_dma_dispatch(hadc, BSP_ADC_DMA_EVENT_ERROR);
}

void bsp_adc_dma_test_irq_enable(int enabled)
{
    if (enabled) {
        HAL_NVIC_ClearPendingIRQ(DMA1_Channel1_IRQn);
        HAL_NVIC_EnableIRQ(DMA1_Channel1_IRQn);
    } else {
        HAL_NVIC_DisableIRQ(DMA1_Channel1_IRQn);
    }
}

#endif
