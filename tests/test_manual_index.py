"""Tests for manual_index."""

from pathlib import Path

from manual_emu.manual_index import ManualIndex, build_index


def test_build_save_load_and_search(tmp_path: Path) -> None:
    manual = tmp_path / "rm0008.md"
    manual.write_text(
        "# Reset and clock control RCC\n"
        "RCC_APB2ENR at offset 0x18 enables IOPAEN (bit 2) and USART1EN (bit 14).\n\n"
        "# Universal synchronous asynchronous receiver transmitter USART\n"
        "USART_SR at offset 0x00 has TXE (bit 7), TC (bit 6), and RXNE (bit 5).\n"
        "USART_DR is at offset 0x04.\n\n"
        "# General-purpose timers TIM2\n"
        "TIMx_CR1 at offset 0x00 has CEN (bit 0). TIMx_SR at offset 0x10 has UIF (bit 0).\n"
    )
    out_json = tmp_path / "index.json"
    idx = build_index(manual, out_path=out_json)

    assert len(idx.pages) == 3
    assert len(idx.toc) == 3

    loaded = ManualIndex.load(out_json)
    hits = loaded.search("USART_SR TXE", max_pages=2)
    assert hits
    assert hits[0].page == 2

    page_slice = loaded.get_pages(2, 3)
    assert [p.page for p in page_slice] == [2, 3]
    formatted = loaded.format_excerpts(page_slice, max_chars=5000)
    assert "RM0008 Page 2" in formatted
    assert "TIMx_CR1" in formatted


def test_toc_contents_page_is_deprioritized(tmp_path: Path) -> None:
    manual = tmp_path / "toc_manual.txt"
    manual.write_text(
        "Contents\nUSART_SR ........................... 811\n"
        "\f\n"
        "27.6.1 Status register (USART_SR)\nOffset 0x00, reset 0x00C0. TXE bit 7.\n"
    )
    idx = build_index(manual)
    hits = idx.search("USART_SR", max_pages=2)
    assert hits[0].page == 2
