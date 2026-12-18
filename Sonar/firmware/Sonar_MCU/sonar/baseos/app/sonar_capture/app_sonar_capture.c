#include "app_sonar_capture.h"
#include "feature_config.h"
#include "board.h"
#include "bsp_adc_dma_demo.h"
#include "bsp_gpio_burst.h"
#include "drv_tuss4470_comm_demo.h"
#include "bsp_tick.h"
#include "cmsis_os2.h"
#if APP_SONAR_UI
#include "sonar_packet.h"
#include "sonar_send.h"
#if APP_SONAR_UI2
#include "sonar_control_service.h"
#include "sonar_runtime_config.h"
#endif
#if SONAR_SAMPLE_COUNT != SONAR_PACKET_SAMPLE_COUNT
#error V1 packet sample count mismatch
#endif
#else
#include "sonar_log.h"
#endif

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
} sonar_frame_t;

/* Keil Watch：以十进制 Hz 写入，下一轮发射读取；复位恢复默认值。 */
volatile uint32_t g_sonar_bpf_center_hz = 600000U;       /* TUSS4470 接收带通中心。 */
volatile uint32_t g_sonar_burst_frequency_hz = 600000U; /* PC6/IO1、PB0/IO2 共用频率。 */
static const tuss4470_burst_config_t s_burst = {0U, 12U, APP_SONAR_BURST_CYCLES, 500U};
#if APP_SONAR_UI
/* Watch 输入只在每轮开始时读取；默认上电发射。 */
volatile uint8_t g_sonar_ui_burst_enable = 1U;
volatile uint32_t g_sonar_ui_sample_rate_hz = APP_SONAR_UI_DEFAULT_SAMPLE_RATE_HZ;
volatile uint32_t g_sonar_ui_ping_interval_ms = APP_SONAR_UI_DEFAULT_INTERVAL_MS;
/* Watch 诊断：因为串口仅发二进制，不在串口打印错误。 */
volatile uint32_t g_sonar_ui_actual_sample_rate_hz;
volatile uint32_t g_sonar_ui_actual_ping_interval_ms;
volatile uint32_t g_sonar_ui_frame_id;
volatile uint32_t g_sonar_ui_sent_frames;
volatile uint32_t g_sonar_ui_capture_errors, g_sonar_ui_send_errors;
volatile uint32_t g_sonar_ui_busy_ms, g_sonar_ui_overruns, g_sonar_ui_period_ms;
volatile int g_sonar_ui_send_result = SONAR_SEND_NOT_RUN;
#if APP_SONAR_UI2
static sonar_runtime_state_t s_runtime_config;
static sonar_control_service_t s_control_service;
static uint8_t s_control_busy;
static uint8_t s_config_fault;
/* 0 保持旧版调试配置，1 交替，2/3 分别固定低频和高频。 */
static uint8_t s_trigger;
static uint8_t s_next_low;
static const sonar_runtime_config_t s_low = {100000U, SONAR_RUNTIME_RX_BANDPASS, 100000U};
static const sonar_runtime_config_t s_mode_defaults = {600000U, SONAR_RUNTIME_RX_HIGHPASS, 400000U};
#endif
#else
static uint8_t s_vdrv_ready;
#endif
static osThreadId_t s_capture_task;
static uint32_t s_frame_number;
static uint32_t s_adc_timeout_ms = 20U;
#if APP_SONAR_UI2
#if DEEP_ADC_POINTS > BSP_ADC_DMA_CAPACITY
#error ADC buffer too small
#endif
static uint16_t s_sample_count = SHALLOW_ADC_POINTS;
#else
#define s_sample_count SONAR_SAMPLE_COUNT
#endif
static uint16_t s_tx_index;
static uint8_t s_stop_failed;
volatile uint16_t g_sonar_tx_index;

#if APP_SONAR_UI2
static uint32_t control_u32(const uint8_t *bytes)
{
    return (uint32_t)bytes[0] | ((uint32_t)bytes[1] << 8) |
           ((uint32_t)bytes[2] << 16) | ((uint32_t)bytes[3] << 24);
}

static void control_put_u32(uint8_t *bytes, uint32_t value)
{
    bytes[0] = (uint8_t)value;
    bytes[1] = (uint8_t)(value >> 8);
    bytes[2] = (uint8_t)(value >> 16);
    bytes[3] = (uint8_t)(value >> 24);
}

static void control_reply(const sonar_ctrl_message_t *request,
                          sonar_ctrl_message_t *reply, uint8_t status)
{
    reply->payload_length = 11U;
    reply->payload[0] = request->type;
    reply->payload[1] = status;
    control_put_u32(&reply->payload[2], s_runtime_config.current.tx_hz);
    reply->payload[6] = s_runtime_config.current.rx_mode;
    control_put_u32(&reply->payload[7], s_runtime_config.current.rx_hz);
}

static int apply_runtime_config(const sonar_runtime_config_t *config,
                                uint8_t *status)
{
    tuss4470_burst_config_t burst = s_burst;
    uint32_t nominal_hz = config->rx_hz;
    int result;

    result = config->rx_mode == SONAR_RUNTIME_RX_BANDPASS
        ? tuss4470_configure_bandpass(&g_board_tuss4470, config->rx_hz, &nominal_hz)
        : tuss4470_configure_highpass(&g_board_tuss4470, config->rx_hz);
    if (result != 0) {
        *status = SONAR_CTRL_STATUS_RX_ERROR;
        return result;
    }
    burst.frequency_hz = config->tx_hz;
    result = tuss4470_prepare_burst(&g_board_tuss4470, &burst);
    if (result != 0) {
        *status = SONAR_CTRL_STATUS_TX_ERROR;
        return result;
    }
    s_runtime_config.current = *config;
    s_runtime_config.current.rx_hz = nominal_hz;
    g_sonar_burst_frequency_hz = config->tx_hz;
    g_sonar_bpf_center_hz = config->rx_mode == SONAR_RUNTIME_RX_BANDPASS ? nominal_hz : 0U;
    *status = SONAR_CTRL_STATUS_OK;
    return 0;
}

static void apply_pending_config(const sonar_runtime_config_t *config, uint8_t *status)
{
    s_config_fault = apply_runtime_config(config, status) == 0 ? 0U : 1U;
}

static int handle_control(const sonar_ctrl_message_t *request,
                          sonar_ctrl_message_t *reply, void *user_data)
{
    sonar_runtime_config_t requested = s_runtime_config.current;
    sonar_runtime_config_t pending;
    uint8_t status = SONAR_CTRL_STATUS_FORMAT_ERROR;
    (void)user_data;
    if (s_control_busy != 0U) {
        control_reply(request, reply, SONAR_CTRL_STATUS_BUSY);
        return 0;
    }
    s_control_busy = 1U;
    if (request->type == SONAR_CTRL_TYPE_GET_CONFIG && request->payload_length == 0U) {
        status = SONAR_CTRL_STATUS_OK;
    } else if (request->type == SONAR_CTRL_TYPE_TRIGGER && request->payload_length == 1U) {
        const uint8_t choice = request->payload[0];
        if (choice < 1U || choice > 3U) {
            status = SONAR_CTRL_STATUS_INVALID_PARAM;
        } else {
            requested = choice == 3U ? s_mode_defaults : s_low;
            apply_pending_config(&requested, &status);
            if (status == SONAR_CTRL_STATUS_OK) {
                s_trigger = choice;
                s_next_low = 1U;
            }
        }
    } else if (request->type == SONAR_CTRL_TYPE_SET_MODE && request->payload_length == 1U) {
        const uint8_t mode = request->payload[0];
        /* 模式编号 1 浅水、2 深水。切换只在帧间生效。 */
        static const struct {
            uint32_t rate;
            uint16_t points;
            uint16_t period_ms;
        } modes[] = {
            {SHALLOW_ADC_FS, SHALLOW_ADC_POINTS, APP_SONAR_UI_DEFAULT_INTERVAL_MS},
            {DEEP_ADC_FS, DEEP_ADC_POINTS, DEEP_INTERVAL_MS}
        };
        if (mode == 0U || mode > sizeof(modes)/sizeof(modes[0]))
            status = SONAR_CTRL_STATUS_INVALID_PARAM;
        else if (bsp_adc_dma_set_sample_rate(&g_board_echo_adc, modes[mode-1U].rate) != modes[mode-1U].rate)
            status = SONAR_CTRL_STATUS_BUSY;
        else {
            requested = (s_trigger == 2U || s_trigger == 1U) ? s_low : s_mode_defaults;
            apply_pending_config(&requested, &status);
            if (status == SONAR_CTRL_STATUS_OK) {
                s_sample_count = modes[mode-1U].points;
                g_sonar_ui_sample_rate_hz = modes[mode-1U].rate;
                g_sonar_ui_ping_interval_ms = modes[mode-1U].period_ms;
            }
        }
    } else if (request->type == SONAR_CTRL_TYPE_SET_RATE && request->payload_length == 4U) {
        /* 只在帧间修改定时器，不改变载波频率。实际采样率随下一帧上报。 */
        uint32_t rate = control_u32(request->payload);
        if (rate < 10000U || rate > 600000U) status = SONAR_CTRL_STATUS_INVALID_PARAM;
        else if (bsp_adc_dma_set_sample_rate(&g_board_echo_adc, rate) == 0U)
            status = SONAR_CTRL_STATUS_BUSY;
        else {
            g_sonar_ui_sample_rate_hz = rate;
            s_sample_count = SONAR_SAMPLE_COUNT;
            g_sonar_ui_ping_interval_ms = APP_SONAR_UI_DEFAULT_INTERVAL_MS;
            status = SONAR_CTRL_STATUS_OK;
        }
    } else if (s_sample_count == SHALLOW_ADC_POINTS &&
               (request->type == SONAR_CTRL_TYPE_SET_TX || request->type == SONAR_CTRL_TYPE_SET_RX ||
                request->type == SONAR_CTRL_TYPE_SET_PROFILE)) {
        status = SONAR_CTRL_STATUS_INVALID_PARAM;
    } else if (request->type == SONAR_CTRL_TYPE_SET_TX && request->payload_length == 4U) {
        requested.tx_hz = control_u32(request->payload);
        if (sonar_runtime_config_validate(&requested) != 0) status = SONAR_CTRL_STATUS_INVALID_PARAM;
        else if (sonar_runtime_config_request(&s_runtime_config, &requested) != 0) {
            status = SONAR_CTRL_STATUS_BUSY;
        } else if (sonar_runtime_config_take(&s_runtime_config, &pending) == 1) {
            /* poll 只在上一轮 ADC 帧发送结束后调用，此处应用待配置不会打断采样。 */
            apply_pending_config(&pending, &status);
        }
    } else if ((request->type == SONAR_CTRL_TYPE_SET_RX && request->payload_length == 5U) ||
               (request->type == SONAR_CTRL_TYPE_SET_PROFILE && request->payload_length == 9U)) {
        /* 同一帧间隙完成收发切换，避免夹入旧载波和新滤波组合的采样帧。 */
        const uint8_t *rx = request->payload;
        if (request->type == SONAR_CTRL_TYPE_SET_PROFILE) {
            requested.tx_hz = control_u32(rx);
            rx += 4;
        }
        requested.rx_mode = rx[0];
        requested.rx_hz = control_u32(rx + 1);
        if (sonar_runtime_config_validate(&requested) != 0) status = SONAR_CTRL_STATUS_INVALID_PARAM;
        else if (sonar_runtime_config_request(&s_runtime_config, &requested) != 0) {
            status = SONAR_CTRL_STATUS_BUSY;
        } else if (sonar_runtime_config_take(&s_runtime_config, &pending) == 1) {
            /* 与 SET_TX 相同，只在采集轮空闲阶段写 SPI。 */
            apply_pending_config(&pending, &status);
        }
    }
    if (status == SONAR_CTRL_STATUS_OK &&
        (request->type == SONAR_CTRL_TYPE_SET_PROFILE || request->type == SONAR_CTRL_TYPE_SET_TX ||
         request->type == SONAR_CTRL_TYPE_SET_RX)) s_trigger = 0U;
    control_reply(request, reply, status);
    s_control_busy = 0U;
    /* 即使命令字段或负载长度错误，也返回格式错误应答，便于上位机定位问题。 */
    return 0;
}
#endif


#if !APP_SONAR_UI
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
#endif

static int run_burst(int with_adc)
{
    tuss4470_burst_config_t burst = s_burst;
#if APP_SONAR_UI2
    sonar_runtime_config_t config = s_trigger == 1U ? (s_next_low ? s_low : s_mode_defaults) : s_runtime_config.current;
    uint32_t applied_rx_hz = config.rx_hz;
#else
    const uint32_t bpf_request_hz = g_sonar_bpf_center_hz;
    uint32_t bpf_nominal_hz = 0U;
#endif
    uint16_t remaining;
    int result;

    /* 每轮只读一次 Watch 变量，配置、发射和日志使用同一设定。 */
    burst.frequency_hz =
#if APP_SONAR_UI2
        config.tx_hz;
#else
        g_sonar_burst_frequency_hz;
#endif
    g_sonar_capture.burst_frequency_hz = burst.frequency_hz;
    if (burst.frequency_hz < TUSS4470_BURST_MIN_HZ || burst.frequency_hz > TUSS4470_BURST_MAX_HZ) {
        return -108;
    }

    g_sonar_capture.stage = SONAR_RECEIVER_CONFIG;
#if APP_SONAR_UI2
    result = config.rx_mode == SONAR_RUNTIME_RX_BANDPASS
        ? tuss4470_configure_bandpass(&g_board_tuss4470, config.rx_hz, &applied_rx_hz)
        : tuss4470_configure_highpass(&g_board_tuss4470, config.rx_hz);
#else
    result = tuss4470_configure_bandpass(&g_board_tuss4470, bpf_request_hz, &bpf_nominal_hz);
#endif
#if !APP_SONAR_UI
    sonar_log("【滤波】带通请求=%lu赫兹，标称档=%lu赫兹，结果码=%d",
              (unsigned long)bpf_request_hz, (unsigned long)bpf_nominal_hz, result);
#endif
    if (result != 0) return result;

    g_sonar_capture.stage = SONAR_VDRV_PREPARE;
    result = tuss4470_prepare_burst(&g_board_tuss4470, &burst);
    if (result != 0) {
        return result;
    }
#if !APP_SONAR_UI
    s_vdrv_ready = 1U;
#endif

#if APP_SONAR_UI2
    config.rx_hz = applied_rx_hz;
    s_runtime_config.current = config;
    g_sonar_burst_frequency_hz = config.tx_hz;
    g_sonar_bpf_center_hz = config.rx_mode == SONAR_RUNTIME_RX_BANDPASS ? applied_rx_hz : 0U;
#endif
    /* 发射前就开始采 PA1 上的 VOUT 包络，保留发射前后的原始样本。 */
    if (with_adc) {
        g_sonar_capture.stage = SONAR_ADC_START;
        if (bsp_adc_dma_demo_start_window(s_adc_timeout_ms, s_sample_count) != 0) return -104;
        bsp_delay_us(80U);
    }

    /* 模式 2 由 PC6、PB0 交替控制 8 周期，首个差分半周期 OUTA 高。 */
    g_sonar_capture.stage = SONAR_BURST_TRIGGER;
    result = tuss4470_trigger_burst(&g_board_tuss4470, &burst);
    if (result != 0) {
        return result;
    }
    if (with_adc) {
        remaining = bsp_gpio_burst_adc_remaining();
        if (remaining == 0U || remaining > s_sample_count) return -106;
        s_tx_index = (uint16_t)(s_sample_count - remaining);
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
#if APP_SONAR_UI2
    g_sonar_burst_frequency_hz = s_mode_defaults.tx_hz;
    g_sonar_bpf_center_hz = 0U;
    sonar_runtime_config_init(&s_runtime_config, &s_mode_defaults);
    (void)sonar_control_service_init(&s_control_service, &g_board_sonar_uart,
                                     handle_control, 0);
#endif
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
#if !APP_SONAR_UI
    s_vdrv_ready = 0U;
#endif
}

static int wait_for_adc(void)
{
    g_sonar_capture.stage = SONAR_ADC_WAIT;
    /* 本工程的 FreeRTOS tick 为 1 ms，与 BSP 的超时单位一致。 */
    (void)osThreadFlagsWait(ADC_FINISHED_FLAG, osFlagsWaitAny, s_adc_timeout_ms);
    bsp_adc_dma_demo_poll();
    /* HAL 毫秒计数与 RTOS tick 的相位不同，超时边界再等一个 tick。 */
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_RUNNING) {
        osDelay(1U);
        bsp_adc_dma_demo_poll();
        bsp_adc_dma_demo_abort();
    }
    return g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_COMPLETE ? 0 : -105;
}

#if !APP_SONAR_UI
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
#endif

static int sonar_capture_once(sonar_frame_t *frame, uint8_t request)
{
#if !APP_SONAR_UI
    uint32_t half_before = g_bsp_adc_dma_demo.half_count;
    uint32_t full_before = g_bsp_adc_dma_demo.full_count;
#endif
    int result;

    clear_capture_result();
    (void)osThreadFlagsClear(ADC_FINISHED_FLAG);
    frame->number = ++s_frame_number;
    if (s_stop_failed != 0U) {
        result = -107;
    } else if (request == 1U) {
        g_sonar_capture.stage = SONAR_ADC_START;
        result = bsp_adc_dma_demo_start_window(s_adc_timeout_ms, s_sample_count) == 0 ? 0 : -104;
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
#if !APP_SONAR_UI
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
#endif
    return result;
}

#if !APP_SONAR_UI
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
    return rc;
}

static int sonar_test_capture(void)
{
    sonar_frame_t frame = {0};
    unsigned int i;
    for (i = 0U; i < 10U; ++i) {
        if (sonar_capture_once(&frame, 1U) != 0 || g_bsp_adc_dma_demo.sample_count != SONAR_SAMPLE_COUNT) break;
        osDelay(ROUND_INTERVAL_MS);
    }
    sonar_log("【采集自检】通过帧数=%u，计划帧数=10", i);
    return i == 10U ? 0 : -1;
}

static int sonar_test_report(void)
{
    uint32_t dropped = g_sonar_log_drop_count;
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
    case 6U: result = sonar_test_report(); break;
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
#if !APP_SONAR_UI
    sonar_log("【任务】采集、发送已启动，测试模式=%s", APP_SONAR_TEST_ENABLE ? "手动" : "循环");
    sonar_log("【通信】上电探测芯片编号=0x%02X，结果码=%d",
              (unsigned int)g_tuss4470_comm_demo.device_id, g_tuss4470_comm_demo.result);
    if (g_bsp_adc_dma_demo.state == BSP_ADC_DEMO_INIT_ERROR) log_adc(0U, 0U, 0U);
#endif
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

        (void)sonar_capture_once(&frame, request);
        osDelay(APP_SONAR_TEST_ENABLE ? ROUND_INTERVAL_MS : CONTINUOUS_INTERVAL_MS);
    }
}
#else
void sonar_capture_task(void *argument)
{
    uint32_t sample_rate_hz;
    uint32_t previous_tick = 0U;
    uint32_t interval_ms = APP_SONAR_UI_DEFAULT_INTERVAL_MS;

    (void)argument;
    s_capture_task = osThreadGetId();
    bsp_adc_dma_demo_set_notify(sonar_adc_dma_callback);
    sample_rate_hz = bsp_adc_dma_set_sample_rate(&g_board_echo_adc, APP_SONAR_UI_DEFAULT_SAMPLE_RATE_HZ);

    for (;;) {
#if APP_SONAR_UI2
        /* 只在上一轮发送完成后处理控制帧，避免和 ADC 帧争用 UART。 */
        (void)sonar_control_service_poll(&s_control_service);
#endif
        const uint32_t started_tick = osKernelGetTickCount();
        const uint32_t interval_request = g_sonar_ui_ping_interval_ms;
        uint8_t request = g_sonar_ui_burst_enable == 1U ? 2U : 1U;
        sonar_frame_t frame = {0};
        uint32_t effective_rate, elapsed_ticks;
        int send_result = SONAR_SEND_NOT_RUN;
        uint8_t version = 5U;

#if APP_SONAR_UI2
        /* 最近一次硬件配置失败时只保留原始采样，禁止带着未知配置发射。 */
        if (request == 2U && s_config_fault != 0U) request = 1U;
#endif

        if (previous_tick != 0U) g_sonar_ui_period_ms = started_tick - previous_tick;
        previous_tick = started_tick;
        effective_rate = bsp_adc_dma_set_sample_rate(&g_board_echo_adc, g_sonar_ui_sample_rate_hz);
        if (effective_rate != 0U) sample_rate_hz = effective_rate;
        if (interval_request >= 1U && interval_request <= 3600000U) interval_ms = interval_request;
        g_sonar_ui_actual_sample_rate_hz = sample_rate_hz;
        g_sonar_ui_actual_ping_interval_ms = interval_ms;
        g_sonar_ui_send_result = SONAR_SEND_NOT_RUN;
        g_sonar_ui_frame_id = s_frame_number + 1U;

        if (sample_rate_hz == 0U) {
            clear_capture_result();
            ++s_frame_number;
            g_sonar_capture.result = -109;
        } else {
            /* 采样窗口向上取整到毫秒，另加 10 ms 给 DMA 通知和收尾。 */
            s_adc_timeout_ms = (s_sample_count * 1000U + sample_rate_hz - 1U) / sample_rate_hz + 10U;
            if (sonar_capture_once(&frame, request) == 0 &&
                g_bsp_adc_dma_demo.sample_count == s_sample_count) {
                /* 同一个任务独占缓冲，发送返回之前不启动新一轮 ADC。 */
#if APP_SONAR_UI2
                /* 保留 V5 的温度字段，按实际发射标记频率，丢帧也无需猜奇偶。 */
                if (request == 2U && frame.tx_index != SONAR_NO_TX) {
                    if (s_trigger == 1U) {
                        version = s_next_low ? 6U : 7U;
                        s_next_low ^= 1U;
                    } else if (s_trigger == 2U) version = 8U;
                    else if (s_trigger == 3U) version = 9U;
                }
#endif
                send_result = sonar_send_frame(&g_board_sonar_uart, g_sonar_adc_samples,
                                               s_sample_count, frame.number, sample_rate_hz, frame.tx_index, version);
            }
        }
        g_sonar_ui_send_result = send_result;
        if (send_result == SONAR_SEND_OK) ++g_sonar_ui_sent_frames;
        else if (send_result == SONAR_SEND_NOT_RUN) ++g_sonar_ui_capture_errors;
        else ++g_sonar_ui_send_errors;
        if (send_result == SONAR_SEND_ABORT_FAILED) {
            /* 不能确认串口已中止，保留原始帧并等待人工复位。 */
            for (;;) (void)osDelay(1000U);
        }
#if APP_SONAR_UI2
        (void)sonar_control_service_poll(&s_control_service);
#endif

        elapsed_ticks = osKernelGetTickCount() - started_tick;
        g_sonar_ui_busy_ms = elapsed_ticks;
        if (elapsed_ticks > interval_ms) ++g_sonar_ui_overruns;
        if (elapsed_ticks < interval_ms) (void)osDelay(interval_ms - elapsed_ticks);
    }
}
#endif


