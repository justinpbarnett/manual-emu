"""Command-line interface for manual-emu."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from manual_emu.agent_loop import (
    CURRICULUM_ORDER,
    load_oracle_results,
    save_oracle_result,
    synthesize_curriculum,
)
from manual_emu.blindness import BlindnessViolation, check_files
from manual_emu.llm_client import OpenAICompatClient
from manual_emu.manual_index import ManualIndex, build_index
from manual_emu.renode_runner import (
    BENCHMARKS,
    build_candidate_platform,
    run_renode,
)
from manual_emu.trace_eval import evaluate_run


def _cmd_index_manual(args: argparse.Namespace) -> int:
    index = build_index(Path(args.manual), out_path=Path(args.out))
    print(f"Indexed {len(index.pages)} pages ({len(index.toc)} TOC entries) -> {args.out}")
    return 0


def _cmd_run_oracle(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    oracle_repl = repo_root / "renode" / "stm32f103_oracle.repl"
    oracle_dir = Path(args.out_dir).resolve()
    names = args.firmware or list(CURRICULUM_ORDER)

    for name in names:
        spec = BENCHMARKS[name]
        elf_path = repo_root / spec.elf_relpath
        if not elf_path.exists():
            print(f"Missing ELF: {elf_path} (run `make -C firmware` first)", file=sys.stderr)
            return 1
        result = run_renode(
            spec=spec,
            mode="oracle",
            platform_repl=oracle_repl,
            elf_path=elf_path,
            work_dir=oracle_dir / "work",
            renode_bin=args.renode_bin,
            timeout_s=args.timeout,
        )
        save_oracle_result(oracle_dir, result)
        print(
            f"[oracle] {name}: exit={result.exit_code} timed_out={result.timed_out} "
            f"uart_bytes={len(result.uart_output)} uart={result.uart_output!r}"
        )
    return 0


def _cmd_eval_candidate(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    spec = BENCHMARKS[args.firmware]
    oracles = load_oracle_results(Path(args.oracle_dir).resolve())
    if spec.name not in oracles:
        print(f"Missing oracle run for {spec.name} in {args.oracle_dir}", file=sys.stderr)
        return 1

    work_dir = Path(args.work_dir).resolve()
    out_repl = work_dir / f"{spec.name}.candidate.repl"
    cs_files = build_candidate_platform(
        generated_dir=Path(args.generated_dir).resolve(),
        stripped_repl=repo_root / "renode" / "stm32f103_stripped.repl",
        out_repl=out_repl,
        peripherals=spec.peripherals,
    )
    cand = run_renode(
        spec=spec,
        mode="candidate",
        platform_repl=out_repl,
        elf_path=repo_root / spec.elf_relpath,
        work_dir=work_dir,
        include_cs=cs_files,
        renode_bin=args.renode_bin,
        timeout_s=args.timeout,
    )
    report = evaluate_run(oracles[spec.name], cand)
    print(
        f"Firmware: {report.firmware} | Score: {report.score:.4f} "
        f"| UART match: {report.uart_exact_match}"
    )
    print(report.diagnosis)
    return 0 if report.uart_exact_match else 1


def _cmd_check_blindness(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.paths]
    try:
        check_files(paths)
    except BlindnessViolation as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {len(paths)} file(s) passed blindness check.")
    return 0


def _cmd_synthesize(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    index = ManualIndex.load(Path(args.index).resolve())
    oracles = load_oracle_results(Path(args.oracle_dir).resolve())
    missing = [name for name in CURRICULUM_ORDER if name not in oracles]
    if missing:
        print(f"Missing oracle results for: {', '.join(missing)}", file=sys.stderr)
        return 1

    client = OpenAICompatClient(
        base_url=args.base_url,
        api_key=args.api_key or os.environ.get("OPENAI_API_KEY", "EMPTY"),
        model=args.model,
    )
    state = synthesize_curriculum(
        repo_root=repo_root,
        index=index,
        oracles=oracles,
        client=client,
        checkpoint_dir=Path(args.checkpoint_dir).resolve(),
        max_rounds=args.max_rounds,
        parallel=args.parallel,
    )
    print(json.dumps(state, indent=2))
    return 0 if len(state["passed_stages"]) == len(CURRICULUM_ORDER) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="manual-emu", description="SEmu-style MCU synthesis harness"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index-manual", help="Extract searchable pages from RM0008 PDF/text")
    p_idx.add_argument("--manual", required=True)
    p_idx.add_argument("--out", default="data/rm0008_index.json")
    p_idx.set_defaults(func=_cmd_index_manual)

    p_ora = sub.add_parser("run-oracle", help="Run STM32F103 ELF benchmarks on Renode oracle")
    p_ora.add_argument("--repo-root", default=".")
    p_ora.add_argument("--out-dir", default="runs/oracle")
    p_ora.add_argument("--renode-bin", default=None)
    p_ora.add_argument("--timeout", type=int, default=30)
    p_ora.add_argument("--firmware", nargs="*", choices=list(BENCHMARKS.keys()))
    p_ora.set_defaults(func=_cmd_run_oracle)

    p_ev = sub.add_parser(
        "eval-candidate", help="Evaluate synthesized C# peripherals against oracle"
    )
    p_ev.add_argument("--repo-root", default=".")
    p_ev.add_argument("--generated-dir", required=True)
    p_ev.add_argument("--oracle-dir", default="runs/oracle")
    p_ev.add_argument("--work-dir", default="runs/eval")
    p_ev.add_argument("--firmware", required=True, choices=list(BENCHMARKS.keys()))
    p_ev.add_argument("--renode-bin", default=None)
    p_ev.add_argument("--timeout", type=int, default=30)
    p_ev.set_defaults(func=_cmd_eval_candidate)

    p_bl = sub.add_parser(
        "check-blindness", help="Verify files contain no Renode STM32 oracle leaks"
    )
    p_bl.add_argument("paths", nargs="+")
    p_bl.set_defaults(func=_cmd_check_blindness)

    p_syn = sub.add_parser("synthesize", help="Run NP synthesis & repair loop")
    p_syn.add_argument("--repo-root", default=".")
    p_syn.add_argument("--index", default="data/rm0008_index.json")
    p_syn.add_argument("--oracle-dir", default="runs/oracle")
    p_syn.add_argument("--checkpoint-dir", default="runs/latest")
    p_syn.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    p_syn.add_argument("--api-key", default=None)
    p_syn.add_argument("--model", default="Qwen/Qwen2.5-Coder-32B-Instruct")
    p_syn.add_argument("--max-rounds", type=int, default=20)
    p_syn.add_argument("--parallel", type=int, default=4)
    p_syn.set_defaults(func=_cmd_synthesize)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
