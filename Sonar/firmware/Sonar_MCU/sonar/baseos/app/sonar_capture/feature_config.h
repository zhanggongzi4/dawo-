#ifndef DAWO_SONAR_FEATURE_CONFIG_H
#define DAWO_SONAR_FEATURE_CONFIG_H

/* 仅 sonar_ui 构建目标置 1，启用串口原始帧输出。 */
#ifndef APP_SONAR_UI
#define APP_SONAR_UI 0
#endif

/* 仅 sonar_ui2 构建目标置 1，在 V1 原始帧基础上启用串口参数控制。 */
#ifndef APP_SONAR_UI2
#define APP_SONAR_UI2 0
#endif

#if APP_SONAR_UI2 && !APP_SONAR_UI
#error APP_SONAR_UI2 requires APP_SONAR_UI
#endif

#define APP_SONAR_BURST_CYCLES 8U
#define SHALLOW_ADC_POINTS 512U
#define SHALLOW_ADC_FS 500000U
#define DEEP_ADC_POINTS 8192U
#define DEEP_ADC_FS 50000U
#define DEEP_INTERVAL_MS 350U
#if APP_SONAR_UI2
#define APP_SONAR_UI_DEFAULT_SAMPLE_RATE_HZ SHALLOW_ADC_FS
#else
#define APP_SONAR_UI_DEFAULT_SAMPLE_RATE_HZ 600000U
#endif
#define APP_SONAR_UI_BAUD_RATE 921600U
#if APP_SONAR_UI2
#define APP_SONAR_UI_DEFAULT_INTERVAL_MS 100U
#else
#define APP_SONAR_UI_DEFAULT_INTERVAL_MS 150U
#endif

/* 两个构建目标共用的采样帧约定。 */
#define SONAR_SAMPLE_COUNT 4096U
#define SONAR_NO_TX 0xFFFFU

/* 1 允许发射；0 仅采样。循环模式下允许发射时，上电会自动触发。 */
#ifndef APP_SONAR_ENABLE_12V_BURST
#define APP_SONAR_ENABLE_12V_BURST 1
#endif

/* 0 自动循环，轮间等待 3 秒；1 仅执行 Keil Watch 手动请求。 */
#ifndef APP_SONAR_TEST_ENABLE
#define APP_SONAR_TEST_ENABLE 0
#endif

#endif
