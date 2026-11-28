#include "stm32f103_regs.h"

static void put_hex_bit13(uint32_t reg_val) {
    usart1_putc(((reg_val & (1U << 13)) != 0U) ? '1' : '0');
}

int main(void) {
    usart1_init_tx();

    RCC->APB2ENR |= RCC_APB2ENR_IOPCEN;

    /* PC13 output push-pull 2MHz -> 0x2 at CRH bits [23:20] */
    uint32_t crh = GPIOC->CRH;
    crh &= ~(0xFU << 20);
    crh |= (0x2U << 20);
    GPIOC->CRH = crh;

    /* 1. Write via ODR */
    GPIOC->ODR = (1U << 13);
    usart1_puts("ODR=");
    put_hex_bit13(GPIOC->ODR);
    usart1_puts(" IDR=");
    put_hex_bit13(GPIOC->IDR);
    usart1_putc('\n');

    /* 2. Reset bit 13 via BSRR upper half (bit 13 + 16 = 29) */
    GPIOC->BSRR = (1U << (13U + 16U));
    usart1_puts("BSRR_RST ODR=");
    put_hex_bit13(GPIOC->ODR);
    usart1_putc('\n');

    /* 3. Set bit 13 via BSRR lower half */
    GPIOC->BSRR = (1U << 13);
    usart1_puts("BSRR_SET ODR=");
    put_hex_bit13(GPIOC->ODR);
    usart1_putc('\n');

    /* 4. Clear bit 13 via BRR */
    GPIOC->BRR = (1U << 13);
    usart1_puts("BRR_CLR ODR=");
    put_hex_bit13(GPIOC->ODR);
    usart1_putc('\n');

    usart1_puts("GPIO_DONE\n");
    return 0;
}
