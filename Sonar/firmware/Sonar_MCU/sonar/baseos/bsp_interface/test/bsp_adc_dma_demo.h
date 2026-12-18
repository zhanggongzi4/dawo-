#ifndef DAWO_BSP_ADC_DMA_DEMO_H
#define DAWO_BSP_ADC_DMA_DEMO_H

#include "bsp_adc_dma.h"

/* 单次 DMA 采样点数，采满后由主循环停止触发。 */
#define BSP_ADC_DMA_DEMO_SAMPLE_COUNT 4096U
#if defined(APP_SONAR_UI2) && APP_SONAR_UI2
#define BSP_ADC_DMA_CAPACITY 8192U
#else
#define BSP_ADC_DMA_CAPACITY BSP_ADC_DMA_DEMO_SAMPLE_COUNT
#endif

typedef enum {
    BSP_ADC_DEMO_IDLE = 0,
    BSP_ADC_DEMO_RUNNING,
    BSP_ADC_DEMO_COMPLETE,
    BSP_ADC_DEMO_START_ERROR,
    BSP_ADC_DEMO_DMA_ERROR,
    BSP_ADC_DEMO_TIMEOUT,
    BSP_ADC_DEMO_ABORTED,
    BSP_ADC_DEMO_STOP_ERROR,
    BSP_ADC_DEMO_INIT_ERROR
} bsp_adc_dma_demo_state_t;

/* Watch 结果，最小值、最大值和均值均为原始 ADC 码值。 */
typedef struct {
    bsp_adc_dma_demo_state_t state;
    uint32_t sample_count;
    uint32_t completed_runs;
    uint32_t adc_error;
    uint32_t dma_error;
    uint16_t minimum;
    uint16_t maximum;
    uint16_t mean;
    uint32_t half_count;
    uint32_t full_count;
} bsp_adc_dma_demo_result_t;

extern volatile bsp_adc_dma_demo_result_t g_bsp_adc_dma_demo;
/* 完整结果可在采集成功后读取，下次采集会覆盖此缓冲区。 */
extern uint16_t g_sonar_adc_samples[BSP_ADC_DMA_CAPACITY];

/* 初始化并校准；成功返回 0。adc 在整个测试期间必须有效。 */
int bsp_adc_dma_demo_init(const bsp_adc_dma_t *adc);
/* 启动一次采集；已有采集进行中或启动失败时返回 -1。 */
int bsp_adc_dma_demo_start(void);
/* 同 start，按本轮采样窗口指定毫秒超时；timeout_ms 必须非零。 */
int bsp_adc_dma_demo_start_with_timeout(uint32_t timeout_ms);
int bsp_adc_dma_demo_start_window(uint32_t timeout_ms, uint16_t count);
/* 在主循环调用，处理 DMA 事件、超时和统计。 */
void bsp_adc_dma_demo_poll(void);
/* 在主循环中取消未完成的采集。 */
void bsp_adc_dma_demo_abort(void);

/* 可选的中断通知。先记录 DMA 结果，再唤醒采集任务。 */
void bsp_adc_dma_demo_set_notify(void (*notify)(void));
/* 测试专用，复用真实 DMA 错误回调验证清理与重新启动。 */
void bsp_adc_dma_demo_inject_error(void);

#endif
