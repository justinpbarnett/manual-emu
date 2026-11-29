"""MMIO trace parsing, polling-loop diagnosis, and Oracle vs Candidate scoring."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from manual_emu.renode_runner import RunResult

_MMIO_LINE_RE = re.compile(
    r"\[(?:INFO|DEBUG|WARNING)\]\s+([A-Za-z0-9_]+):\s+"
    r"(?:\[[^\]]+\]\s+)?"
    r"(Read|Write)(?:Byte|Word|DoubleWord|QuadWord|UInt8|UInt16|UInt32|UInt64)?\s+"
    r"(?:from|to)\s+0x([0-9A-Fa-f]+)(?:\s*\([^)]*\))?,\s+"
    r"(?:returned|value)\s+0x([0-9A-Fa-f]+)"
)

_PERIPHERAL_ALIASES: dict[str, str] = {
    "gpioporta": "gpioa",
    "gpioportc": "gpioc",
    "timer2": "tim2",
}


@dataclass(frozen=True)
class MmioEvent:
    """Single MMIO read or write captured from Renode LogPeripheralAccess."""

    peripheral: str
    op: str
    offset: int
    value: int
    raw: str


@dataclass(frozen=True)
class PollingLoop:
    """Hot repeated-read spin indicating a missing or inverted status bit."""

    peripheral: str
    offset: int
    value: int
    count: int


@dataclass
class EvalReport:
    """Deterministic comparison of a Candidate run against an Oracle run."""

    firmware: str
    compiled: bool
    timed_out: bool
    uart_exact_match: bool
    uart_diff: str
    expected_uart: str
    actual_uart: str
    polling_loops: list[PollingLoop]
    mmio_similarity: float
    first_divergence: str
    oracle_event_count: int
    candidate_event_count: int
    score: float
    diagnosis: str


def parse_mmio_trace(log_text: str) -> list[MmioEvent]:
    """Parse Renode LogPeripheralAccess lines into MmioEvent records."""
    events: list[MmioEvent] = []
    for line in log_text.splitlines():
        match = _MMIO_LINE_RE.search(line)
        if not match:
            continue
        peripheral, op, offset_hex, value_hex = match.groups()
        norm_peripheral = _PERIPHERAL_ALIASES.get(peripheral.lower(), peripheral.lower())
        events.append(
            MmioEvent(
                peripheral=norm_peripheral,
                op=op.lower(),
                offset=int(offset_hex, 16),
                value=int(value_hex, 16),
                raw=line.strip(),
            )
        )
    return events


def detect_polling_loops(events: list[MmioEvent], min_repeat: int = 20) -> list[PollingLoop]:
    """Detect consecutive identical MMIO reads that signal a firmware spin hang."""
    loops: list[PollingLoop] = []
    seen: set[tuple[str, int, int]] = set()
    run_key: tuple[str, int, int] | None = None
    run_count = 0

    def _flush() -> None:
        if run_key is not None and run_count >= min_repeat and run_key not in seen:
            seen.add(run_key)
            loops.append(
                PollingLoop(
                    peripheral=run_key[0],
                    offset=run_key[1],
                    value=run_key[2],
                    count=run_count,
                )
            )

    for ev in events:
        if ev.op == "read":
            key = (ev.peripheral, ev.offset, ev.value)
            if key == run_key:
                run_count += 1
            else:
                _flush()
                run_key = key
                run_count = 1
        else:
            _flush()
            run_key = None
            run_count = 0
    _flush()
    return loops


def _collapse_repeats(
    events: list[MmioEvent], max_consecutive: int = 3
) -> list[tuple[str, str, int]]:
    """Collapse long polling runs so trace similarity measures control-flow fidelity."""
    seq: list[tuple[str, str, int]] = []
    prev: tuple[str, str, int] | None = None
    streak = 0
    for ev in events:
        key = (ev.peripheral, ev.op, ev.offset)
        if key == prev:
            streak += 1
        else:
            prev = key
            streak = 1
        if streak <= max_consecutive:
            seq.append(key)
    return seq


def _first_divergence(
    oracle_seq: list[tuple[str, str, int]], cand_seq: list[tuple[str, str, int]]
) -> str:
    limit = min(len(oracle_seq), len(cand_seq))
    for i in range(limit):
        if oracle_seq[i] != cand_seq[i]:
            op_p, op_k, op_off = oracle_seq[i]
            cp_p, cp_k, cp_off = cand_seq[i]
            return (
                f"Step {i}: expected {op_p} {op_k} 0x{op_off:02X}, "
                f"got {cp_p} {cp_k} 0x{cp_off:02X}"
            )
    if len(oracle_seq) != len(cand_seq):
        return (
            f"Trace length mismatch: expected {len(oracle_seq)} collapsed events, "
            f"got {len(cand_seq)}"
        )
    return "none"


def _value_divergences_by_peripheral(
    oracle_events: list[MmioEvent],
    cand_events: list[MmioEvent],
    max_per_peripheral: int = 3,
) -> list[str]:
    oracle_by_p: dict[str, list[MmioEvent]] = {}
    cand_by_p: dict[str, list[MmioEvent]] = {}
    for ev in oracle_events:
        oracle_by_p.setdefault(ev.peripheral, []).append(ev)
    for ev in cand_events:
        cand_by_p.setdefault(ev.peripheral, []).append(ev)

    lines: list[str] = []
    for p, ora_list in oracle_by_p.items():
        cand_list = cand_by_p.get(p)
        if not cand_list:
            continue
        last_write: MmioEvent | None = None
        seen_keys: set[tuple[str, int]] = set()
        emitted = 0
        for oe, ce in zip(ora_list, cand_list, strict=False):
            if (oe.op, oe.offset) == (ce.op, ce.offset) and oe.value != ce.value:
                key = (ce.op, ce.offset)
                if key not in seen_keys:
                    seen_keys.add(key)
                    prev = (
                        f" (prev write: {last_write.peripheral} "
                        f"0x{last_write.offset:02X} <= 0x{last_write.value:08X})"
                        if last_write is not None
                        else ""
                    )
                    lines.append(
                        f"MMIO value mismatch ({ce.peripheral} {ce.op} "
                        f"0x{ce.offset:02X}): expected 0x{oe.value:08X}, got 0x{ce.value:08X}{prev}"
                    )
                    emitted += 1
                    if emitted >= max_per_peripheral:
                        break
            if ce.op == "write":
                last_write = ce
    return lines


def evaluate_run(oracle: RunResult, candidate: RunResult) -> EvalReport:
    """Compare a Candidate run against an Oracle run and produce a repair diagnosis."""
    expected_uart = oracle.uart_output.replace("\r\n", "\n")
    actual_uart = candidate.uart_output.replace("\r\n", "\n")
    uart_exact_match = candidate.compiled and (expected_uart == actual_uart)
    if expected_uart == actual_uart:
        uart_similarity = 1.0
    elif not expected_uart or not actual_uart:
        uart_similarity = 0.0
    else:
        uart_similarity = difflib.SequenceMatcher(None, expected_uart, actual_uart).ratio()
    uart_diff = "\n".join(
        difflib.unified_diff(
            expected_uart.splitlines(),
            actual_uart.splitlines(),
            fromfile="oracle.uart",
            tofile="candidate.uart",
            lineterm="",
        )
    )

    oracle_events = parse_mmio_trace(oracle.log_text)
    cand_events = parse_mmio_trace(candidate.log_text)
    polling_loops = detect_polling_loops(cand_events)

    oracle_seq = _collapse_repeats(oracle_events)
    cand_seq = _collapse_repeats(cand_events)
    if not oracle_seq and not cand_seq:
        mmio_similarity = 1.0 if candidate.compiled else 0.0
    elif not oracle_seq or not cand_seq:
        mmio_similarity = 0.0
    else:
        mmio_similarity = round(difflib.SequenceMatcher(None, oracle_seq, cand_seq).ratio(), 4)

    first_div = _first_divergence(oracle_seq, cand_seq)
    val_divs = _value_divergences_by_peripheral(oracle_events, cand_events)

    score = 0.0
    if candidate.compiled:
        score += 0.1
        if not candidate.timed_out and not polling_loops:
            score += 0.2
        if uart_exact_match:
            score += 0.5
        else:
            score += 0.4 * uart_similarity
        score += 0.2 * mmio_similarity
    score = round(score, 4)

    diag_parts: list[str] = []
    if not candidate.compiled:
        diag_parts.append("C# compilation failed:\n" + "\n".join(candidate.compile_errors[:8]))
    else:
        if candidate.timed_out:
            diag_parts.append("Simulation timed out before completion.")
        if polling_loops:
            for loop in polling_loops:
                diag_parts.append(
                    f"Polling hang detected: {loop.peripheral} offset 0x{loop.offset:02X} "
                    f"read {loop.count}x returning 0x{loop.value:08X}."
                )
        if not uart_exact_match:
            diag_parts.append(
                f"UART mismatch.\nExpected:\n{expected_uart!r}\nActual:\n{actual_uart!r}"
            )
            if uart_diff:
                diag_parts.append(f"UART diff:\n{uart_diff}")
            diag_parts.extend(val_divs)
        if first_div != "none":
            diag_parts.append(f"First MMIO divergence: {first_div}")
        if not diag_parts:
            diag_parts.append("PASS: Exact UART output and clean MMIO execution.")

    return EvalReport(
        firmware=oracle.firmware,
        compiled=candidate.compiled,
        timed_out=candidate.timed_out,
        uart_exact_match=uart_exact_match,
        uart_diff=uart_diff,
        expected_uart=expected_uart,
        actual_uart=actual_uart,
        polling_loops=polling_loops,
        mmio_similarity=mmio_similarity,
        first_divergence=first_div,
        oracle_event_count=len(oracle_events),
        candidate_event_count=len(cand_events),
        score=score,
        diagnosis="\n".join(diag_parts),
    )
