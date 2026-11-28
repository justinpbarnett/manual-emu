# Renode C# Peripheral Interface Contract

You are synthesizing standalone Renode C# peripheral models that are compiled at runtime via `include @generated/<File>.cs` and mounted onto a bare Cortex-M3 bus (`flash`, `sram`, `nvic`, `cpu`).

## Required namespaces & class conventions

- Put all generated classes in namespace `Antmicro.Renode.Peripherals.Synthesized`.
- Implement `IDoubleWordPeripheral` and `IProvidesRegisterCollection<DoubleWordRegisterCollection>` (and `IKnownSize` with `public long Size => 0x400;` when appropriate).
- Constructor signature MUST be `public <ClassName>(IMachine machine)`.
- Always call `Registers.Reset()` inside `public void Reset()`.
- Use `this.Log(LogLevel.Info, "...")` for important state transitions, never `Console.WriteLine`.
- Do NOT inherit from or reference any existing vendor peripheral classes.

## Target classes & bus mounting

The test harness mounts up to 5 synthesized peripherals at these base addresses:
1. `SynRcc` (`SynRcc.cs`) @ `sysbus <0x40021000, +0x400>`
2. `SynGpioA` (`SynGpioA.cs`) @ `sysbus <0x40010800, +0x400>`
3. `SynGpioC` (`SynGpioC.cs`) @ `sysbus <0x40011000, +0x400>`
4. `SynUsart1` (`SynUsart1.cs`) @ `sysbus <0x40013800, +0x400>`, `IRQ -> nvic@37`
5. `SynTim2` (`SynTim2.cs`) @ `sysbus <0x40000000, +0x400>`, `IRQ -> nvic@28`

## Minimal C# Skeletons

### 1. Register-based MMIO peripheral (`IDoubleWordPeripheral`)

```csharp
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure.Registers;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Synthesized
{
    public class ExampleDevice : IDoubleWordPeripheral, IProvidesRegisterCollection<DoubleWordRegisterCollection>, IKnownSize
    {
        public ExampleDevice(IMachine machine)
        {
            Registers = new DoubleWordRegisterCollection(this);
            DefineRegisters();
        }

        public uint ReadDoubleWord(long offset) => Registers.Read(offset);
        public void WriteDoubleWord(long offset, uint value) => Registers.Write(offset, value);
        public void Reset() => Registers.Reset();

        public DoubleWordRegisterCollection Registers { get; }
        public long Size => 0x400;

        private void DefineRegisters()
        {
            Registers.Define(0x00, resetValue: 0x00000000)
                .WithFlag(0, out enableFlag, name: "EN")
                .WithValueField(1, 7, out modeField, name: "MODE")
                .WithReservedBits(8, 24);
        }

        private IFlagRegisterField enableFlag;
        private IValueRegisterField modeField;
    }
}
```

### 2. UART peripheral (`IUART`) with TX, RX, and IRQ

To integrate with Renode's `CreateFileBackend` and `WriteChar` testing hooks, a UART model MUST implement `IUART`:

```csharp
using System;
using Antmicro.Migrant;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure.Registers;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Synthesized
{
    public class ExampleUart : IUART, IDoubleWordPeripheral, IProvidesRegisterCollection<DoubleWordRegisterCollection>, IKnownSize
    {
        public ExampleUart(IMachine machine)
        {
            IRQ = new GPIO();
            Registers = new DoubleWordRegisterCollection(this);
            DefineRegisters();
        }

        public GPIO IRQ { get; }
        public DoubleWordRegisterCollection Registers { get; }
        public long Size => 0x400;

        public Bits StopBits => Bits.One;
        public Parity ParityBit => Parity.None;
        public uint BaudRate => 115200;

        [field: Transient]
        public event Action<byte> CharReceived;

        // Called by Renode when host/test injects a byte INTO the UART RX side
        public void WriteChar(byte value)
        {
            rxByte = value;
            rxReady = true;
            UpdateInterrupts();
        }

        // Call this when firmware writes a byte to the TX data register
        protected void TransmitByte(byte value)
        {
            CharReceived?.Invoke(value);
        }

        public uint ReadDoubleWord(long offset) => Registers.Read(offset);
        public void WriteDoubleWord(long offset, uint value) => Registers.Write(offset, value);

        public void Reset()
        {
            Registers.Reset();
            rxByte = 0;
            rxReady = false;
            IRQ.Unset();
        }

        private void UpdateInterrupts()
        {
            // Assert IRQ.Set(condition) based on status & interrupt enable bits
        }

        private void DefineRegisters() { /* define from manual */ }

        private byte rxByte;
        private bool rxReady;
    }
}
```

### 3. Timer peripheral with `LimitTimer` and NVIC `GPIO`

Use `Antmicro.Renode.Time.LimitTimer` (`Direction.Ascending`, `WorkMode.Periodic`, `eventEnabled: true`) for periodic tick interrupts:

```csharp
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure.Registers;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Synthesized
{
    public class ExampleTimer : IDoubleWordPeripheral, IProvidesRegisterCollection<DoubleWordRegisterCollection>, IKnownSize
    {
        public ExampleTimer(IMachine machine)
        {
            IRQ = new GPIO();
            Registers = new DoubleWordRegisterCollection(this);
            timer = new LimitTimer(machine.ClockSource, 72000000, this, "timer",
                limit: 0xFFFF, direction: Direction.Ascending, enabled: false,
                workMode: WorkMode.Periodic, eventEnabled: true);
            timer.LimitReached += OnLimitReached;
            DefineRegisters();
        }

        public GPIO IRQ { get; }
        public DoubleWordRegisterCollection Registers { get; }
        public long Size => 0x400;

        public uint ReadDoubleWord(long offset) => Registers.Read(offset);
        public void WriteDoubleWord(long offset, uint value) => Registers.Write(offset, value);

        public void Reset()
        {
            Registers.Reset();
            timer.Reset();
            IRQ.Unset();
        }

        private void OnLimitReached()
        {
            // Set status flag and call IRQ.Set(flag && irqEnable)
        }

        private void DefineRegisters() { /* define from manual */ }

        private readonly LimitTimer timer;
    }
}
```
