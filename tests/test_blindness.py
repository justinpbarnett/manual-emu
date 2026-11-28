"""Tests for blindness guard."""

from pathlib import Path

import pytest

from manual_emu.blindness import BlindnessViolation, check_files, check_text


def test_clean_synthesized_code_passes() -> None:
    code = (
        "namespace Antmicro.Renode.Peripherals.Synthesized {\n"
        "  public class SynUsart1 : IUART, IDoubleWordPeripheral {}\n"
        "}\n"
    )
    check_text(code, label="SynUsart1.cs")
    check_text(
        "RM0008 covers STM32F101xx and STM32F103xx USART_SR status register.",
        label="rm0008",
    )


@pytest.mark.parametrize(
    "snippet",
    [
        "usart1: UART.STM32_UART @ sysbus 0x40013800",
        "public class Bad : STM32F1GPIOPort {}",
        "public class Bad2 : STM32GPIOPort {}",
        "rcc: Miscellaneous.STM32F4_RCC @ sysbus 0x40023800",
        'using "platforms/cpus/stm32f103.repl"',
        "Antmicro.Renode.Peripherals.Timers.STM32F2_Timer",
    ],
)
def test_forbidden_oracle_references_raise(snippet: str) -> None:
    with pytest.raises(BlindnessViolation):
        check_text(snippet, label="bad.cs")


def test_check_files_validates_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    contract = root / "renode" / "templates" / "peripheral_contract.md"
    stripped = root / "renode" / "stm32f103_stripped.repl"
    check_files([contract, stripped])
