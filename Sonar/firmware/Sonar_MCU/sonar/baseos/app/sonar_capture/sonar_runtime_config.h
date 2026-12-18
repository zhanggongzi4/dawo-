#ifndef DAWO_SONAR_RUNTIME_CONFIG_H
#define DAWO_SONAR_RUNTIME_CONFIG_H

#include <stdint.h>

#define SONAR_RUNTIME_RX_BANDPASS 0U
#define SONAR_RUNTIME_RX_HIGHPASS 1U

typedef struct {
    uint32_t tx_hz;
    uint8_t rx_mode;
    uint32_t rx_hz;
} sonar_runtime_config_t;

typedef struct {
    sonar_runtime_config_t current;
    sonar_runtime_config_t pending;
    uint8_t pending_valid;
} sonar_runtime_state_t;

void sonar_runtime_config_init(sonar_runtime_state_t *state,
                               const sonar_runtime_config_t *defaults);
int sonar_runtime_config_validate(const sonar_runtime_config_t *config);
int sonar_runtime_config_request(sonar_runtime_state_t *state,
                                 const sonar_runtime_config_t *config);
int sonar_runtime_config_take(sonar_runtime_state_t *state,
                              sonar_runtime_config_t *config);
void sonar_runtime_config_commit(sonar_runtime_state_t *state,
                                 const sonar_runtime_config_t *config);

#endif
