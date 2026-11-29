"""Headless Renode execution wrapper for Oracle and synthesized Candidate platforms."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from manual_emu.blindness import check_files


@dataclass(frozen=True)
class FirmwareSpec:
    """Benchmark firmware definition and expected runtime hooks."""

    name: str
    elf_relpath: str
    run_for: str = "0:00:02"
    peripherals: tuple[str, ...] = ("rcc", "gpioa", "usart1")
    rx_inject: tuple[tuple[str, str], ...] = ()
    manual_queries: tuple[str, ...] = ()


BENCHMARKS: dict[str, FirmwareSpec] = {
    "01_uart_hello": FirmwareSpec(
        name="01_uart_hello",
        elf_relpath="firmware/build/01_uart_hello.elf",
        run_for="0:00:01",
        peripherals=("rcc", "gpioa", "usart1"),
        manual_queries=(
            "RCC_APB2ENR",
            "GPIOx_CRH",
            "USART_SR",
            "USART_DR",
            "USART_BRR",
            "USART_CR1",
        ),
    ),
    "02_gpio_blink_uart": FirmwareSpec(
        name="02_gpio_blink_uart",
        elf_relpath="firmware/build/02_gpio_blink_uart.elf",
        run_for="0:00:01",
        peripherals=("rcc", "gpioa", "gpioc", "usart1"),
        manual_queries=(
            "GPIOx_CRH",
            "GPIOx_IDR",
            "GPIOx_ODR",
            "GPIOx_BSRR",
            "GPIOx_BRR",
            "RCC_APB2ENR",
        ),
    ),
    "03_tim2_irq_uart": FirmwareSpec(
        name="03_tim2_irq_uart",
        elf_relpath="firmware/build/03_tim2_irq_uart.elf",
        run_for="0:00:05",
        peripherals=("rcc", "gpioa", "usart1", "tim2"),
        manual_queries=(
            "RCC_APB1ENR",
            "TIMx_CR1",
            "TIMx_DIER",
            "TIMx_SR",
            "TIMx_EGR",
            "TIMx_PSC",
            "TIMx_ARR",
        ),
    ),
    "04_uart_rx_echo": FirmwareSpec(
        name="04_uart_rx_echo",
        elf_relpath="firmware/build/04_uart_rx_echo.elf",
        run_for="0:00:01",
        peripherals=("rcc", "gpioa", "usart1"),
        rx_inject=(("0:00:00.2", "ping\n"),),
        manual_queries=("USART_SR RXNE", "USART_DR", "USART_CR1 RXNEIE RE"),
    ),
}

# Mapping from canonical peripheral key -> (C# filename, C# full class, sysbus slot, IRQ wiring)
PERIPHERAL_MOUNT_SPEC: dict[str, tuple[str, str, str, str | None]] = {
    "rcc": ("SynRcc.cs", "Synthesized.SynRcc", "sysbus <0x40021000, +0x400>", None),
    "gpioa": ("SynGpioA.cs", "Synthesized.SynGpioA", "sysbus <0x40010800, +0x400>", None),
    "gpioc": ("SynGpioC.cs", "Synthesized.SynGpioC", "sysbus <0x40011000, +0x400>", None),
    "usart1": (
        "SynUsart1.cs",
        "Synthesized.SynUsart1",
        "sysbus <0x40013800, +0x400>",
        "IRQ -> nvic@37",
    ),
    "tim2": ("SynTim2.cs", "Synthesized.SynTim2", "sysbus <0x40000000, +0x400>", "IRQ -> nvic@28"),
}

ORACLE_PERIPHERAL_NAMES: dict[str, str] = {
    "rcc": "rcc",
    "gpioa": "gpioPortA",
    "gpioc": "gpioPortC",
    "usart1": "usart1",
    "tim2": "timer2",
}

_CS_ERROR_RE = re.compile(r"(error CS\d+:|Compilation error|Could not compile|Exception)", re.I)
_CS_LOC_RE = re.compile(r"([^\s:]+\.cs)\((\d+),\d+\):")


@dataclass
class RunResult:
    """Captured output of a single Renode simulation run."""

    firmware: str
    mode: str
    compiled: bool
    timed_out: bool
    exit_code: int
    uart_output: str
    log_text: str
    compile_errors: list[str] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""


def resolve_renode_bin(explicit: str | None = None) -> str:
    """Resolve the Renode binary path from argument, env var, or PATH."""
    return explicit or os.environ.get("RENODE_BIN") or "renode"


def build_candidate_platform(
    generated_dir: Path,
    stripped_repl: Path,
    out_repl: Path,
    peripherals: tuple[str, ...],
) -> list[Path]:
    """Build a candidate .repl mounting synthesized peripherals onto the stripped core."""
    cs_files: list[Path] = []
    repl_lines = [stripped_repl.read_text().rstrip(), ""]

    for key in peripherals:
        filename, cls_name, bus_spec, irq_line = PERIPHERAL_MOUNT_SPEC[key]
        cs_path = generated_dir / filename
        if not cs_path.exists():
            continue
        cs_files.append(cs_path)
        repl_lines.append(f"{key}: {cls_name} @ {bus_spec}")
        if irq_line:
            repl_lines.append(f"    {irq_line}")
        repl_lines.append("")

    out_repl.parent.mkdir(parents=True, exist_ok=True)
    out_repl.write_text("\n".join(repl_lines))
    check_files([*cs_files, out_repl])
    return cs_files


def build_resc_script(
    platform_repl: Path,
    elf_path: Path,
    uart_log: Path,
    renode_log: Path,
    spec: FirmwareSpec,
    include_cs: list[Path] | None = None,
    mode: str = "candidate",
) -> str:
    """Create a headless, deterministic Renode .resc execution script."""
    lines: list[str] = [f"logFile @{renode_log.resolve()}"]
    for cs in include_cs or []:
        lines.append(f"include @{cs.resolve()}")

    lines.extend(
        [
            "mach create",
            f"machine LoadPlatformDescription @{platform_repl.resolve()}",
            f"sysbus LoadELF @{elf_path.resolve()}",
        ]
    )

    if "usart1" in spec.peripherals:
        lines.append(f"sysbus.usart1 CreateFileBackend @{uart_log.resolve()} true")

    for p in spec.peripherals:
        if p == "rcc":
            continue
        renode_name = ORACLE_PERIPHERAL_NAMES.get(p, p) if mode == "oracle" else p
        lines.append(f"sysbus LogPeripheralAccess sysbus.{renode_name} true")

    if spec.rx_inject:
        for delay, payload in spec.rx_inject:
            lines.append(f'emulation RunFor "{delay}"')
            for ch in payload.encode("utf-8"):
                lines.append(f"sysbus.usart1 WriteChar 0x{ch:02X}")
                lines.append('emulation RunFor "0:00:00.01"')
    lines.append(f'emulation RunFor "{spec.run_for}"')
    lines.append("quit")
    return "\n".join(lines) + "\n"


def _extract_compile_errors(stdout: str, stderr: str, log_text: str) -> list[str]:
    errors: list[str] = []
    for source in (stdout, stderr, log_text):
        for line in source.splitlines():
            if _CS_ERROR_RE.search(line):
                stripped = line.strip()
                if stripped not in errors:
                    errors.append(stripped)
                    loc = _CS_LOC_RE.search(stripped)
                    if loc:
                        cs_path = Path(loc.group(1))
                        lineno = int(loc.group(2))
                        if cs_path.is_file():
                            cs_lines = cs_path.read_text(errors="ignore").splitlines()
                            if 1 <= lineno <= len(cs_lines):
                                errors.append(f"  -> Line {lineno}: {cs_lines[lineno - 1].strip()}")
    return errors[:25]


def _decode_exc_stream(stream: str | bytes | None) -> str:
    if isinstance(stream, bytes):
        return stream.decode(errors="ignore")
    return stream or ""


def run_renode(
    spec: FirmwareSpec,
    mode: str,
    platform_repl: Path,
    elf_path: Path,
    work_dir: Path,
    include_cs: list[Path] | None = None,
    renode_bin: str | None = None,
    timeout_s: int = 30,
) -> RunResult:
    """Execute a Renode simulation headlessly and return UART + MMIO log outputs."""
    work_dir.mkdir(parents=True, exist_ok=True)
    uart_log = work_dir / f"{spec.name}.{mode}.uart.txt"
    renode_log = work_dir / f"{spec.name}.{mode}.renode.log"
    resc_path = work_dir / f"{spec.name}.{mode}.resc"

    for p in (uart_log, renode_log):
        if p.exists():
            p.unlink()

    resc_text = build_resc_script(
        platform_repl=platform_repl,
        elf_path=elf_path,
        uart_log=uart_log,
        renode_log=renode_log,
        spec=spec,
        include_cs=include_cs,
        mode=mode,
    )
    resc_path.write_text(resc_text)

    cmd = [
        resolve_renode_bin(renode_bin),
        "--disable-xwt",
        "--console",
        "-e",
        f"i @{resc_path.resolve()}",
    ]
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            input="",
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        exit_code = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        stdout = _decode_exc_stream(exc.stdout)
        stderr = _decode_exc_stream(exc.stderr)

    uart_output = uart_log.read_text(errors="ignore") if uart_log.exists() else ""
    log_text = renode_log.read_text(errors="ignore") if renode_log.exists() else ""
    compile_errors = _extract_compile_errors(stdout, stderr, log_text)
    compiled = (exit_code == 0 or timed_out) and not any(
        "CS" in err or "compile" in err.lower() for err in compile_errors
    )

    return RunResult(
        firmware=spec.name,
        mode=mode,
        compiled=compiled,
        timed_out=timed_out,
        exit_code=exit_code,
        uart_output=uart_output,
        log_text=log_text,
        compile_errors=compile_errors,
        stdout=stdout,
        stderr=stderr,
    )
