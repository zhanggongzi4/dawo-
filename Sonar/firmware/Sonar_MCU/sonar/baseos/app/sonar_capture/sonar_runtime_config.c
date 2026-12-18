#include "sonar_runtime_config.h"

#define SONAR_RUNTIME_TX_MIN_HZ 40000U
#define SONAR_RUNTIME_TX_MAX_HZ 1000000U
#define SONAR_RUNTIME_BPF_MIN_HZ 27480U
#define SONAR_RUNTIME_BPF_MAX_HZ 731090U

int sonar_runtime_config_validate(const sonar_runtime_config_t *config)
{
    if (config == 0 || config->tx_hz < SONAR_RUNTIME_TX_MIN_HZ ||
        config->tx_hz > SONAR_RUNTIME_TX_MAX_HZ) return -1;
    if (config->rx_mode == SONAR_RUNTIME_RX_BANDPASS)
        return config->rx_hz >= SONAR_RUNTIME_BPF_MIN_HZ && config->rx_hz <= SONAR_RUNTIME_BPF_MAX_HZ ? 0 : -1;
    if (config->rx_mode == SONAR_RUNTIME_RX_HIGHPASS &&
        (config->rx_hz == 50000U || config->rx_hz == 100000U ||
         config->rx_hz == 200000U || config->rx_hz == 400000U)) return 0;
    return -1;
}

void sonar_runtime_config_init(sonar_runtime_state_t *state,
                               const sonar_runtime_config_t *defaults)
{
    if (state == 0 || defaults == 0) return;
    state->current = *defaults;
    state->pending = *defaults;
    state->pending_valid = 0U;
}

int sonar_runtime_config_request(sonar_runtime_state_t *state,
                                 const sonar_runtime_config_t *config)
{
    if (state == 0 || config == 0 || sonar_runtime_config_validate(config) != 0) return -1;
    if (state->pending_valid != 0U) return 1;
    state->pending = *config;
    state->pending_valid = 1U;
    return 0;
}

int sonar_runtime_config_take(sonar_runtime_state_t *state,
                              sonar_runtime_config_t *config)
{
    if (state == 0 || config == 0 || state->pending_valid == 0U) return 0;
    *config = state->pending;
    state->pending_valid = 0U;
    return 1;
}

void sonar_runtime_config_commit(sonar_runtime_state_t *state,
                                 const sonar_runtime_config_t *config)
{
    if (state != 0 && config != 0) state->current = *config;
}
