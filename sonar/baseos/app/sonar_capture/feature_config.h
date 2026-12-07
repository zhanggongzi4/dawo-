#ifndef DAWO_SONAR_FEATURE_CONFIG_H
#define DAWO_SONAR_FEATURE_CONFIG_H

/* 1 允许发射；0 仅采样。循环模式下允许发射时，上电会自动触发。 */
#ifndef APP_SONAR_ENABLE_12V_BURST
#define APP_SONAR_ENABLE_12V_BURST 1
#endif

/* 0 自动循环，轮间等待 3 秒；1 仅执行 Keil Watch 手动请求。 */
#ifndef APP_SONAR_TEST_ENABLE
#define APP_SONAR_TEST_ENABLE 0
#endif

/* 发射后的屏蔽点数，90 点约为 150 微秒。按实测振铃调整。 */
#define APP_SONAR_BLANKING_SAMPLES 90U

#endif
