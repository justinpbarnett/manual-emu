"""End-to-end tests for curriculum NP synthesis loop, Best-of-N selection, and checkpoints."""

import json
from pathlib import Path

from manual_emu.agent_loop import synthesize_curriculum
from manual_emu.llm_client import LLMResponse, parse_csharp_files
from manual_emu.manual_index import build_index
from manual_emu.renode_runner import FirmwareSpec, RunResult


class FakeLLMClient:
    """Deterministic fake LLM returning broken -> leaky/compile-err -> working candidates."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, str]] = []

    def complete(
        self,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        self.calls.append((temperature, user))
        if "01_uart_hello" in user and "Active Benchmark Stage: 01_uart_hello" in user:
            if "Polling hang detected" not in user:
                # Round 1: parallel candidate 0 hangs on SR, candidate 1 has a compile error
                if temperature <= 0.21:
                    content = (
                        "```csharp\n"
                        "// FILE: SynRcc.cs\n"
                        "public class SynRcc { /* v1 */ }\n"
                        "// FILE: SynGpioA.cs\n"
                        "public class SynGpioA { /* v1 */ }\n"
                        "// FILE: SynUsart1.cs\n"
                        "public class SynUsart1 { /* missing TXE */ }\n"
                        "```"
                    )
                else:
                    content = (
                        "```csharp\n"
                        "// FILE: SynUsart1.cs\n"
                        "public class SynUsart1 { /* COMPILE_ERR */ }\n"
                        "```"
                    )
            else:
                # Round 2: fixes TXE after polling-loop diagnosis
                content = (
                    "```csharp\n"
                    "// FILE: SynUsart1.cs\n"
                    "public class SynUsart1 { /* TXE_OK */ }\n"
                    "```"
                )
        else:
            # Stage 2 (02_gpio_blink_uart)
            content = (
                "```csharp\n"
                "// FILE: SynGpioC.cs\n"
                "public class SynGpioC { /* GPIO_OK */ }\n"
                "```"
            )
        return LLMResponse(content=content, prompt_tokens=100, completion_tokens=50)


def test_parse_csharp_files_multi_file() -> None:
    text = (
        "Here are the files:\n"
        "```csharp\n"
        "// FILE: SynRcc.cs\nclass SynRcc {}\n"
        "// FILE: SynUsart1.cs\nclass SynUsart1 {}\n"
        "```"
    )
    parsed = parse_csharp_files(text, allowed_files={"SynRcc.cs", "SynUsart1.cs", "SynGpioA.cs"})
    assert set(parsed.keys()) == {"SynRcc.cs", "SynUsart1.cs"}
    assert "class SynRcc" in parsed["SynRcc.cs"]


def test_parse_csharp_files_strips_separate_fences_and_unclosed_fallback() -> None:
    text = (
        "// FILE: SynRcc.cs\n"
        "```csharp\n"
        "public class SynRcc {}\n"
        "```\n\n"
        "// FILE: SynUsart1.cs\n"
        "```csharp\n"
        "public class SynUsart1 {}\n"
        "```\n"
    )
    parsed = parse_csharp_files(text, allowed_files={"SynRcc.cs", "SynUsart1.cs"})
    assert set(parsed.keys()) == {"SynRcc.cs", "SynUsart1.cs"}
    for code in parsed.values():
        assert "```" not in code
        assert code.startswith("public class ")

    pure_unclosed = "// FILE: SynUsart1.cs\n```csharp\npublic class SynUsart1 {}\n"
    parsed_fallback = parse_csharp_files(pure_unclosed, allowed_files={"SynUsart1.cs"})
    assert parsed_fallback == {"SynUsart1.cs": "public class SynUsart1 {}\n"}


def test_synthesize_curriculum_repairs_and_advances(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    manual = tmp_path / "manual.md"
    manual.write_text(
        "# RCC\nRCC_APB2ENR 0x18\n# USART1\nUSART_SR 0x00 TXE bit 7\n# GPIOC\nGPIOx_BSRR 0x10\n"
    )
    index = build_index(manual)

    oracles = {
        "01_uart_hello": RunResult(
            firmware="01_uart_hello",
            mode="oracle",
            compiled=True,
            timed_out=False,
            exit_code=0,
            uart_output="HELLO STM32\n",
            log_text="12:00:00.01 [INFO] usart1: WriteDoubleWord to 0x04, value 0x48\n",
        ),
        "02_gpio_blink_uart": RunResult(
            firmware="02_gpio_blink_uart",
            mode="oracle",
            compiled=True,
            timed_out=False,
            exit_code=0,
            uart_output="ODR=1 IDR=1\nGPIO_DONE\n",
            log_text="12:00:00.01 [INFO] gpioc: WriteDoubleWord to 0x10, value 0x2000\n",
        ),
    }

    def fake_runner(spec: FirmwareSpec, generated_dir: Path, work_dir: Path) -> RunResult:
        usart_p = generated_dir / "SynUsart1.cs"
        gpioc_p = generated_dir / "SynGpioC.cs"
        usart_code = usart_p.read_text() if usart_p.exists() else ""
        gpioc_code = gpioc_p.read_text() if gpioc_p.exists() else ""

        if "COMPILE_ERR" in usart_code:
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=False,
                timed_out=False,
                exit_code=1,
                uart_output="",
                log_text="",
                compile_errors=["SynUsart1.cs(1,1): error CS1002: ; expected"],
            )

        if spec.name == "01_uart_hello":
            if "TXE_OK" in usart_code:
                return RunResult(
                    firmware=spec.name,
                    mode="candidate",
                    compiled=True,
                    timed_out=False,
                    exit_code=0,
                    uart_output="HELLO STM32\n",
                    log_text=oracles["01_uart_hello"].log_text,
                )
            spin = "12:00:00.01 [INFO] usart1: ReadDoubleWord from 0x00, returned 0x00"
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=True,
                timed_out=True,
                exit_code=-1,
                uart_output="",
                log_text="\n".join([spin for _ in range(25)]),
            )

        if "GPIO_OK" in gpioc_code and "TXE_OK" in usart_code:
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=True,
                timed_out=False,
                exit_code=0,
                uart_output="ODR=1 IDR=1\nGPIO_DONE\n",
                log_text=oracles["02_gpio_blink_uart"].log_text,
            )
        return RunResult(
            firmware=spec.name,
            mode="candidate",
            compiled=True,
            timed_out=False,
            exit_code=0,
            uart_output="ODR=0\n",
            log_text="",
        )

    ckpt = tmp_path / "ckpt"
    client = FakeLLMClient()
    state = synthesize_curriculum(
        repo_root=repo_root,
        index=index,
        oracles=oracles,
        client=client,
        checkpoint_dir=ckpt,
        stages=("01_uart_hello", "02_gpio_blink_uart"),
        max_rounds=5,
        parallel=2,
        runner=fake_runner,
    )

    assert state["passed_stages"] == ["01_uart_hello", "02_gpio_blink_uart"]
    assert state["stage_idx"] == 2
    assert (ckpt / "best" / "SynUsart1.cs").exists()
    assert (ckpt / "best" / "SynGpioC.cs").exists()
    history = [json.loads(line) for line in (ckpt / "history.jsonl").read_text().splitlines()]
    assert len(history) == 3
    assert history[0]["accepted"] is True
    assert history[1]["passed_stages"] == ["01_uart_hello"]
    assert history[2]["passed_stages"] == ["01_uart_hello", "02_gpio_blink_uart"]


def test_compile_failure_keeps_working_code_and_prefers_fewer_errors(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    manual = tmp_path / "manual.md"
    manual.write_text("# USART1\nUSART_SR 0x00\n")
    index = build_index(manual)

    oracles = {
        "01_uart_hello": RunResult(
            firmware="01_uart_hello",
            mode="oracle",
            compiled=True,
            timed_out=False,
            exit_code=0,
            uart_output="HELLO STM32\n",
            log_text="12:00:00.01 [INFO] usart1: WriteDoubleWord to 0x04, value 0x48\n",
        ),
    }

    class RepairLLM:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def complete(
            self,
            system: str,
            user: str,
            temperature: float = 0.2,
            max_tokens: int = 4096,
        ) -> LLMResponse:
            self.prompts.append(user)
            if "THREE_ERRS" not in user and "ONE_ERR" not in user:
                code = "THREE_ERRS" if temperature <= 0.21 else "ONE_ERR"
            else:
                code = "ALL_OK"
            return LLMResponse(
                content=f"```csharp\n// FILE: SynUsart1.cs\n// {code}\n```",
                prompt_tokens=10,
                completion_tokens=10,
            )

    def runner(spec: FirmwareSpec, generated_dir: Path, work_dir: Path) -> RunResult:
        text = (generated_dir / "SynUsart1.cs").read_text()
        if "THREE_ERRS" in text:
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=False,
                timed_out=False,
                exit_code=0,
                uart_output="",
                log_text="",
                compile_errors=["e1", "e2", "e3"],
            )
        if "ONE_ERR" in text:
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=False,
                timed_out=False,
                exit_code=0,
                uart_output="",
                log_text="",
                compile_errors=["e1"],
            )
        return RunResult(
            firmware=spec.name,
            mode="candidate",
            compiled=True,
            timed_out=False,
            exit_code=0,
            uart_output="HELLO STM32\n",
            log_text=oracles["01_uart_hello"].log_text,
        )

    client = RepairLLM()
    ckpt = tmp_path / "ckpt_err"
    state = synthesize_curriculum(
        repo_root=repo_root,
        index=index,
        oracles=oracles,
        client=client,
        checkpoint_dir=ckpt,
        stages=("01_uart_hello",),
        max_rounds=2,
        parallel=2,
        runner=runner,
    )
    assert state["passed_stages"] == ["01_uart_hello"]
    assert "ONE_ERR" in client.prompts[2]
    assert "NOT YET IMPLEMENTED" not in client.prompts[2].split("SynUsart1.cs")[1]
    history = [json.loads(line) for line in (ckpt / "history.jsonl").read_text().splitlines()]
    assert history[0]["accepted"] is False
    assert history[0]["winner_idx"] == 1
    assert history[1]["accepted"] is True
