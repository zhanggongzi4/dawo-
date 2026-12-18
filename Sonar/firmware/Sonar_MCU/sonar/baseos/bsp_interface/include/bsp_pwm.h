#ifndef DAWO_BSP_PWM_H
#define DAWO_BSP_PWM_H

#include <stdint.h>
/* 定时器和通道均为逻辑编号，由使用硬件 PWM 的 Target 映射。 */
typedef enum { BSP_PWM_TIMER_ID_2 = 2 } bsp_pwm_timer_id_t;
typedef enum { BSP_PWM_CHANNEL_2 = 2 } bsp_pwm_channel_t;
typedef struct { bsp_pwm_timer_id_t timer_id; bsp_pwm_channel_t channel; } bsp_pwm_t;
int bsp_pwm_start(const bsp_pwm_t *pwm);
int bsp_pwm_stop(const bsp_pwm_t *pwm);
/* 停止输出时设置频率和千分比占空比，成功返回 0。 */
int bsp_pwm_set_frequency(const bsp_pwm_t *pwm, uint32_t frequency_hz, uint16_t duty_permille);

#endif
