"""命令行入口。

单题：
    python -m agent.cli --problem Prob001_zero
    python -m agent.cli --problem Prob001_zero --baseline
批量：
    python -m agent.cli --all --limit 10
    python -m agent.cli --all --limit 10 --baseline
无 Key 试跑：
    DRY_RUN=1 python -m agent.cli --problem Prob001_zero

读题走 understand/ 读题流水线（规则优先 → 模型产契约 → 六层审计），没有开关：
    python -m agent.cli --problem Prob050_kmap1 --verify
    python -m agent.cli --all --limit 15 --verify --spec-lang en
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import PROJECT_ROOT, LLMConfig, RunConfig
from .llm import LLMClient
from .pipeline import Problem, single_baseline, single_solve
from .runner import list_problems, run_batch


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agent",
        description="最简 RTL 智能体：读题 → 写 Verilog",
    )
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--problem", help="单题名，如 Prob001_zero")
    target.add_argument("--problems", help="逗号分隔的题名列表，如 Prob082_lfsr32,Prob086_lfsr5")
    target.add_argument("--all", action="store_true", help="跑整个题集")
    target.add_argument("--input", type=Path, help="单题输入目录（含 prompt.txt，用于官方评测契约）")

    p.add_argument("--output", type=Path, default=None, help="单题输出目录（写出 solution.v 与 trace.jsonl）")
    p.add_argument("--baseline", action="store_true", help="走基线路径（绕过智能体与技能包）")
    p.add_argument("--limit", type=int, default=0, help="批量模式下只跑前 N 题，0 表示全部")
    p.add_argument("--dataset-dir", type=Path, default=None, help="题集目录")
    p.add_argument("--out-dir", type=Path, default=None, help="输出目录")
    p.add_argument("--concurrency", type=int, default=None, help="批量并发度")
    p.add_argument("--tag", default=None, help="结果标签，用于区分不同模型/配置的实验目录")
    p.add_argument("--dry-run", action="store_true", help="不发起真实请求，用桩输出验证链路")
    p.add_argument("--verify", action="store_true", help="本地校验：编译并跑官方测试台判定")
    p.add_argument("--verify-backend", choices=("iverilog", "vivado"), default=None,
                   help="校验后端：iverilog=开发期快速近似（默认）；vivado=赛题正式判定（需 VIVADO_BIN_DIR）")
    p.add_argument("--repair", type=int, default=0, help="校验失败后的最大修复轮次（仅 agent 模式）")
    p.add_argument("--spec-lang", default="zh", choices=["zh", "en"],
                   help="写码提示词语言：zh=中文，en=英文")
    p.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    run_cfg = RunConfig()
    llm_cfg = LLMConfig()
    if args.dataset_dir:
        run_cfg.dataset_dir = args.dataset_dir
    if args.out_dir:
        run_cfg.output_dir = args.out_dir
    if args.concurrency:
        run_cfg.concurrency = args.concurrency
    if args.dry_run:
        llm_cfg.dry_run = True
    if args.verify_backend:
        run_cfg.verify_backend = args.verify_backend
    run_cfg.spec_lang = args.spec_lang

    mode = "baseline" if args.baseline else "agent"
    if args.tag:
        run_cfg.tag = args.tag

    try:
        if args.problem:
            llm_cfg.validate()
            client = LLMClient(llm_cfg)
            problem = Problem.from_dataset(Path(run_cfg.dataset_dir), args.problem)
            out_dir = Path(run_cfg.output_dir) / (run_cfg.tag or mode) / problem.name
            if args.baseline:
                result = single_baseline(
                    problem,
                    client,
                    out_dir,
                    do_verify=args.verify,
                    verify_backend=run_cfg.verify_backend,
                    vivado_bin_dir=run_cfg.vivado_bin_dir,
                )
            else:
                result = single_solve(
                    problem,
                    client,
                    out_dir,
                    max_repair_rounds=args.repair,
                    do_verify=args.verify,
                    spec_lang=run_cfg.spec_lang,
                    verify_backend=run_cfg.verify_backend,
                    vivado_bin_dir=run_cfg.vivado_bin_dir,
                )
            stage = result.verify.get("stage", "-") if args.verify else "-"
            print(f"[{mode}] {problem.name} -> {result.code_path}  阶段={stage}")
            return 0 if not result.error else 1

        if args.input:
            llm_cfg.validate()
            client = LLMClient(llm_cfg)
            problem = Problem.from_task_dir(args.input)
            out_dir = args.output or (Path(run_cfg.output_dir) / (run_cfg.tag or mode) / problem.name)
            if args.baseline:
                result = single_baseline(
                    problem,
                    client,
                    out_dir,
                    do_verify=args.verify,
                    verify_backend=run_cfg.verify_backend,
                    vivado_bin_dir=run_cfg.vivado_bin_dir,
                )
            else:
                result = single_solve(
                    problem,
                    client,
                    out_dir,
                    max_repair_rounds=args.repair,
                    do_verify=args.verify,
                    spec_lang=run_cfg.spec_lang,
                    verify_backend=run_cfg.verify_backend,
                    vivado_bin_dir=run_cfg.vivado_bin_dir,
                )
            stage = result.verify.get("stage", "-") if args.verify else "-"
            print(f"[{mode}] {problem.name} -> {out_dir / 'solution.v'}  阶段={stage}")
            return 0 if not result.error else 1

        if args.problems:
            names = [s.strip() for s in args.problems.split(",") if s.strip()]
        else:
            names = list_problems(Path(run_cfg.dataset_dir))
            if args.limit:
                names = names[: args.limit]
        if not names:
            logging.error("题集为空：%s", run_cfg.dataset_dir)
            return 1
        logging.info("批量模式：%s，共 %d 题，校验=%s，修复轮次=%d，spec_lang=%s",
                     mode, len(names), args.verify, args.repair, run_cfg.spec_lang)
        if args.verify:
            run_cfg.max_repair_rounds = args.repair
        results = run_batch(
            names,
            run_cfg=run_cfg,
            llm_cfg=llm_cfg,
            mode=mode,
            do_verify=args.verify,
            spec_lang=run_cfg.spec_lang,
        )
        failed = [r for r in results if r.error]
        extra = ""
        if args.verify:
            passed = sum(1 for r in results if r.verify.get("stage") == "pass")
            compiled = sum(1 for r in results if r.verify.get("compiled"))
            extra = f"，可编译 {compiled}/{len(results)}，仿真通过 {passed}/{len(results)}"
        print(f"[{mode}] 完成 {len(results) - len(failed)}/{len(results)}{extra}，输出：{run_cfg.output_dir}")
        return 0 if not failed else 1

    except Exception as exc:  # noqa: BLE001
        logging.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
