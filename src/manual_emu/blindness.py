"""Blindness checks ensuring synthesized models never reference Renode STM32 oracle code."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path


class BlindnessViolation(ValueError):
    """Raised when prompts, templates, or generated code leak Renode STM32 oracle internals."""


FORBIDDEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bSTM32_[A-Za-z0-9_]+\b", re.I),
    re.compile(r"\bSTM32F\d+[A-Za-z0-9]*_[A-Za-z0-9_]+\b", re.I),
    re.compile(r"\bSTM32(?:F\d+[A-Za-z0-9_]*)?GPIOPort\b", re.I),
    re.compile(r"platforms/cpus/stm32[a-z0-9_]*\.repl", re.I),
    re.compile(r"stm32f103_oracle\.repl", re.I),
    re.compile(r"Antmicro\.Renode\.Peripherals\.[A-Za-z]+\.STM32", re.I),
)


def check_text(text: str, label: str = "content") -> None:
    """Verify text contains no forbidden Renode vendor STM32 references."""
    for lineno, line in enumerate(text.splitlines(), start=1):
        for pattern in FORBIDDEN_PATTERNS:
            match = pattern.search(line)
            if match:
                raise BlindnessViolation(
                    f"Blindness violation in {label}:{lineno}: matched '{match.group(0)}'"
                )


def check_files(paths: Iterable[Path]) -> None:
    """Run check_text across all given files."""
    for path in paths:
        check_text(path.read_text(), label=str(path))
