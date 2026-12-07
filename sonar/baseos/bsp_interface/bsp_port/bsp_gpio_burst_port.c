#include "main.h"
#include "bsp_gpio_burst.h"

extern DMA_HandleTypeDef hdma_adc1;
static uint16_t s_burst_adc_remaining;

/* 72 MHz 下 16 个计数约为 222 ns。初始死区，以芯片引脚上的实测波形为准。 */
#define BURST_DEAD_TICKS 16U

uint16_t bsp_gpio_burst_adc_remaining(void) { return s_burst_adc_remaining; }

/* 将板级 GPIO 描述映射到 STM32 端口。 */
static GPIO_TypeDef *gpio_port(const bsp_gpio_t *gpio)
{
    if (gpio == 0) return 0;
    switch (gpio->port) {
    case BSP_GPIO_PORT_A: return GPIOA;
    case BSP_GPIO_PORT_B: return GPIOB;
    case BSP_GPIO_PORT_C: return GPIOC;
    default: return 0;
    }
}

/* 等待绝对时刻，避免将 GPIO 写入和循环开销逐周期累加。 */
static void wait_until(uint32_t deadline)
{
    while ((int32_t)(DWT->CYCCNT - deadline) < 0) { }
}

int bsp_gpio_clock_burst(const bsp_gpio_t *io1, const bsp_gpio_t *io2,
                         uint32_t frequency_hz, uint8_t cycles)
{
    GPIO_TypeDef *io1_port = gpio_port(io1);
    GPIO_TypeDef *io2_port = gpio_port(io2);
    uint32_t io1_pin, io2_pin;
    uint32_t half_cycles, active_cycles;
    uint32_t deadline;
    uint32_t cycle;
    uint32_t irq_state;

    if (io1_port == 0 || io2_port == 0 || cycles == 0U || frequency_hz == 0U ||
        frequency_hz > 1000000U || SystemCoreClock != 72000000U) return -1;
    io1_pin = io1->pin;
    io2_pin = io2->pin;
    if (io1_pin == 0U || io2_pin == 0U ||
        (io1_port == io2_port && (io1_pin & io2_pin) != 0U)) return -1;

    /* 600 kHz 对应每半周期 60 个内核计数；有效驱动按 44 个计数安排。 */
    half_cycles = (SystemCoreClock + frequency_hz) / (2U * frequency_hz);
    active_cycles = half_cycles - BURST_DEAD_TICKS;
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;

    /* 只在发射期间屏蔽中断。ADC 和 DMA 硬件继续采样。 */
    irq_state = __get_PRIMASK();
    __disable_irq();

    /* 状态按 IO1、IO2 排列。11 为空闲，IO2 下降沿 11 -> 10 只使能。 */
    io1_port->BSRR = io1_pin;
    io2_port->BSRR = io2_pin;
    wait_until(DWT->CYCCNT + 144U);
    io2_port->BRR = io2_pin;
    wait_until(DWT->CYCCNT + 144U);

    /* 随后的 IO1 下降沿 10 -> 00 才启动；此时全桥两端均为 GND。 */
    io1_port->BRR = io1_pin;
    wait_until(DWT->CYCCNT + 72U);
    /* ADC 发射参考点对准第一个非零差分半周期，前导状态不计入周期。 */
    s_burst_adc_remaining = (uint16_t)__HAL_DMA_GET_COUNTER(&hdma_adc1);
    deadline = DWT->CYCCNT;

    for (cycle = 0U; cycle < cycles; ++cycle) {
        /* 00 -> 10：OUTA 高、OUTB 低。换相时先拉低当前为高的 IO。 */
        wait_until(deadline);
        io1_port->BSRR = io1_pin;
        wait_until(deadline + active_cycles);
        io1_port->BRR = io1_pin;

        /* 00 -> 01：OUTA 低、OUTB 高。运行中避免 IO1、IO2 同时为高。 */
        deadline += half_cycles;
        wait_until(deadline);
        io2_port->BSRR = io2_pin;
        wait_until(deadline + active_cycles);
        if (cycle + 1U < cycles) {
            io2_port->BRR = io2_pin;
        }
        deadline += half_cycles;
    }

    /* 末相直接 01 -> 11，避免结束时再经过 10。保持双高以结束 Burst。 */
    io1_port->BSRR = io1_pin;
    wait_until(deadline + 144U);
    __set_PRIMASK(irq_state);
    return 0;
}

