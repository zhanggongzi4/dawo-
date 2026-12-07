#ifndef DAWO_APP_SONAR_CAPTURE_H
#define DAWO_APP_SONAR_CAPTURE_H

/* CubeMX 初始化后调用一次，执行 SPI 检查和 ADC 校准。 */
void app_sonar_capture_init(void);
/* 在内核初始化后、创建任务前，建立队列和采样缓冲信号量。成功返回 0。 */
int app_sonar_rtos_init(void);
/* CubeMX 采集任务入口调用，负责发射和 ADC 采集。 */
void sonar_capture_task(void *argument);
/* CubeMX 分析任务入口调用，处理采样帧并归还采样缓冲。 */
void sonar_analysis_task(void *argument);

#endif
