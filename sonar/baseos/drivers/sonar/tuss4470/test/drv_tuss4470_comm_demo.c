#include "drv_tuss4470_comm_demo.h"
#include "drv_tuss4470_reg.h"
#include "bsp_tick.h"

volatile tuss4470_comm_demo_result_t g_tuss4470_comm_demo = {1, 0U, 0U};

void drv_tuss4470_comm_demo_run(const tuss4470_t *device)
{
    uint8_t id = 0U;
    uint8_t status = 0U;
    int result;

    /* 留出上电稳定时间，通过 ID 校验后才读取 DEV_STAT。 */
    g_tuss4470_comm_demo.result = 1;
    bsp_delay_ms(20U);
    result = tuss4470_probe(device, &id);
    if (result == 0) result = tuss4470_read_register(device, TUSS4470_REG_DEV_STAT, &status);
    g_tuss4470_comm_demo.device_id = id;
    g_tuss4470_comm_demo.device_status = status;
    /* 最后发布结果，让 Watch 能同时看到本次的 ID 和状态。 */
    g_tuss4470_comm_demo.result = result;
}
