#include "stm32f103_regs.h"

static volatile char g_rx_buf[16];
static volatile uint32_t g_rx_count = 0;
static volatile uint32_t g_rx_done = 0;

void USART1_IRQHandler(void) {
    uint32_t sr = USART1->SR;
    if ((sr & USART_SR_RXNE) != 0U) {
        char c = (char)(USART1->DR & 0xFFU);
        if (g_rx_count < (sizeof(g_rx_buf) - 1U)) {
            if (c >= 'a' && c <= 'z') {
                c = (char)(c - ('a' - 'A'));
            }
            g_rx_buf[g_rx_count++] = c;
            if (c == '\n') {
                g_rx_buf[g_rx_count] = '\0';
                g_rx_done = 1U;
            }
        }
    }
}

int main(void) {
    usart1_init_tx();
    USART1->CR1 |= USART_CR1_RE | USART_CR1_RXNEIE;

    /* Enable USART1 IRQ 37 in NVIC ISER1 (37 - 32 = 5) */
    NVIC_ISER1 = (1U << (37U - 32U));
    __asm__ volatile("cpsie i");

    usart1_puts("READY\n");

    while (g_rx_done == 0U) {
        __asm__ volatile("wfi");
    }

    usart1_puts("ECHO:");
    for (uint32_t i = 0; i < g_rx_count; i++) {
        usart1_putc(g_rx_buf[i]);
    }
    return 0;
}
