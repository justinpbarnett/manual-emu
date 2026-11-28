#include "stm32f103_regs.h"

static volatile uint32_t g_ticks = 0;

void TIM2_IRQHandler(void) {
    if ((TIM2->SR & TIM_SR_UIF) != 0U) {
        TIM2->SR &= ~TIM_SR_UIF;
        g_ticks++;
        usart1_puts("TICK ");
        usart1_putc((char)('0' + (g_ticks % 10U)));
        usart1_putc('\n');
    }
}

int main(void) {
    usart1_init_tx();

    RCC->APB1ENR |= RCC_APB1ENR_TIM2EN;

    TIM2->CR1 = 0;
    TIM2->PSC = 7199U;   /* 72 MHz / 7200 = 10 kHz */
    TIM2->ARR = 999U;    /* 100 ms period */
    TIM2->CNT = 0;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->SR = 0;
    TIM2->DIER = TIM_DIER_UIE;

    /* Enable TIM2 IRQ 28 in NVIC ISER0 */
    NVIC_ISER0 = (1U << 28);
    __asm__ volatile("cpsie i");

    TIM2->CR1 = TIM_CR1_CEN;

    while (g_ticks < 5U) {
        __asm__ volatile("wfi");
    }

    TIM2->CR1 = 0;
    usart1_puts("DONE\n");
    return 0;
}
