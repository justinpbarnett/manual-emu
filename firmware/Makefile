CC := arm-none-eabi-gcc
CFLAGS := -mcpu=cortex-m3 -mthumb -O1 -g -ffreestanding -nostdlib -nostartfiles -Wall -Wextra -Werror -Icommon
LDFLAGS := -T common/stm32f103.ld -nostdlib -nostartfiles

TARGETS := 01_uart_hello 02_gpio_blink_uart 03_tim2_irq_uart 04_uart_rx_echo
ELFS := $(patsubst %,build/%.elf,$(TARGETS))

.PHONY: all clean

all: $(ELFS)

build/%.elf: %/main.c common/startup.c common/stm32f103_regs.h common/stm32f103.ld
	@mkdir -p build
	$(CC) $(CFLAGS) common/startup.c $< $(LDFLAGS) -o $@

clean:
	rm -rf build
