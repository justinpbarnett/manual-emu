"""Tests for trace_eval MMIO parsing, polling-loop detection, and scoring."""

from manual_emu.renode_runner import RunResult
from manual_emu.trace_eval import detect_polling_loops, evaluate_run, parse_mmio_trace


def test_parse_mmio_and_detect_polling_loop() -> None:
    spin_line = "12:00:00.0300 [INFO] usart1: ReadDoubleWord from 0x00, returned 0x00"
    spin_lines = "\n".join(
        [
            "12:00:00.0100 [INFO] usart1: WriteDoubleWord to 0x08, value 0x271",
            "12:00:00.0200 [INFO] usart1: WriteDoubleWord to 0x0C, value 0x2008",
        ]
        + [spin_line for _ in range(25)]
    )
    events = parse_mmio_trace(spin_lines)
    assert len(events) == 27
    assert events[0].peripheral == "usart1"
    assert events[0].op == "write"
    assert events[0].offset == 0x08
    assert events[0].value == 0x271

    loops = detect_polling_loops(events, min_repeat=20)
    assert len(loops) == 1
    assert loops[0].peripheral == "usart1"
    assert loops[0].offset == 0x00
    assert loops[0].value == 0x00
    assert loops[0].count == 25


def test_evaluate_run_scores_pass_and_fail() -> None:
    oracle = RunResult(
        firmware="01_uart_hello",
        mode="oracle",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output="HELLO STM32\n",
        log_text=(
            "12:00:00.0100 [INFO] usart1: WriteDoubleWord to 0x08, value 0x271\n"
            "12:00:00.0200 [INFO] usart1: ReadDoubleWord from 0x00, returned 0xC0\n"
            "12:00:00.0300 [INFO] usart1: WriteDoubleWord to 0x04, value 0x48\n"
        ),
    )
    good = RunResult(
        firmware="01_uart_hello",
        mode="candidate",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output="HELLO STM32\n",
        log_text=oracle.log_text,
    )
    rep_good = evaluate_run(oracle, good)
    assert rep_good.uart_exact_match is True
    assert rep_good.score == 1.0

    spin_line = "12:00:00.0100 [INFO] usart1: ReadDoubleWord from 0x00, returned 0x00"
    hung = RunResult(
        firmware="01_uart_hello",
        mode="candidate",
        compiled=True,
        timed_out=True,
        exit_code=-1,
        uart_output="",
        log_text="\n".join([spin_line for _ in range(30)]),
    )
    rep_hung = evaluate_run(oracle, hung)
    assert rep_hung.uart_exact_match is False
    assert rep_hung.score < 0.3
    assert len(rep_hung.polling_loops) == 1
    assert "Polling hang detected" in rep_hung.diagnosis
    assert "0x00" in rep_hung.diagnosis


def test_parse_real_renode_uint32_and_alias_lines() -> None:
    log = "\n".join(
        [
            "22:59:59.4469 [INFO] gpioPortA: [cpu: 0x80001AA] "
            "ReadUInt32 from 0x4 (ConfigurationHigh), returned 0x0",
            "22:59:59.4492 [INFO] usart1: [cpu: 0x80001BA] "
            "WriteUInt32 to 0xC (Control1), value 0x0",
            "23:00:28.4231 [INFO] timer2: [cpu: 0x800025E] "
            "WriteUInt32 to 0x0 (Control1), value 0x1",
        ]
    )
    events = parse_mmio_trace(log)
    assert [(e.peripheral, e.op, e.offset, e.value) for e in events] == [
        ("gpioa", "read", 0x04, 0x0),
        ("usart1", "write", 0x0C, 0x0),
        ("tim2", "write", 0x00, 0x1),
    ]


def test_partial_uart_scoring_and_mmio_value_divergence() -> None:
    oracle = RunResult(
        firmware="02_gpio_blink_uart",
        mode="oracle",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output="ODR=1 IDR=0\nBSRR_RST ODR=0\nGPIO_DONE\n",
        log_text="\n".join(
            [
                "12:00:00.00 [INFO] gpioPortA: ReadUInt32 from 0x04, returned 0x0",
                "12:00:00.01 [INFO] gpioPortC: WriteUInt32 to 0x10, value 0x20000000",
                "12:00:00.02 [INFO] gpioPortC: ReadUInt32 from 0x0C, returned 0x0",
            ]
        ),
    )
    worse = RunResult(
        firmware="02_gpio_blink_uart",
        mode="candidate",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output="ODR=1 IDR=1\nBSRR_RST ODR=1\nGPIO_DONE\n",
        log_text="\n".join(
            [
                "12:00:00.00 [INFO] gpioa: ReadUInt32 from 0x04, returned 0x44444444",
                "12:00:00.01 [INFO] gpioc: WriteUInt32 to 0x10, value 0x20000000",
                "12:00:00.02 [INFO] gpioc: ReadUInt32 from 0x0C, returned 0x2000",
            ]
        ),
    )
    better = RunResult(
        firmware="02_gpio_blink_uart",
        mode="candidate",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output="ODR=1 IDR=0\nBSRR_RST ODR=1\nGPIO_DONE\n",
        log_text=worse.log_text,
    )
    exact = RunResult(
        firmware="02_gpio_blink_uart",
        mode="candidate",
        compiled=True,
        timed_out=False,
        exit_code=0,
        uart_output=oracle.uart_output,
        log_text=oracle.log_text,
    )

    rep_worse = evaluate_run(oracle, worse)
    rep_better = evaluate_run(oracle, better)
    rep_exact = evaluate_run(oracle, exact)

    assert rep_worse.score < rep_better.score < rep_exact.score == 1.0
    assert "MMIO value mismatch (gpioa read 0x04)" in rep_worse.diagnosis
    assert "MMIO value mismatch (gpioc read 0x0C)" in rep_worse.diagnosis
    assert "expected 0x00000000, got 0x00002000" in rep_worse.diagnosis
    assert "prev write: gpioc 0x10 <= 0x20000000" in rep_worse.diagnosis
    assert "UART diff:" in rep_worse.diagnosis


def test_extract_compile_errors_catches_missing_device() -> None:
    from manual_emu.renode_runner import _extract_compile_errors

    errs = _extract_compile_errors("No such command or device: sysbus.usart1\n", "", "")
    assert errs == ["No such command or device: sysbus.usart1"]
