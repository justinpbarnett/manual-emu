#include "stm32f103_regs.h"

int main(void) {
    usart1_init_tx();
    usart1_puts("HELLO STM32\n");
    return 0;
}
