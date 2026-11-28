#include <stdint.h>

extern uint32_t _estack;
extern uint32_t _sidata;
extern uint32_t _sdata;
extern uint32_t _edata;
extern uint32_t _sbss;
extern uint32_t _ebss;

int main(void);

void Reset_Handler(void);
void Default_Handler(void);

void NMI_Handler(void)        __attribute__((weak, alias("Default_Handler")));
void HardFault_Handler(void)  __attribute__((weak, alias("Default_Handler")));
void MemManage_Handler(void)  __attribute__((weak, alias("Default_Handler")));
void BusFault_Handler(void)   __attribute__((weak, alias("Default_Handler")));
void UsageFault_Handler(void) __attribute__((weak, alias("Default_Handler")));
void SVC_Handler(void)        __attribute__((weak, alias("Default_Handler")));
void DebugMon_Handler(void)   __attribute__((weak, alias("Default_Handler")));
void PendSV_Handler(void)     __attribute__((weak, alias("Default_Handler")));
void SysTick_Handler(void)    __attribute__((weak, alias("Default_Handler")));

void TIM2_IRQHandler(void)    __attribute__((weak, alias("Default_Handler")));
void USART1_IRQHandler(void)  __attribute__((weak, alias("Default_Handler")));

typedef void (*isr_fn)(void);

__attribute__((section(".isr_vector")))
const isr_fn g_pfnVectors[16 + 60] = {
    [0]  = (isr_fn)&_estack,
    [1]  = Reset_Handler,
    [2]  = NMI_Handler,
    [3]  = HardFault_Handler,
    [4]  = MemManage_Handler,
    [5]  = BusFault_Handler,
    [6]  = UsageFault_Handler,
    [11] = SVC_Handler,
    [12] = DebugMon_Handler,
    [14] = PendSV_Handler,
    [15] = SysTick_Handler,
    /* STM32F103 external IRQs start at index 16 */
    [16 + 0]  = Default_Handler,
    [16 + 1]  = Default_Handler,
    [16 + 2]  = Default_Handler,
    [16 + 3]  = Default_Handler,
    [16 + 4]  = Default_Handler,
    [16 + 5]  = Default_Handler,
    [16 + 6]  = Default_Handler,
    [16 + 7]  = Default_Handler,
    [16 + 8]  = Default_Handler,
    [16 + 9]  = Default_Handler,
    [16 + 10] = Default_Handler,
    [16 + 11] = Default_Handler,
    [16 + 12] = Default_Handler,
    [16 + 13] = Default_Handler,
    [16 + 14] = Default_Handler,
    [16 + 15] = Default_Handler,
    [16 + 16] = Default_Handler,
    [16 + 17] = Default_Handler,
    [16 + 18] = Default_Handler,
    [16 + 19] = Default_Handler,
    [16 + 20] = Default_Handler,
    [16 + 21] = Default_Handler,
    [16 + 22] = Default_Handler,
    [16 + 23] = Default_Handler,
    [16 + 24] = Default_Handler,
    [16 + 25] = Default_Handler,
    [16 + 26] = Default_Handler,
    [16 + 27] = Default_Handler,
    [16 + 28] = TIM2_IRQHandler,
    [16 + 29] = Default_Handler,
    [16 + 30] = Default_Handler,
    [16 + 31] = Default_Handler,
    [16 + 32] = Default_Handler,
    [16 + 33] = Default_Handler,
    [16 + 34] = Default_Handler,
    [16 + 35] = Default_Handler,
    [16 + 36] = Default_Handler,
    [16 + 37] = USART1_IRQHandler,
};

void Reset_Handler(void) {
    uint32_t *src = &_sidata;
    uint32_t *dst = &_sdata;
    while (dst < &_edata) {
        *dst++ = *src++;
    }
    dst = &_sbss;
    while (dst < &_ebss) {
        *dst++ = 0;
    }

    (void)main();

    for (;;) {
        __asm__ volatile("wfi");
    }
}

void Default_Handler(void) {
    for (;;) {
        __asm__ volatile("wfi");
    }
}
