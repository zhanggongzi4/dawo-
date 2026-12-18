#ifndef DAWO_APP_SONAR_CAPTURE_H
#define DAWO_APP_SONAR_CAPTURE_H

#include "feature_config.h"

/* CubeMX 初始化后调用一次，执行 SPI 检查和 ADC 校准。 */
void app_sonar_capture_init(void);
/* 采集任务入口；sonar_ui 还在同一任务内发送原始帧。 */
void sonar_capture_task(void *argument);

#endif
