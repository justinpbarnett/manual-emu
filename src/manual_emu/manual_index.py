"""Chip reference manual PDF/text indexer and section retriever."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class ManualPage:
    """Single indexed page from a reference manual."""

    page: int
    text: str
    headings: list[str]


@dataclass
class TocEntry:
    """Table-of-contents entry pointing to a 1-based page number."""

    level: int
    title: str
    page: int


class ManualIndex:
    """In-memory searchable index over extracted manual pages and headings."""

    def __init__(self, source: str, pages: list[ManualPage], toc: list[TocEntry]) -> None:
        self.source = source
        self.pages = pages
        self.toc = toc
        self._by_page = {p.page: p for p in pages}

    def save(self, path: Path) -> Path:
        """Persist index to JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": self.source,
            "toc": [asdict(t) for t in self.toc],
            "pages": [asdict(p) for p in self.pages],
        }
        path.write_text(json.dumps(payload, indent=2))
        return path

    @classmethod
    def load(cls, path: Path) -> ManualIndex:
        """Load index from JSON."""
        data = json.loads(path.read_text())
        toc = [TocEntry(**t) for t in data.get("toc", [])]
        pages = [ManualPage(**p) for p in data.get("pages", [])]
        return cls(source=data.get("source", ""), pages=pages, toc=toc)

    def get_pages(self, start: int, end: int) -> list[ManualPage]:
        """Return pages in the inclusive 1-based range [start, end]."""
        return [self._by_page[n] for n in range(start, end + 1) if n in self._by_page]

    def search(self, query: str, max_pages: int = 6) -> list[ManualPage]:
        """Return the most relevant manual pages for a register or peripheral query."""
        tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) >= 2]
        if not tokens:
            return self.pages[:max_pages]

        phrase = query.strip().lower()
        scored: list[tuple[float, ManualPage]] = []
        for page in self.pages:
            text_l = page.text.lower()
            head_l = " ".join(page.headings).lower()
            score = 0.0
            if phrase and phrase in text_l:
                score += 12.0
            if phrase and phrase in head_l:
                score += 18.0
            for tok in tokens:
                hits = text_l.count(tok)
                if hits:
                    weight = 2.5 if "_" in tok or any(c.isdigit() for c in tok) else 1.2
                    score += min(hits, 8) * weight
                if tok in head_l:
                    score += 6.0
            if score > 0:
                first_lines = [ln.strip() for ln in text_l.splitlines() if ln.strip()][:3]
                dot_lines = sum(1 for ln in text_l.splitlines() if "....." in ln)
                if any("contents" in ln for ln in first_lines) or dot_lines >= 5:
                    score *= 0.1
                scored.append((score, page))

        scored.sort(key=lambda item: (-item[0], item[1].page))
        return [page for _, page in scored[:max_pages]]

    def format_excerpts(self, pages: list[ManualPage], max_chars: int = 16000) -> str:
        """Format selected pages into a bounded prompt excerpt block."""
        chunks: list[str] = []
        used = 0
        for p in pages:
            header = f"--- RM0008 Page {p.page}"
            if p.headings:
                header += f" ({' | '.join(p.headings[:2])})"
            header += " ---\n"
            block = header + p.text.strip() + "\n"
            if used + len(block) > max_chars and chunks:
                break
            chunks.append(block)
            used += len(block)
        return "\n".join(chunks)


def _extract_pdf(manual_path: Path) -> tuple[list[ManualPage], list[TocEntry]]:
    import fitz

    doc = fitz.open(manual_path)
    toc = [
        TocEntry(level=int(lvl), title=str(title).strip(), page=int(pg))
        for lvl, title, pg in doc.get_toc()
    ]
    headings_by_page: dict[int, list[str]] = {}
    for entry in toc:
        headings_by_page.setdefault(entry.page, []).append(entry.title)

    pages: list[ManualPage] = []
    for idx, page in enumerate(doc, start=1):
        text = page.get_text("text")
        pages.append(ManualPage(page=idx, text=text, headings=headings_by_page.get(idx, [])))
    doc.close()
    return pages, toc


def _extract_text_manual(manual_path: Path) -> tuple[list[ManualPage], list[TocEntry]]:
    raw = manual_path.read_text()
    if "\f" in raw:
        raw_pages = [chunk.strip() for chunk in raw.split("\f") if chunk.strip()]
    else:
        chunks = re.split(r"(?=^#{1,2}\s+)", raw, flags=re.M)
        raw_pages = [chunk.strip() for chunk in chunks if chunk.strip()]
        if not raw_pages:
            raw_pages = [raw]

    pages: list[ManualPage] = []
    toc: list[TocEntry] = []
    for idx, chunk in enumerate(raw_pages, start=1):
        headings = [
            line.lstrip("# ").strip() for line in chunk.splitlines() if line.startswith("#")
        ]
        for h in headings:
            toc.append(TocEntry(level=1, title=h, page=idx))
        pages.append(ManualPage(page=idx, text=chunk, headings=headings))
    return pages, toc


def build_index(manual_path: Path, out_path: Path | None = None) -> ManualIndex:
    """Build a ManualIndex from a PDF or Markdown/text manual and optionally save it."""
    if manual_path.suffix.lower() == ".pdf":
        pages, toc = _extract_pdf(manual_path)
    else:
        pages, toc = _extract_text_manual(manual_path)

    index = ManualIndex(source=str(manual_path), pages=pages, toc=toc)
    if out_path is not None:
        index.save(out_path)
    return index
