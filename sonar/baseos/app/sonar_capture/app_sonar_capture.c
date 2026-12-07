#include "app_sonar_capture.h"
#include "feature_config.h"
#include "board.h"
#include "bsp_adc_dma_demo.h"
#include "bsp_gpio_burst.h"
#include "drv_tuss4470_comm_demo.h"
#include "bsp_tick.h"
#include "cmsis_os2.h"
#include "sonar_echo.h"
#include "sonar_log.h"

#if SONAR_SAMPLE_COUNT != BSP_ADC_DMA_DEMO_SAMPLE_COUNT
#error ADC sample count mismatch
#endif

#define ADC_FINISHED_FLAG 1U
#define ROUND_INTERVAL_MS 100U
#define CONTINUOUS_INTERVAL_MS 3000U

/* Keil Watch 用这个阶段定位失败位置。失败时保留出错阶段。 */
typedef enum {
    SONAR_IDLE = 0,
    SONAR_ADC_START,
    SONAR_RECEIVER_CONFIG,
    SONAR_VDRV_PREPARE,
    SONAR_BURST_TRIGGER,
    SONAR_BURST_STOP,           /* 保留原 Watch 阶段编号，供钟函数内完成停止。 */
    SONAR_BURST_STATUS,
    SONAR_ADC_WAIT,
    SONAR_COMPLETE,
    SONAR_REQUEST_CHECK
} sonar_stage_t;

typedef struct {
    sonar_stage_t stage;
    int result;                 /* 0 成功，1 执行中，负值为错误码。 */
    int stop_result;            /* 失败回收时停止发射的返回值。 */
    uint8_t device_status;      /* 发射后读回的 DEV_STAT 原始字节。 */
    uint32_t burst_frequency_hz; /* 本轮读取的发射设定，非示波器实测值。 */
} sonar_capture_result_t;

/* Keil Watch 手动写 1 测 ADC，写 2 测整链路。主循环领取后清零。 */
volatile uint8_t g_sonar_capture_request;
volatile sonar_capture_result_t g_sonar_capture;

typedef struct {
    uint32_t number;
    uint16_t tx_index;
    uint8_t test_hold;
} sonar_frame_t;

/* Keil Watch：以十进制 Hz 写入，下一轮发射读取；复位恢复默认值。 */
volatile uint32_t g_sonar_bpf_center_hz = 600000U;       /* TUSS4470 接收带通中心。 */
volatile uint32_t g_sonar_burst_frequency_hz = 600000U; /* PC6/IO1、PB0/IO2 共用频率。 */
static const tuss4470_burst_config_t s_burst = {0U, 12U, 8U, 500U};
static osMessageQueueId_t s_frame_queue;
static osSemaphoreId_t s_adc_buffer;
static osThreadId_t s_capture_task;
static uint32_t s_frame_number;
static uint16_t s_tx_index;
static uint8_t s_stop_failed;
static uint8_t s_vdrv_ready;
volatile uint16_t g_sonar_tx_index;

static const char *stage_name(sonar_stage_t stage)
{
    switch (stage) {
    case SONAR_ADC_START: return "启动采样";
    case SONAR_RECEIVER_CONFIG: return "配置接收";
    case SONAR_VDRV_PREPARE: return "等待驱动就绪";
    case SONAR_BURST_TRIGGER: return "触发发射";
    case SONAR_BURST_STATUS: return "检查发射状态";
    case SONAR_ADC_WAIT: return "等待采样完成";
    case SONAR_COMPLETE: return "采集完成";
    case SONAR_REQUEST_CHECK: return "检查测试请求";
    default: return "空闲";
    }
}

static const char *adc_state_name(bsp_adc_dma_demo_state_t state)
{
    switch (state) {
    case BSP_ADC_DEMO_COMPLETE: return "采样完成";
    case BSP_ADC_DEMO_START_ERROR: return "启动失败";
    case BSP_ADC_DEMO_DMA_ERROR: return "DMA 传输错误";
    case BSP_ADC_DEMO_TIMEOUT: return "采样超时";
    case BSP_ADC_DEMO_STOP_ERROR: return "停止失败";
    case BSP_ADC_DEMO_INIT_ERROR: return "校准或初始化失败";
    case BSP_ADC_DEMO_ABORTED: return "采样中止";
    default: return "未完成";
    }
}

static int run_burst(int with_adc)
{
    tuss4470_burst_config_t burst = s_burst;
    const uint32_t bpf_request_hz = g_sonar_bpf_center_hz;
    uint32_t bpf_nominal_hz = 0U;
    uint16_t remaining;
    int result;

    /* 每轮只读一次 Watch 变量，配置、发射和日志使用同一设定。 */
    burst.frequency_hz = g_sonar_burst_frequency_hz;
    g_sonar_capture.burst_frequency_hz = burst.frequency_hz;
    if (burst.frequency_hz < TUSS4470_BURST_MIN_HZ || burst.frequency_hz > TUSS4470_BURST_MAX_HZ) {
        return -108;
    }

    g_sonar_capture.stage = SONAR_RECEIVER_CONFIG;
    result = tuss4470_configure_bandpass(&g_board_tuss4470, bpf_request_hz, &bpf_nominal_hz);
    sonar_log("【滤波】带通请求=%lu赫兹，标称档=%lu赫兹，结果码=%d",
              (unsigned long)bpf_request_hz, (unsigned long)bpf_nominal_hz, result);
    if (result != 0) return result;

    g_sonar_capture.stage = SONAR_VDRV_PREPARE;
    result = tuss4470_prepare_burst(&g_board_tuss4470, &burst);
    if (result != 0) return result;
    s_vdrv_ready = 1U;

    /* 发射前就开始采 PA1 上的 VOUT 包络，保留发射前后的原始样本。 */
    if (with_adc) {
        g_sonar_capture.stage = SONAR_ADC_START;
        if (bsp_adc_dma_demo_start() != 0) return -104;
        bsp_delay_us(80U);
    }

    /* 模式 2 由 PC6、PB0 交替控制 8 周期，首个差分半周期 OUTA 高。 */
    g_sonar_capture.stage = SONAR_BURST_TRIGGER;
    result = tuss4470_trigger_burst(&g_board_tuss4470, &burst);
    if (result != 0) return result;
    if (with_adc) {
        remaining = bsp_gpio_burst_adc_remaining();
        if (remaining == 0U || remaining > SONAR_SAMPLE_COUNT) return -106;
        s_tx_index = (uint16_t)(SONAR_SAMPLE_COUNT - remaining);
    }

    return 0;
}

static int check_burst_status(void)
{
    uint8_t status = 0U;
    int result;
    g_sonar_capture.stage = SONAR_BURST_STATUS;
    result = tuss4470_check_burst(&g_board_tuss4470, &status);
    g_sonar_capture.device_status = status;
    return result;
}

void app_sonar_capture_init(void)
{
    /* 上电先只读验证 SPI，再校准 ADC 并注册 DMA 事件回调。 */
    drv_tuss4470_comm_demo_run(&g_board_tuss4470);
    (void)bsp_adc_dma_demo_init(&g_board_echo_adc);
    /* 此处只做初始化。循环模式的发射由采集任务处理，手动模式等待请求。 */
    g_sonar_capture_request = 0U;
}

static void sonar_adc_dma_callback(void)
{
    (void)osThreadFlagsSet(s_capture_task, ADC_FINISHED_FLAG);
}

static void clear_capture_result(void)
{
    g_sonar_capture.stage = SONAR_REQUEST_CHECK;
    g_sonar_capture.result = 1;
    g_sonar_capture.stop_result = 0;
    g_sonar_capture.device_status = 0U;
    g_sonar_capture.burst_frequency_hz = 0U;
    s_tx_index = SONAR_NO_TX;
    g_sonar_tx_index = SONAR_NO_TX;
    s_vdrv_ready = 0U;
}

static int wait_for_adc(void)
{
    g_sonar_capture.stage = SONAR_ADC_WAIT;
    (void)osThreadFlagsWait(ADC_FINISHED_FLAG, osFlagsWaitAny, 20U);
    bsp_adc_dma_demo_poll();
    /* HAL 毫秒计数与 RTOS tick 的相位不同，超时边界再等一个 tick。 */
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_RUNNING) {
        osDelay(1U);
        bsp_adc_dma_demo_poll();
        bsp_adc_dma_demo_abort();
    }
    return g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_COMPLETE ? 0 : -105;
}

static void log_adc(uint32_t frame, uint32_t half_before, uint32_t full_before)
{
    sonar_log("【采样】帧=%lu，状态=%s，点数=%lu，半传输=%lu，全传输=%lu，最小=%u，最大=%u，均值=%u，ADC错误=0x%lX，DMA错误=0x%lX",
              (unsigned long)frame, adc_state_name(g_bsp_adc_dma_demo.state),
              (unsigned long)g_bsp_adc_dma_demo.sample_count,
              (unsigned long)(g_bsp_adc_dma_demo.half_count - half_before),
              (unsigned long)(g_bsp_adc_dma_demo.full_count - full_before),
              (unsigned int)g_bsp_adc_dma_demo.minimum, (unsigned int)g_bsp_adc_dma_demo.maximum,
              (unsigned int)g_bsp_adc_dma_demo.mean, (unsigned long)g_bsp_adc_dma_demo.adc_error,
              (unsigned long)g_bsp_adc_dma_demo.dma_error);
}

static int sonar_capture_once(sonar_frame_t *frame, uint8_t request)
{
    uint32_t half_before = g_bsp_adc_dma_demo.half_count;
    uint32_t full_before = g_bsp_adc_dma_demo.full_count;
    int result;

    clear_capture_result();
    (void)osThreadFlagsClear(ADC_FINISHED_FLAG);
    frame->number = ++s_frame_number;
    if (s_stop_failed != 0U) {
        result = -107;
    } else if (request == 1U) {
        g_sonar_capture.stage = SONAR_ADC_START;
        result = bsp_adc_dma_demo_start() == 0 ? 0 : -104;
    } else if (request != 2U) {
        result = -100;
    } else if (APP_SONAR_ENABLE_12V_BURST == 0) {
        result = -101;
    } else if (g_tuss4470_comm_demo.result != 0) {
        result = -102;
    } else if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_INIT_ERROR) {
        result = -104;
    } else {
        result = run_burst(1);
        if (result != 0) {
            /* 先恢复发射脚的空闲电平，再回收仍在运行的 ADC DMA。 */
            if (g_sonar_capture.stage != SONAR_RECEIVER_CONFIG) {
                g_sonar_capture.stop_result = tuss4470_stop_burst(&g_board_tuss4470);
            }
            bsp_adc_dma_demo_abort();
        }
    }
    if (result == 0) result = wait_for_adc();
    /* 等 ADC 收完一帧才走 SPI，避开发射后的瞬态，也不打断回波采集。 */
    if (result == 0 && request == 2U) result = check_burst_status();
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_STOP_ERROR || g_sonar_capture.stop_result != 0) {
        s_stop_failed = 1U;
    }
    if (result == 0) g_sonar_capture.stage = SONAR_COMPLETE;
    g_sonar_capture.result = result;
    frame->tx_index = s_tx_index;
    g_sonar_tx_index = s_tx_index;
    if (request == 2U) {
        sonar_log("【发射】帧=%lu，驱动就绪=%s，配置频率=%lu赫兹，配置周期=%u，状态寄存器=0x%02X，结果码=%d",
                  (unsigned long)frame->number, s_vdrv_ready != 0U ? "是" : "否",
                  (unsigned long)g_sonar_capture.burst_frequency_hz, (unsigned int)s_burst.pulse_count,
                  (unsigned int)g_sonar_capture.device_status, result);
    }
    if (g_sonar_capture.stage == SONAR_ADC_START || g_sonar_capture.stage == SONAR_ADC_WAIT ||
        g_sonar_capture.stage == SONAR_COMPLETE) log_adc(frame->number, half_before, full_before);
    sonar_log("【采集】帧=%lu，模式=%s，阶段=%s，发射点=%d，结果码=%d，停止结果码=%d",
              (unsigned long)frame->number, request == 1U ? "仅采样" : "发射采样",
              stage_name(g_sonar_capture.stage), s_tx_index == SONAR_NO_TX ? -1 : (int)s_tx_index,
              result, g_sonar_capture.stop_result);
    return result;
}

static void report_echoes(uint32_t frame, const sonar_echo_result_t *result)
{
    static const char *const states[] = {"仅采样", "未检出回波", "检出候选回波", "可能截断"};
    uint8_t i;

    sonar_log("【分析】帧=%lu，状态=%s，候选数=%u",
              (unsigned long)frame, states[result->status], (unsigned int)result->count);
    for (i = 0U; i < result->count; ++i) {
        const sonar_echo_t *echo = &result->echoes[i];
        sonar_log("【候选回波】帧=%lu，序号=%u，采样点=%u，距离=%u毫米，峰值=%u，宽度=%u点",
                  (unsigned long)frame, (unsigned int)(i + 1U), (unsigned int)echo->index,
                  (unsigned int)echo->distance_mm, (unsigned int)echo->peak, (unsigned int)echo->width);
    }
}

void sonar_analysis_task(void *argument)
{
    sonar_frame_t frame;
    sonar_echo_result_t result;
    (void)argument;
    for (;;) {
        if (osMessageQueueGet(s_frame_queue, &frame, 0, osWaitForever) != osOK) continue;
#if APP_SONAR_TEST_ENABLE
        if (frame.test_hold != 0U) osDelay(30U);
#endif
        sonar_echo_analyze(g_sonar_adc_samples, frame.tx_index, APP_SONAR_BLANKING_SAMPLES, &result);
        (void)osSemaphoreRelease(s_adc_buffer);
        report_echoes(frame.number, &result);
    }
}

int app_sonar_rtos_init(void)
{
    s_frame_queue = osMessageQueueNew(1U, sizeof(sonar_frame_t), 0);
    s_adc_buffer = osSemaphoreNew(1U, 1U, 0);
    if (s_frame_queue == 0 || s_adc_buffer == 0) return -1;
    return sonar_log_init();
}

#if APP_SONAR_TEST_ENABLE
/* Watch 写入请求值，调度器把分项测试串行交给对应资源的所有者。 */
volatile uint32_t g_sonar_test_request;
volatile int g_sonar_test_result;

static int sonar_test_spi(void)
{
    uint8_t id = 0U;
    int rc = tuss4470_probe(&g_board_tuss4470, &id);
    if (rc == 0) rc = tuss4470_configure_receiver(&g_board_tuss4470, TUSS4470_RX_PROFILE_75KHZ);
    sonar_log("【通信】芯片编号=0x%02X，配置回读=%s，结果码=%d", (unsigned int)id,
              rc == 0 ? "通过" : "失败", rc);
    return rc;
}

static int sonar_test_burst(void)
{
    int rc;
    clear_capture_result();
    rc = APP_SONAR_ENABLE_12V_BURST != 0 && s_stop_failed == 0U ? run_burst(0) : -101;
    if (rc == 0) {
        /* 单次发射自检没有 ADC 采样窗口，单独留出发射后稳定时间。 */
        bsp_delay_ms(1U);
        rc = check_burst_status();
    }
    if (rc != 0 && rc != -101) g_sonar_capture.stop_result = tuss4470_stop_burst(&g_board_tuss4470);
    if (g_sonar_capture.stop_result != 0) s_stop_failed = 1U;
    g_sonar_capture.result = rc;
    sonar_log("【发射自检】阶段=%s，驱动就绪=%s，配置频率=%lu赫兹，配置周期=%u，状态寄存器=0x%02X，结果码=%d",
              stage_name(g_sonar_capture.stage), s_vdrv_ready != 0U ? "是" : "否",
              (unsigned long)g_sonar_capture.burst_frequency_hz, (unsigned int)s_burst.pulse_count,
              (unsigned int)g_sonar_capture.device_status, rc);
    return rc;
}

static int sonar_test_adc_events(void)
{
    sonar_frame_t frame = {0};
    uint32_t half_before = g_bsp_adc_dma_demo.half_count;
    uint32_t full_before = g_bsp_adc_dma_demo.full_count;
    int rc = -1;
    if (osSemaphoreAcquire(s_adc_buffer, 100U) != osOK) return -1;

    if (sonar_capture_once(&frame, 1U) != 0 || g_bsp_adc_dma_demo.half_count != half_before + 1U ||
        g_bsp_adc_dma_demo.full_count != full_before + 1U) goto release;

    rc = -2;
    (void)osThreadFlagsClear(ADC_FINISHED_FLAG);
    if (bsp_adc_dma_demo_start() != 0) goto release;
    bsp_adc_dma_demo_inject_error();
    if (wait_for_adc() != -105 || g_bsp_adc_dma_demo.state != BSP_ADC_DEMO_DMA_ERROR) goto release;
    sonar_log("【采样自检】注入错误后已结束本次采样");

    rc = -3;
    (void)osThreadFlagsClear(ADC_FINISHED_FLAG);
    bsp_adc_dma_test_irq_enable(0);
    if (bsp_adc_dma_demo_start() == 0) (void)wait_for_adc();
    bsp_adc_dma_test_irq_enable(1);
    if (g_bsp_adc_dma_demo.state != BSP_ADC_DEMO_TIMEOUT) goto release;
    sonar_log("【采样自检】屏蔽完成中断后已记录采样超时");
    rc = sonar_capture_once(&frame, 1U);

release:
    bsp_adc_dma_demo_abort();
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_STOP_ERROR) s_stop_failed = 1U;
    (void)osSemaphoreRelease(s_adc_buffer);
    return rc;
}

static int sonar_test_capture(void)
{
    sonar_frame_t frame = {0};
    unsigned int i;
    if (osSemaphoreAcquire(s_adc_buffer, 100U) != osOK) return -1;
    for (i = 0U; i < 10U; ++i) {
        if (sonar_capture_once(&frame, 1U) != 0 || g_bsp_adc_dma_demo.sample_count != SONAR_SAMPLE_COUNT) break;
        osDelay(ROUND_INTERVAL_MS);
    }
    (void)osSemaphoreRelease(s_adc_buffer);
    sonar_log("【采集自检】通过帧数=%u，计划帧数=10", i);
    return i == 10U ? 0 : -1;
}

static int sonar_test_echo_analyze(void)
{
    sonar_echo_result_t result;
    uint16_t i;
    int rc = 0;
    if (osSemaphoreAcquire(s_adc_buffer, 100U) != osOK) return -1;
    for (i = 0U; i < SONAR_SAMPLE_COUNT; ++i) g_sonar_adc_samples[i] = 100U;
    for (i = 55U; i < 80U; ++i) g_sonar_adc_samples[i] = 200U;
    sonar_echo_analyze(g_sonar_adc_samples, 50U, 90U, &result);
    if (result.status != SONAR_NO_ECHO) rc = -1;
    for (i = 850U; i < 860U; ++i) g_sonar_adc_samples[i] = 200U;
    sonar_echo_analyze(g_sonar_adc_samples, 50U, 90U, &result);
    if (result.count != 1U || result.echoes[0].distance_mm != 1000U || result.echoes[0].width != 10U) rc = -2;
    for (i = 890U; i < 900U; ++i) g_sonar_adc_samples[i] = 200U;
    sonar_echo_analyze(g_sonar_adc_samples, 50U, 90U, &result);
    if (result.count != 2U || result.echoes[1].distance_mm != 1050U) rc = -3;
    for (i = 4090U; i < SONAR_SAMPLE_COUNT; ++i) g_sonar_adc_samples[i] = 200U;
    sonar_echo_analyze(g_sonar_adc_samples, 50U, 90U, &result);
    if (result.status != SONAR_ECHO_TRUNCATED || result.count != 3U) rc = -4;
    (void)osSemaphoreRelease(s_adc_buffer);
    report_echoes(0U, &result);
    return rc;
}

static int sonar_test_rtos_init(void)
{
    sonar_frame_t frame = {0U, SONAR_NO_TX, 1U};
    int rc;
    if (osSemaphoreAcquire(s_adc_buffer, 100U) != osOK) return -1;
    if (osMessageQueuePut(s_frame_queue, &frame, 0, 0) != osOK) {
        (void)osSemaphoreRelease(s_adc_buffer);
        return -2;
    }
    rc = osSemaphoreAcquire(s_adc_buffer, 2U) == osErrorTimeout ? 0 : -3;
    if (rc == 0 && osSemaphoreAcquire(s_adc_buffer, 100U) != osOK) return -4;
    (void)osSemaphoreRelease(s_adc_buffer);
    sonar_log("【任务自检】缓冲等待与归还=%s", rc == 0 ? "通过" : "失败");
    return rc;
}

static int sonar_test_report(void)
{
    const sonar_echo_result_t sample = {SONAR_ECHO_FOUND, 1U, {{850U, 1000U, 200U, 10U}}};
    uint32_t dropped = g_sonar_log_drop_count;
    report_echoes(0U, &sample);
    sonar_log("【发送自检】帧=0，状态=模拟失败，阶段=等待采样完成，结果码=-105");
    return dropped == g_sonar_log_drop_count ? 0 : -1;
}

static void dispatch_test(uint32_t request)
{
    int result;
    g_sonar_test_result = 1;
    switch (request) {
    case 1U: result = sonar_test_uart_dma(); break;
    case 2U: result = sonar_test_spi(); break;
    case 3U: result = sonar_test_burst(); break;
    case 4U: result = sonar_test_capture(); break;
    case 5U: result = sonar_test_echo_analyze(); break;
    case 6U: result = sonar_test_report(); break;
    case 7U: result = sonar_test_rtos_init(); break;
    case 8U: result = sonar_test_adc_events(); break;
    default: result = -100; break;
    }
    g_sonar_test_result = result;
    sonar_log("【分项自检】编号=%lu，结果=%s，结果码=%d", (unsigned long)request,
              result == 0 ? "通过" : "失败", result);
}
#endif

void sonar_capture_task(void *argument)
{
    (void)argument;
    s_capture_task = osThreadGetId();
    bsp_adc_dma_demo_set_notify(sonar_adc_dma_callback);
    sonar_log("【任务】采集、分析、发送已启动，测试模式=%s", APP_SONAR_TEST_ENABLE ? "手动" : "循环");
    sonar_log("【通信】上电探测芯片编号=0x%02X，结果码=%d",
              (unsigned int)g_tuss4470_comm_demo.device_id, g_tuss4470_comm_demo.result);
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_INIT_ERROR) log_adc(0U, 0U, 0U);
    for (;;) {
        sonar_frame_t frame = {0};
        uint8_t request;
#if APP_SONAR_TEST_ENABLE
        if (g_sonar_test_request != 0U) {
            uint32_t test = g_sonar_test_request;
            g_sonar_test_request = 0U;
            dispatch_test(test);
        }
#endif
        request = g_sonar_capture_request;
        g_sonar_capture_request = 0U;
        if (request == 0U) {
#if APP_SONAR_TEST_ENABLE
            osDelay(1U);
            continue;
#else
            request = (APP_SONAR_ENABLE_12V_BURST != 0) ? 2U : 1U;
#endif
        }

        if (osSemaphoreAcquire(s_adc_buffer, osWaitForever) == osOK) {
            if (sonar_capture_once(&frame, request) != 0 ||
                osMessageQueuePut(s_frame_queue, &frame, 0, 0) != osOK) {
                (void)osSemaphoreRelease(s_adc_buffer);
            }
        }
        osDelay(APP_SONAR_TEST_ENABLE ? ROUND_INTERVAL_MS : CONTINUOUS_INTERVAL_MS);
    }
}
