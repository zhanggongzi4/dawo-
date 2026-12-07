#include "sonar_echo.h"

#define BASELINE_SAMPLES 32U
#define MIN_DEVIATION 12U
#define CONFIRM_SAMPLES 3U

static void save_echo(sonar_echo_result_t *result, uint16_t tx_index,
                      uint16_t start, uint16_t end, uint16_t peak)
{
    sonar_echo_t *echo = &result->echoes[result->count++];
    echo->index = start;
    /* 水中声速暂按 1500 m/s，每个采样间隔对应 1.25 mm 往返距离。 */
    echo->distance_mm = (uint16_t)(((start - tx_index) * 5U + 2U) / 4U);
    echo->peak = peak;
    echo->width = end - start;
}

void sonar_echo_analyze(const uint16_t *samples, uint16_t tx_index,
                        uint16_t blanking_samples, sonar_echo_result_t *result)
{
    uint32_t sum = 0U;
    uint32_t deviation = 0U;
    uint32_t threshold;
    uint16_t baseline;
    uint16_t start = 0U;
    uint16_t peak = 0U;
    uint16_t above = 0U;
    uint16_t below = 0U;
    uint32_t i;

    result->count = 0U;
    result->status = SONAR_ADC_ONLY;
    if (tx_index == SONAR_NO_TX) return;
    result->status = SONAR_NO_ECHO;
    if (tx_index < BASELINE_SAMPLES || tx_index + (uint32_t)blanking_samples >= SONAR_SAMPLE_COUNT) {
        result->status = SONAR_ECHO_TRUNCATED;
        return;
    }
    for (i = 0U; i < BASELINE_SAMPLES; ++i) sum += samples[i];
    baseline = (uint16_t)(sum / BASELINE_SAMPLES);
    for (i = 0U; i < BASELINE_SAMPLES; ++i) {
        deviation += samples[i] > baseline ? samples[i] - baseline : baseline - samples[i];
    }
    deviation = 4U * deviation / BASELINE_SAMPLES;
    threshold = baseline + (deviation > MIN_DEVIATION ? deviation : MIN_DEVIATION);

    for (i = tx_index + (uint32_t)blanking_samples; i < SONAR_SAMPLE_COUNT; ++i) {
        uint16_t sample = samples[i];
        if (sample > threshold) {
            if (above == 0U) {
                start = (uint16_t)i;
                peak = sample;
            }
            if (sample > peak) peak = sample;
            ++above;
            below = 0U;
        } else if (above < CONFIRM_SAMPLES) {
            above = 0U;
        } else if (++below == CONFIRM_SAMPLES) {
            save_echo(result, tx_index, start, (uint16_t)(i + 1U - below), peak);
            result->status = SONAR_ECHO_FOUND;
            above = 0U;
            if (result->count == SONAR_ECHO_LIMIT) return;
        }
    }
    if (above >= CONFIRM_SAMPLES) {
        save_echo(result, tx_index, start, (uint16_t)(SONAR_SAMPLE_COUNT - below), peak);
        result->status = SONAR_ECHO_TRUNCATED;
    }
}
