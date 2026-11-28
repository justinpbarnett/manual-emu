#ifndef STM32F103_REGS_H
#define STM32F103_REGS_H

#include <stdint.h>

#define RCC_BASE    0x40021000UL
#define GPIOA_BASE  0x40010800UL
#define GPIOC_BASE  0x40011000UL
#define USART1_BASE 0x40013800UL
#define TIM2_BASE   0x40000000UL

#define NVIC_ISER0  (*(volatile uint32_t *)0xE000E100UL)
#define NVIC_ISER1  (*(volatile uint32_t *)0xE000E104UL)

typedef struct {
    volatile uint32_t CR;
    volatile uint32_t CFGR;
    volatile uint32_t CIR;
    volatile uint32_t APB2RSTR;
    volatile uint32_t APB1RSTR;
    volatile uint32_t AHBENR;
    volatile uint32_t APB2ENR;
    volatile uint32_t APB1ENR;
    volatile uint32_t BDCR;
    volatile uint32_t CSR;
} RCC_TypeDef;

typedef struct {
    volatile uint32_t CRL;
    volatile uint32_t CRH;
    volatile uint32_t IDR;
    volatile uint32_t ODR;
    volatile uint32_t BSRR;
    volatile uint32_t BRR;
    volatile uint32_t LCKR;
} GPIO_TypeDef;

typedef struct {
    volatile uint32_t SR;
    volatile uint32_t DR;
    volatile uint32_t BRR;
    volatile uint32_t CR1;
    volatile uint32_t CR2;
    volatile uint32_t CR3;
    volatile uint32_t GTPR;
} USART_TypeDef;

typedef struct {
    volatile uint32_t CR1;
    volatile uint32_t CR2;
    volatile uint32_t SMCR;
    volatile uint32_t DIER;
    volatile uint32_t SR;
    volatile uint32_t EGR;
    volatile uint32_t CCMR1;
    volatile uint32_t CCMR2;
    volatile uint32_t CCER;
    volatile uint32_t CNT;
    volatile uint32_t PSC;
    volatile uint32_t ARR;
    volatile uint32_t RESERVED0;
    volatile uint32_t CCR1;
    volatile uint32_t CCR2;
    volatile uint32_t CCR3;
    volatile uint32_t CCR4;
    volatile uint32_t RESERVED1;
    volatile uint32_t DCR;
    volatile uint32_t DMAR;
} TIM_TypeDef;

#define RCC    ((RCC_TypeDef *)RCC_BASE)
#define GPIOA  ((GPIO_TypeDef *)GPIOA_BASE)
#define GPIOC  ((GPIO_TypeDef *)GPIOC_BASE)
#define USART1 ((USART_TypeDef *)USART1_BASE)
#define TIM2   ((TIM_TypeDef *)TIM2_BASE)

/* RCC APB2ENR / APB1ENR bits */
#define RCC_APB2ENR_IOPAEN   (1U << 2)
#define RCC_APB2ENR_IOPCEN   (1U << 4)
#define RCC_APB2ENR_USART1EN (1U << 14)
#define RCC_APB1ENR_TIM2EN   (1U << 0)

/* USART1 bits */
#define USART_SR_RXNE   (1U << 5)
#define USART_SR_TC     (1U << 6)
#define USART_SR_TXE    (1U << 7)
#define USART_CR1_RE    (1U << 2)
#define USART_CR1_TE    (1U << 3)
#define USART_CR1_RXNEIE (1U << 5)
#define USART_CR1_UE    (1U << 13)

/* TIM2 bits */
#define TIM_CR1_CEN     (1U << 0)
#define TIM_DIER_UIE    (1U << 0)
#define TIM_SR_UIF      (1U << 0)
#define TIM_EGR_UG      (1U << 0)

static inline void usart1_init_tx(void) {
    RCC->APB2ENR |= RCC_APB2ENR_IOPAEN | RCC_APB2ENR_USART1EN;

    /* PA9 (TX): Alternate Function push-pull 50MHz -> 0xB at CRH bits [7:4] */
    /* PA10 (RX): Floating input -> 0x4 at CRH bits [11:8] */
    uint32_t crh = GPIOA->CRH;
    crh &= ~(0xFFU << 4);
    crh |= (0x4BU << 4);
    GPIOA->CRH = crh;

    USART1->CR1 = 0;
    USART1->BRR = 0x271U; /* 115200 baud at 72 MHz */
    USART1->CR1 = USART_CR1_UE | USART_CR1_TE;
}

static inline void usart1_putc(char c) {
    while ((USART1->SR & USART_SR_TXE) == 0U) {
    }
    USART1->DR = (uint8_t)c;
}

static inline void usart1_puts(const char *s) {
    while (*s != '\0') {
        usart1_putc(*s++);
    }
    while ((USART1->SR & USART_SR_TC) == 0U) {
    }
}

#endif
