#ifndef DAWO_SONAR_ECHO_H
#define DAWO_SONAR_ECHO_H

#include <stdint.h>

#define SONAR_SAMPLE_COUNT 4096U
#define SONAR_ECHO_LIMIT 4U
#define SONAR_NO_TX UINT16_MAX

typedef enum {
    SONAR_ADC_ONLY,
    SONAR_NO_ECHO,
    SONAR_ECHO_FOUND,
    SONAR_ECHO_TRUNCATED
} sonar_echo_status_t;

typedef struct {
    uint16_t index;
    uint16_t distance_mm;
    uint16_t peak;
    uint16_t width;
} sonar_echo_t;

typedef struct {
    sonar_echo_status_t status;
    uint8_t count;
    sonar_echo_t echoes[SONAR_ECHO_LIMIT];
} sonar_echo_result_t;

/* 分析 600 kS/s 原始包络。tx_index 是第一发射边沿对应的点。 */
void sonar_echo_analyze(const uint16_t *samples, uint16_t tx_index,
                        uint16_t blanking_samples, sonar_echo_result_t *result);

#endif
