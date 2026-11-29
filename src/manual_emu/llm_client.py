"""OpenAI-compatible LLM client and C# multi-file response parser."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class LLMResponse:
    """Model completion payload plus token accounting."""

    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient(Protocol):
    """Minimal protocol satisfied by OpenAICompatClient and test fakes."""

    def complete(
        self,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_tokens: int = 8192,
    ) -> LLMResponse: ...


class OpenAICompatClient:
    """Thin client for vLLM / OpenAI-compatible local or remote endpoints."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000/v1",
        api_key: str = "EMPTY",
        model: str = "Qwen/Qwen2.5-Coder-32B-Instruct",
        timeout: float = 600.0,
    ) -> None:
        from openai import OpenAI

        self.model = model
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1)

    def complete(
        self,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_tokens: int = 8192,
    ) -> LLMResponse:
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        choice = resp.choices[0].message.content or ""
        usage = resp.usage
        return LLMResponse(
            content=choice,
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        )


_FENCE_RE = re.compile(
    r"(?:(?:^|\n)(?://\s*FILE:\s*|#{1,4}\s*|\*\*)?([A-Za-z0-9_.-]+\.cs)\*?\*?\s*\n\s*)?"
    r"```(?:csharp|cs|c#)?\s*\n(.*?)```",
    re.S | re.I,
)
_FILE_HEADER_RE = re.compile(r"^\s*//\s*FILE:\s*([A-Za-z0-9_.-]+\.cs)\s*$", re.M)


def _strip_markdown_fences(code: str) -> str:
    """Remove leading/trailing markdown code fences and any trailing prose."""
    lines = code.strip().splitlines()
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            lines = lines[:i]
            break
    stripped = "\n".join(lines).strip()
    return (stripped + "\n") if stripped else ""


def parse_csharp_files(text: str, allowed_files: set[str] | None = None) -> dict[str, str]:
    """Extract named C# files from fenced code blocks or `// FILE: Name.cs` markers."""
    extracted: dict[str, str] = {}

    for match in _FENCE_RE.finditer(text):
        outer_name, block = match.group(1), match.group(2)
        markers = list(_FILE_HEADER_RE.finditer(block))
        if markers:
            for idx, m in enumerate(markers):
                fname = Path(m.group(1)).name
                start = m.end()
                end = markers[idx + 1].start() if idx + 1 < len(markers) else len(block)
                code = _strip_markdown_fences(block[start:end])
                if code and (allowed_files is None or fname in allowed_files):
                    extracted[fname] = code
        elif outer_name:
            fname = Path(outer_name).name
            code = _strip_markdown_fences(block)
            if code and (allowed_files is None or fname in allowed_files):
                extracted[fname] = code

    if not extracted:
        # Fallback: split whole response on // FILE: markers if model omitted or broke fences
        markers = list(_FILE_HEADER_RE.finditer(text))
        for idx, m in enumerate(markers):
            fname = Path(m.group(1)).name
            start = m.end()
            end = markers[idx + 1].start() if idx + 1 < len(markers) else len(text)
            code = _strip_markdown_fences(text[start:end])
            if code and (allowed_files is None or fname in allowed_files):
                extracted[fname] = code

    return extracted
