# Glossary

Shared terminology for `manual-emu`.

- **Oracle**: Headless Renode running the stock `stm32f103_oracle.repl` platform to produce ground-truth UART output and MMIO access traces for each benchmark firmware.
- **Candidate**: A set of agent-synthesized C# peripheral models (`SynRcc.cs`, `SynUsart1.cs`, `SynGpioA.cs`, `SynGpioC.cs`, `SynTim2.cs`) mounted on `stm32f103_stripped.repl` (CPU, Flash, SRAM, and NVIC only).
- **Peripheral Model**: A runtime-compiled C# class implementing `IDoubleWordPeripheral` (and optionally `IUART`, `GPIO IRQ`, `LimitTimer`) representing one hardware block from the chip reference manual.
- **MMIO Trace**: The ordered sequence of memory-mapped register reads and writes emitted by Renode's `LogPeripheralAccess` during a firmware run.
- **Trace Diff**: Normalized comparison between the Oracle and Candidate MMIO event sequences, identifying the first divergence point and computing `mmio_similarity`.
- **Polling-Loop Diagnosis**: Detection of hot repeated-read spins (`>= 20` consecutive identical reads to the same `(peripheral, offset)` returning the same value), pinpointing the exact status bit blocking firmware progress.
- **Blindness Check**: Automated guard in `blindness.py` that rejects any prompt, template, or generated C# file referencing Renode's built-in `STM32_*` peripheral classes or `platforms/cpus/stm32f103.repl`.
- **Synthesis Round**: One iteration of querying `RM0008`, generating `N` parallel candidates, running blindness + Renode evaluation across active curriculum stages, and checkpointing any strict improvement.
