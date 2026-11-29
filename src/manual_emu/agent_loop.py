"""NP synthesis & repair loop: RM0008 retrieval -> parallel Best-of-N -> Renode verification."""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from manual_emu.blindness import BlindnessViolation, check_text
from manual_emu.llm_client import LLMClient, parse_csharp_files
from manual_emu.manual_index import ManualIndex
from manual_emu.renode_runner import (
    BENCHMARKS,
    PERIPHERAL_MOUNT_SPEC,
    FirmwareSpec,
    RunResult,
    build_candidate_platform,
    run_renode,
)
from manual_emu.trace_eval import EvalReport, evaluate_run

CURRICULUM_ORDER: tuple[str, ...] = (
    "01_uart_hello",
    "02_gpio_blink_uart",
    "03_tim2_irq_uart",
    "04_uart_rx_echo",
)

RunnerFn = Callable[[FirmwareSpec, Path, Path], RunResult]

SYSTEM_PROMPT = """You are synthesizing bare-metal microcontroller peripheral emulators in C# for
Renode directly from the vendor reference manual.

Rules:
- Follow the Renode C# Peripheral Interface Contract strictly.
- Derive every register offset, reset value, bit position, and hardware behavior ONLY from the
  provided reference manual excerpts and runtime execution feedback.
- NEVER reference any vendor-specific built-in peripheral classes.
- Keep each C# file concise: group simple config/enable registers as single 32-bit fields
  (`.WithValueField(0, 32, ...)`) instead of 16 separate per-pin/per-bit fields unless bit-level
  callbacks are needed.
- You only need to output files you are creating or modifying; unchanged files shown under
  Current Best Peripherals are preserved automatically.
- Return complete, compilable C# files, each preceded by a `// FILE: <Name>.cs` marker inside a
  ```csharp code block. Output ONLY the code blocks, with concise code and no prose explanations.
"""


@dataclass
class CandidateAttempt:
    """Result of generating and evaluating one candidate peripheral set."""

    attempt_idx: int
    files_changed: dict[str, str]
    reports: list[EvalReport]
    total_score: float
    all_passed: bool
    regressed: bool
    prompt_tokens: int
    completion_tokens: int
    error: str | None = None


def load_oracle_results(oracle_dir: Path) -> dict[str, RunResult]:
    """Load saved Oracle RunResult JSON records from disk."""
    results: dict[str, RunResult] = {}
    for fw_name in CURRICULUM_ORDER:
        path = oracle_dir / f"{fw_name}.oracle.json"
        if path.exists():
            data = json.loads(path.read_text())
            results[fw_name] = RunResult(**data)
    return results


def save_oracle_result(oracle_dir: Path, result: RunResult) -> Path:
    """Persist an Oracle RunResult to JSON."""
    oracle_dir.mkdir(parents=True, exist_ok=True)
    out_path = oracle_dir / f"{result.firmware}.oracle.json"
    out_path.write_text(json.dumps(asdict(result), indent=2))
    return out_path


def _default_runner(
    repo_root: Path,
    renode_bin: str | None = None,
    timeout_s: int = 30,
) -> RunnerFn:
    stripped_repl = repo_root / "renode" / "stm32f103_stripped.repl"

    def _run(spec: FirmwareSpec, generated_dir: Path, work_dir: Path) -> RunResult:
        missing = [
            PERIPHERAL_MOUNT_SPEC[k][0]
            for k in spec.peripherals
            if not (generated_dir / PERIPHERAL_MOUNT_SPEC[k][0]).exists()
        ]
        if missing:
            return RunResult(
                firmware=spec.name,
                mode="candidate",
                compiled=False,
                timed_out=False,
                exit_code=1,
                uart_output="",
                log_text="",
                compile_errors=[f"Missing required peripheral file(s): {', '.join(missing)}"],
            )
        out_repl = work_dir / f"{spec.name}.candidate.repl"
        cs_files = build_candidate_platform(
            generated_dir=generated_dir,
            stripped_repl=stripped_repl,
            out_repl=out_repl,
            peripherals=spec.peripherals,
        )
        return run_renode(
            spec=spec,
            mode="candidate",
            platform_repl=out_repl,
            elf_path=repo_root / spec.elf_relpath,
            work_dir=work_dir,
            include_cs=cs_files,
            renode_bin=renode_bin,
            timeout_s=timeout_s,
        )

    return _run


def _allowed_files_for_spec(spec: FirmwareSpec) -> set[str]:
    return {PERIPHERAL_MOUNT_SPEC[k][0] for k in spec.peripherals}


def _build_queries(spec: FirmwareSpec, last_reports: list[EvalReport]) -> list[str]:
    queries = list(spec.manual_queries)
    for rep in last_reports:
        for loop in rep.polling_loops:
            queries.append(f"{loop.peripheral.upper()} 0x{loop.offset:02X}")
    return queries


def _build_user_prompt(
    spec: FirmwareSpec,
    contract_text: str,
    index: ManualIndex,
    best_files: dict[str, str],
    last_reports: list[EvalReport],
    last_regressed: bool = False,
) -> str:
    queries = _build_queries(spec, last_reports)
    seen_pages: dict[int, object] = {}
    for q in queries:
        hits = index.search(q, max_pages=2)
        for page in hits:
            seen_pages[page.page] = page
        if hits:
            for cont in index.get_pages(hits[0].page, hits[0].page + 1):
                seen_pages[cont.page] = cont
    pages = sorted(seen_pages.values(), key=lambda p: p.page)[:10]
    manual_excerpts = index.format_excerpts(pages, max_chars=18000)

    target_files = sorted(_allowed_files_for_spec(spec))
    current_code = []
    for fname in target_files:
        if fname in best_files:
            current_code.append(f"// FILE: {fname}\n```csharp\n{best_files[fname].strip()}\n```")
        else:
            current_code.append(f"// FILE: {fname} (NOT YET IMPLEMENTED)")

    new_files = [f for f in target_files if f not in best_files]
    stage_focus = (
        f"Primary new file(s) to implement now: {', '.join(new_files)}. "
        "Leave already-working peripherals unchanged unless diagnostics point to them.\n"
        if new_files and best_files
        else ""
    )

    diag_lines = [
        f"### {r.firmware} (score={r.score:.3f}, uart_match={r.uart_exact_match})\n{r.diagnosis}"
        for r in last_reports
    ]
    diagnostics = (
        "\n\n".join(diag_lines) if diag_lines else "Initial synthesis round — no prior runs yet."
    )
    if last_regressed:
        diagnostics = (
            "REGRESSION WARNING: Your previous edit broke an already-passing benchmark. "
            "Do NOT break already-passing peripherals "
            "(only edit files required for the active stage).\n\n" + diagnostics
        )

    return (
        f"## Active Benchmark Stage: {spec.name}\n"
        f"Target peripheral files: {', '.join(target_files)}\n"
        f"{stage_focus}\n"
        f"## Renode C# Contract\n{contract_text}\n\n"
        f"## Reference Manual Excerpts\n{manual_excerpts}\n\n"
        f"## Current Best Peripherals\n" + "\n\n".join(current_code) + "\n\n"
        f"## Latest Execution Feedback\n{diagnostics}\n\n"
        "Update or create the necessary C# peripheral files so all active stages compile "
        "cleanly and match Oracle UART & MMIO behavior."
    )


def _compile_error_count(attempt: CandidateAttempt) -> int:
    return sum(
        max(1, len(r.diagnosis.splitlines()) - 1) for r in attempt.reports if not r.compiled
    )


def evaluate_candidate_files(
    candidate_files: dict[str, str],
    active_specs: list[FirmwareSpec],
    oracles: dict[str, RunResult],
    runner: RunnerFn,
    work_dir: Path,
    prior_passed: set[str],
) -> tuple[list[EvalReport], float, bool, bool]:
    """Run all active benchmark stages for one candidate and check regressions."""
    gen_dir = work_dir / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    for fname, code in candidate_files.items():
        (gen_dir / fname).write_text(code)

    reports: list[EvalReport] = []
    for spec in active_specs:
        cand_run = runner(spec, gen_dir, work_dir / "runs")
        reports.append(evaluate_run(oracles[spec.name], cand_run))

    avg_score = round(sum(r.score for r in reports) / len(reports), 4) if reports else 0.0
    all_passed = all(r.uart_exact_match for r in reports)
    regressed = any(r.firmware in prior_passed and not r.uart_exact_match for r in reports)
    return reports, avg_score, all_passed, regressed


def _run_attempt(
    idx: int,
    round_num: int,
    user_prompt: str,
    allowed: set[str],
    best_files: dict[str, str],
    active_specs: list[FirmwareSpec],
    oracles: dict[str, RunResult],
    active_runner: RunnerFn,
    checkpoint_dir: Path,
    prior_passed: set[str],
    client: LLMClient,
) -> CandidateAttempt:
    temp = 0.2 if idx == 0 else min(0.7, 0.25 + 0.1 * idx)
    try:
        resp = client.complete(system=SYSTEM_PROMPT, user=user_prompt, temperature=temp)
    except Exception as exc:
        return CandidateAttempt(
            attempt_idx=idx,
            files_changed={},
            reports=[],
            total_score=-1.0,
            all_passed=False,
            regressed=False,
            prompt_tokens=0,
            completion_tokens=0,
            error=f"LLM completion error: {exc}",
        )
    parsed = parse_csharp_files(resp.content, allowed_files=allowed)
    if not parsed:
        return CandidateAttempt(
            attempt_idx=idx,
            files_changed={},
            reports=[],
            total_score=-1.0,
            all_passed=False,
            regressed=False,
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            error="No valid C# files parsed from model response.",
        )
    try:
        for fname, code in parsed.items():
            check_text(code, label=f"round_{round_num}_cand_{idx}_{fname}")
    except BlindnessViolation as exc:
        return CandidateAttempt(
            attempt_idx=idx,
            files_changed=parsed,
            reports=[],
            total_score=-1.0,
            all_passed=False,
            regressed=False,
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            error=str(exc),
        )

    merged = {**best_files, **parsed}
    cand_dir = checkpoint_dir / f"round_{round_num:03d}" / f"cand_{idx:02d}"
    reports, total_score, all_passed, regressed = evaluate_candidate_files(
        candidate_files=merged,
        active_specs=active_specs,
        oracles=oracles,
        runner=active_runner,
        work_dir=cand_dir,
        prior_passed=prior_passed,
    )
    return CandidateAttempt(
        attempt_idx=idx,
        files_changed=parsed,
        reports=reports,
        total_score=total_score,
        all_passed=all_passed,
        regressed=regressed,
        prompt_tokens=resp.prompt_tokens,
        completion_tokens=resp.completion_tokens,
    )


def synthesize_curriculum(
    repo_root: Path,
    index: ManualIndex,
    oracles: dict[str, RunResult],
    client: LLMClient,
    checkpoint_dir: Path,
    stages: tuple[str, ...] = CURRICULUM_ORDER,
    max_rounds: int = 20,
    parallel: int = 1,
    runner: RunnerFn | None = None,
) -> dict:
    """Run curriculum synthesis with Best-of-N parallel search and persistent checkpoints."""
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    best_dir = checkpoint_dir / "best"
    best_dir.mkdir(parents=True, exist_ok=True)
    state_path = checkpoint_dir / "state.json"
    history_path = checkpoint_dir / "history.jsonl"

    contract_text = (repo_root / "renode" / "templates" / "peripheral_contract.md").read_text()
    check_text(contract_text, label="peripheral_contract.md")

    active_runner = runner or _default_runner(repo_root)

    # Resume state if present
    best_files: dict[str, str] = {p.name: p.read_text() for p in sorted(best_dir.glob("*.cs"))}
    working_files: dict[str, str] = dict(best_files)
    state = (
        json.loads(state_path.read_text())
        if state_path.exists()
        else {
            "round": 0,
            "stage_idx": 0,
            "best_score": 0.0,
            "passed_stages": [],
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
    )
    last_reports: list[EvalReport] = []
    last_regressed = False

    while state["round"] < max_rounds and state["stage_idx"] < len(stages):
        state["round"] += 1
        round_num = state["round"]
        stage_idx = state["stage_idx"]
        active_specs = [BENCHMARKS[name] for name in stages[: stage_idx + 1]]
        target_spec = active_specs[-1]
        allowed = _allowed_files_for_spec(target_spec)
        prior_passed = set(state["passed_stages"])

        user_prompt = _build_user_prompt(
            spec=target_spec,
            contract_text=contract_text,
            index=index,
            best_files=working_files,
            last_reports=last_reports,
            last_regressed=last_regressed,
        )
        check_text(SYSTEM_PROMPT + "\n" + user_prompt, label=f"round_{round_num}_prompt")

        if parallel > 1:
            with ThreadPoolExecutor(max_workers=parallel) as pool:
                futures = [
                    pool.submit(
                        _run_attempt,
                        idx,
                        round_num,
                        user_prompt,
                        allowed,
                        working_files,
                        active_specs,
                        oracles,
                        active_runner,
                        checkpoint_dir,
                        prior_passed,
                        client,
                    )
                    for idx in range(parallel)
                ]
                attempts = [f.result() for f in futures]
        else:
            attempts = [
                _run_attempt(
                    0,
                    round_num,
                    user_prompt,
                    allowed,
                    working_files,
                    active_specs,
                    oracles,
                    active_runner,
                    checkpoint_dir,
                    prior_passed,
                    client,
                )
            ]

        state["prompt_tokens"] += sum(a.prompt_tokens for a in attempts)
        state["completion_tokens"] += sum(a.completion_tokens for a in attempts)

        valid = [a for a in attempts if a.error is None]
        valid.sort(
            key=lambda a: (
                not a.regressed,
                a.all_passed,
                a.total_score,
                -_compile_error_count(a),
            ),
            reverse=True,
        )

        accepted = False
        winner = valid[0] if valid else attempts[0]
        if (
            valid
            and not winner.regressed
            and (winner.all_passed or winner.total_score > state["best_score"])
        ):
            accepted = True
            best_files = {**working_files, **winner.files_changed}
            working_files = dict(best_files)
            for fname, code in best_files.items():
                (best_dir / fname).write_text(code)
            state["best_score"] = winner.total_score
        elif (
            valid
            and not winner.regressed
            and winner.files_changed
            and state["best_score"] == 0.0
            and not all(r.compiled for r in winner.reports)
        ):
            # Keep closest-to-compiling candidate visible so next round fixes errors iteratively.
            working_files = {**working_files, **winner.files_changed}

        if winner.reports:
            last_reports = winner.reports
        last_regressed = bool(winner.regressed)

        if winner.all_passed:
            for spec in active_specs:
                if spec.name not in state["passed_stages"]:
                    state["passed_stages"].append(spec.name)
            state["stage_idx"] += 1
            state["best_score"] = 0.0  # reset score baseline for next curriculum stage
            working_files = dict(best_files)
            last_reports = []
            last_regressed = False

        record = {
            "round": round_num,
            "stage": target_spec.name,
            "parallel": parallel,
            "accepted": accepted,
            "winner_idx": winner.attempt_idx,
            "winner_score": winner.total_score,
            "all_passed": winner.all_passed,
            "regressed": winner.regressed,
            "error": winner.error,
            "stage_idx_after": state["stage_idx"],
            "passed_stages": list(state["passed_stages"]),
            "prompt_tokens": state["prompt_tokens"],
            "completion_tokens": state["completion_tokens"],
        }
        with history_path.open("a") as f:
            f.write(json.dumps(record) + "\n")
        state_path.write_text(json.dumps(state, indent=2))
        print(
            f"[round {round_num:02d}/{max_rounds}] stage={target_spec.name} "
            f"score={winner.total_score:.3f} accepted={accepted} "
            f"passed={state['passed_stages']} err={winner.error}",
            flush=True,
        )

    return state
