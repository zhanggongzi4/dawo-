#include "bsp_adc_dma_demo.h"
#include "bsp_tick.h"

/* 为一次约 6.83 ms 的采集留出超时余量。 */
#define ADC_DMA_TIMEOUT_MS 20U

volatile bsp_adc_dma_demo_result_t g_bsp_adc_dma_demo;
uint16_t g_sonar_adc_samples[BSP_ADC_DMA_CAPACITY];
static uint16_t s_window_count;

static const bsp_adc_dma_t *s_adc;
static uint32_t s_started_ms;
static uint32_t s_timeout_ms;
static volatile uint8_t s_complete;
static volatile uint8_t s_error;
static void (*s_notify)(void);

/* 中断只置位，停止采集和样本统计在主循环完成。 */
static void adc_event(const bsp_adc_dma_t *adc, bsp_adc_dma_event_t event, void *context)
{
    (void)adc;
    (void)context;
    if (event == BSP_ADC_DMA_EVENT_HALF) ++g_bsp_adc_dma_demo.half_count;
    if (event == BSP_ADC_DMA_EVENT_COMPLETE) {
        ++g_bsp_adc_dma_demo.full_count;
        s_complete = 1U;
    }
    if (event == BSP_ADC_DMA_EVENT_ERROR) s_error = 1U;
    if (event != BSP_ADC_DMA_EVENT_HALF && s_notify != 0) s_notify();
}

void bsp_adc_dma_demo_set_notify(void (*notify)(void)) { s_notify = notify; }

void bsp_adc_dma_demo_inject_error(void)
{
    adc_event(s_adc, BSP_ADC_DMA_EVENT_ERROR, 0);
}

int bsp_adc_dma_demo_init(const bsp_adc_dma_t *adc)
{
    if (bsp_adc_dma_calibrate(adc) != 0 || bsp_adc_dma_register_callback(adc, adc_event, 0) != 0) {
        g_bsp_adc_dma_demo.state = BSP_ADC_DEMO_INIT_ERROR;
        return -1;
    }
    s_adc = adc;
    return 0;
}

int bsp_adc_dma_demo_start(void)
{
    return bsp_adc_dma_demo_start_with_timeout(ADC_DMA_TIMEOUT_MS);
}

int bsp_adc_dma_demo_start_with_timeout(uint32_t timeout_ms)
{
    return bsp_adc_dma_demo_start_window(timeout_ms, BSP_ADC_DMA_DEMO_SAMPLE_COUNT);
}

int bsp_adc_dma_demo_start_window(uint32_t timeout_ms, uint16_t count)
{
    if (count == 0U || count > BSP_ADC_DMA_CAPACITY) return -1;
    if (s_adc == 0 || timeout_ms == 0U || g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_RUNNING) return -1;
    /* 清除上次结果和事件，保留累计成功次数，DMA 复用原始样本缓冲区。 */
    s_complete = 0U;
    s_error = 0U;
    g_bsp_adc_dma_demo.sample_count = 0U;
    g_bsp_adc_dma_demo.adc_error = 0U;
    g_bsp_adc_dma_demo.dma_error = 0U;
    g_bsp_adc_dma_demo.minimum = 0U;
    g_bsp_adc_dma_demo.maximum = 0U;
    g_bsp_adc_dma_demo.mean = 0U;
    s_started_ms = bsp_tick_get_ms();
    s_timeout_ms = timeout_ms;
    s_window_count = count;
    if (bsp_adc_dma_start(s_adc, g_sonar_adc_samples, count) != 0) {
        uint32_t adc_error = 0U;
        uint32_t dma_error = 0U;
        (void)bsp_adc_dma_get_error(s_adc, &adc_error, &dma_error);
        g_bsp_adc_dma_demo.adc_error = adc_error;
        g_bsp_adc_dma_demo.dma_error = dma_error;
        g_bsp_adc_dma_demo.state = BSP_ADC_DEMO_START_ERROR;
        return -1;
    }
    g_bsp_adc_dma_demo.state = BSP_ADC_DEMO_RUNNING;
    return 0;
}

static void finish(bsp_adc_dma_demo_state_t state)
{
    uint32_t adc_error = 0U;
    uint32_t dma_error = 0U;
    uint32_t sum = 0U;
    uint32_t index;
    uint16_t minimum = UINT16_MAX;
    uint16_t maximum = 0U;

    /* 停止前保留错误位，只有完整且成功停止的采集才发布统计值。 */
    (void)bsp_adc_dma_get_error(s_adc, &adc_error, &dma_error);
    g_bsp_adc_dma_demo.adc_error = adc_error;
    g_bsp_adc_dma_demo.dma_error = dma_error;
    if (bsp_adc_dma_stop(s_adc) != 0) state = BSP_ADC_DEMO_STOP_ERROR;
    if (state == BSP_ADC_DEMO_COMPLETE) {
        for (index = 0U; index < s_window_count; ++index) {
            uint16_t sample = g_sonar_adc_samples[index];
            if (sample < minimum) minimum = sample;
            if (sample > maximum) maximum = sample;
            sum += sample;
        }
        g_bsp_adc_dma_demo.minimum = minimum;
        g_bsp_adc_dma_demo.maximum = maximum;
        g_bsp_adc_dma_demo.mean = (uint16_t)(sum / s_window_count);
        g_bsp_adc_dma_demo.sample_count = s_window_count;
        ++g_bsp_adc_dma_demo.completed_runs;
    }
    g_bsp_adc_dma_demo.state = state;
}

void bsp_adc_dma_demo_poll(void)
{
    if (g_bsp_adc_dma_demo.state != BSP_ADC_DEMO_RUNNING) return;
    /* 同时看到完成和错误时优先记录错误。 */
    if (s_error != 0U) finish(BSP_ADC_DEMO_DMA_ERROR);
    else if (s_complete != 0U) finish(BSP_ADC_DEMO_COMPLETE);
    else if ((uint32_t)(bsp_tick_get_ms() - s_started_ms) >= s_timeout_ms) {
        finish(BSP_ADC_DEMO_TIMEOUT);
    }
}

void bsp_adc_dma_demo_abort(void)
{
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_RUNNING) finish(BSP_ADC_DEMO_ABORTED);
}
