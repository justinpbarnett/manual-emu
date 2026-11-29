# Renode C# Peripheral Interface Contract

You are synthesizing standalone Renode C# peripheral models that are compiled at runtime via `include @generated/<File>.cs` and mounted onto a bare Cortex-M3 bus (`flash`, `sram`, `nvic`, `cpu`).

## Required namespaces & class conventions

- Put all generated classes in namespace `Antmicro.Renode.Peripherals.Synthesized`.
- Inherit from `BasicDoubleWordPeripheral, IKnownSize` (which implements `IDoubleWordPeripheral`, `IProvidesRegisterCollection<DoubleWordRegisterCollection>`, `ReadDoubleWord`, `WriteDoubleWord`, and base `Reset()`).
- Constructor signature MUST be `public <ClassName>(IMachine machine) : base(machine)`.
- Inside `Reset()`, call `base.Reset();` first, then reset any local fields/timers/IRQs.
- Define registers via `private enum Registers : long { ... }` and `Registers.<Name>.Define(this, resetValue)` inside `DefineRegisters()`.
- Use `this.Log(LogLevel.Info, "...")` for important state transitions, never `Console.WriteLine`.
- Do NOT inherit from or reference any existing vendor peripheral classes.

## Target classes & bus mounting

The test harness mounts up to 5 synthesized peripherals at these base addresses:
1. `SynRcc` (`SynRcc.cs`) @ `sysbus <0x40021000, +0x400>`
2. `SynGpioA` (`SynGpioA.cs`) @ `sysbus <0x40010800, +0x400>`
3. `SynGpioC` (`SynGpioC.cs`) @ `sysbus <0x40011000, +0x400>`
4. `SynUsart1` (`SynUsart1.cs`) @ `sysbus <0x40013800, +0x400>`, `IRQ -> nvic@37`
5. `SynTim2` (`SynTim2.cs`) @ `sysbus <0x40000000, +0x400>`, `IRQ -> nvic@28`

## Renode Register Builder Overload Rules

Use these exact verified signatures from Renode `DoubleWordRegisterExtensions` (`BasicDoubleWordPeripheral`):
- **Read-write with `out` field:**
  `.WithFlag(bit, out myFlag, name: "FLAG")`
  `.WithValueField(offset, width, out myField, name: "FIELD")`
- **Explicit `FieldMode` WITH `out` (`out` MUST come BEFORE `FieldMode`, otherwise `error CS1615`):**
  `.WithFlag(bit, out myFlag, FieldMode.Read, name: "FLAG")`
  `.WithValueField(offset, width, out myField, FieldMode.Read, name: "FIELD")`
- **Callbacks WITHOUT `out`:**
  `.WithFlag(bit, FieldMode.Read, valueProviderCallback: _ => ready, name: "READY")`
  `.WithValueField(offset, width, writeCallback: (_, v) => ..., valueProviderCallback: _ => ..., name: "DR")`
- **Never use `.WithBits(...)`** — it does not exist; use `.WithValueField`, `.WithFlag`, `.WithTag`, or `.WithReservedBits`.
- **In `Reset()`**, call `base.Reset();` first and only reset your own private fields, timers, and `IRQ.Unset();` (do NOT manually overwrite register fields after `base.Reset()`, which already restores every register's `resetValue`).
- **Field types:** `IFlagRegisterField.Value` is `bool` (never use the field object itself as a `bool`); `IValueRegisterField.Value` is `ulong` (cast `(uint)field.Value` when needed); `writeCallback` receives `(_, ulong val)` (cast `(uint)val` or `(byte)val`).
- **Never call `.Write(...)`, `.IsSet(...)`, or `.WithFlagSet(...)`** on fields or registers — read/assign `.Value` or store state in private `uint`/`bool` fields.
- **Bit numbers:** Double-check every bit position against the `Bit N <NAME>:` lines in the RM0008 excerpts.

## Minimal C# Skeletons

### 1. Register-based MMIO peripheral (`BasicDoubleWordPeripheral`)

```csharp
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure.Registers;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Synthesized
{
    public class ExampleDevice : BasicDoubleWordPeripheral, IKnownSize
    {
        public ExampleDevice(IMachine machine) : base(machine)
        {
            DefineRegisters();
        }

        public long Size => 0x400;

        private void DefineRegisters()
        {
            Registers.CTRL.Define(this, resetValue: 0x00000000)
                .WithFlag(0, out enableFlag, name: "EN")
                .WithValueField(1, 7, out modeField, name: "MODE")
                .WithReservedBits(8, 24);
        }

        private IFlagRegisterField enableFlag;
        private IValueRegisterField modeField;

        private enum Registers : long
        {
            CTRL = 0x00,
        }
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
    public class ExampleUart : BasicDoubleWordPeripheral, IUART, IKnownSize
    {
        public ExampleUart(IMachine machine) : base(machine)
        {
            IRQ = new GPIO();
            DefineRegisters();
        }

        public GPIO IRQ { get; }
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

        // Call this when firmware writes a byte to the TX data register.
        // Note: CharReceived?.Invoke(value) completes synchronously in Renode, so TX-empty/TX-complete flags should remain true after a TX write (never clear them permanently without a timer).
        protected void TransmitByte(byte value)
        {
            CharReceived?.Invoke(value);
        }

        public override void Reset()
        {
            base.Reset();
            rxByte = 0;
            rxReady = false;
            IRQ.Unset();
        }

        private void UpdateInterrupts()
        {
            // Assert IRQ.Set(condition) based on status & interrupt enable bits
        }

        private void DefineRegisters() { /* Registers.SR.Define(this, ...); */ }

        private byte rxByte;
        private bool rxReady;

        private enum Registers : long
        {
            SR = 0x00,
            DR = 0x04,
        }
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
    public class ExampleTimer : BasicDoubleWordPeripheral, IKnownSize
    {
        public ExampleTimer(IMachine machine) : base(machine)
        {
            IRQ = new GPIO();
            timer = new LimitTimer(machine.ClockSource, 72000000, this, "timer",
                limit: 0xFFFF, direction: Direction.Ascending, enabled: false,
                workMode: WorkMode.Periodic, eventEnabled: true);
            timer.LimitReached += OnLimitReached;
            DefineRegisters();
        }

        public GPIO IRQ { get; }
        public long Size => 0x400;

        public override void Reset()
        {
            base.Reset();
            timer.Reset();
            IRQ.Unset();
        }

        private void OnLimitReached()
        {
            // Set status flag and call IRQ.Set(flag && irqEnable)
        }

        private void DefineRegisters() { /* Registers.CR1.Define(this, ...); */ }

        // LimitTimer properties: timer.Divider (ulong, >=1), timer.Limit (ulong), timer.Value (ulong), timer.Enabled (bool)
        private readonly LimitTimer timer;

        private enum Registers : long
        {
            CR1 = 0x00,
        }
    }
}
```
