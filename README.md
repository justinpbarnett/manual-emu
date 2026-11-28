# manual-emu

Synthesize faithful microcontroller MMIO peripheral emulators directly from the vendor's reference manual PDF (`RM0008` for STM32F103), verified mechanically against real bare-metal firmware in headless Renode.

## How the loop works

1. **Index the manual**: `manual-emu index-manual` extracts searchable pages and chapter headings from `RM0008`.
2. **Establish the oracle**: `manual-emu run-oracle` executes 4 bare-metal STM32F103 ELFs on Renode's built-in `stm32f103.repl`, recording reference UART output and `LogPeripheralAccess` MMIO traces.
3. **Blind synthesis & repair**: The agent only sees `RM0008` excerpts, a generic Renode C# peripheral interface contract, and candidate execution feedback (C# compile errors, UART diffs, hot polling-loop diagnosis, and MMIO divergence). `blindness.py` blocks any reference to Renode's built-in `STM32_*` classes.
4. **Curriculum + Best-of-N**: Generates `N` candidate implementations in parallel (`vLLM` continuous batching on Colab G4), compiles and runs each against `stm32f103_stripped.repl` (CPU + Flash + SRAM + NVIC only), keeps the highest-scoring candidate across all unlocked firmwares without regressions, and checkpoints every round.

## Quickstart

```bash
uv sync --dev
uv run pytest -v
```

See [colab/manual_emu_g4.ipynb](colab/manual_emu_g4.ipynb) for the self-contained Google Colab G4 (96 GB RTX PRO 6000 Blackwell) runner, or launch it directly:

- [Open in Google Colab](https://colab.research.google.com/github/justinpbarnett/manual-emu/blob/main/colab/manual_emu_g4.ipynb)
