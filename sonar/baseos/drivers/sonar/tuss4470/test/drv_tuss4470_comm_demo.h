#ifndef DAWO_DRV_TUSS4470_COMM_DEMO_H
#define DAWO_DRV_TUSS4470_COMM_DEMO_H

#include "drv_tuss4470.h"

/* Keil Watch 中查看 SPI 探测的结果、器件 ID 和原始状态。 */
typedef struct {
    int result;
    uint8_t device_id;
    uint8_t device_status;
} tuss4470_comm_demo_result_t;

extern volatile tuss4470_comm_demo_result_t g_tuss4470_comm_demo;
/* 只读 ID 和状态寄存器，可独立验证通信。 */
void drv_tuss4470_comm_demo_run(const tuss4470_t *device);

#endif
