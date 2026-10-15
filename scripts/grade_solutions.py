#!/usr/bin/env python3
"""Batch grader: Evaluates correctness levels (L0-L3) for all generated solutions.

Usage:
    python3 scripts/grade_solutions.py --tasks-dir tasks_veval --solutions-dir runs/baseline_all
    python3 scripts/grade_solutions.py --tasks-dir tasks --solutions-dir runs/batch_test/baseline
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

# Add official selftest directory to sys.path to reuse official judge logic
REPO_ROOT = Path(__file__).resolve().parents[1]
JUDGE_DIR = REPO_ROOT / "docs" / "rtlagent2026_official" / "selftest"
sys.path.insert(0, str(JUDGE_DIR))

try:
    from judge import judge
except ImportError:
    raise ImportError(f"Cannot import judge from {JUDGE_DIR}")


COEFF = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}


def grade_all(tasks_dir: Path, solutions_dir: Path, out_dir: Path | None = None, mode_name: str = "eval") -> dict:
    if not tasks_dir.is_dir():
        raise FileNotFoundError(f"题集目录不存在: {tasks_dir}")
    if not solutions_dir.is_dir():
        raise FileNotFoundError(f"解产物目录不存在: {solutions_dir}")

    out_dir = out_dir or (solutions_dir / "grading")
    logs_dir = out_dir / "logs"
    results_dir = out_dir / "results"
    logs_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    # Collect tasks with available solution.v
    tasks = sorted([d for d in tasks_dir.iterdir() if d.is_dir() and (d / "task.json").is_file()])
    evaluated = []

    print(f"\n{'='*75}")
    print(f" 开始批量评测判级 (L0~L3)")
    print(f" 题集来源:   {tasks_dir.resolve()}")
    print(f" 解决方案:   {solutions_dir.resolve()}")
    print(f" 结果落盘:   {out_dir.resolve()}")
    print(f"{'='*75}\n")

    print(f"{'序号':<4} {'题目 ID':<30} {'等级':<4} {'阶段(CMS)':<9} {'得分':<6} {'耗时':<6} {'详情'}")
    print("-" * 75)

    level_counts = Counter()
    total_coeff = 0.0
    valid_count = 0
    excluded_count = 0

    for idx, task_dir in enumerate(tasks, start=1):
        task_id = task_dir.name
        sol_file = solutions_dir / task_id / "solution.v"
        if not sol_file.is_file():
            # Try alternate flat layout
            sol_file = solutions_dir / f"{task_id}.v"
        if not sol_file.is_file() or sol_file.stat().st_size == 0:
            continue

        res = judge(
            task_dir=str(task_dir),
            solution_path=str(sol_file),
            outdir=str(logs_dir),
            timeout_s=180.0,
        )

        level = res.get("level")
        coeff = res.get("coefficient", 0.0)
        tool_error = res.get("tool_error")

        # Save single json record
        json_file = results_dir / f"{mode_name}.{task_id}.s0.json"
        json_file.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

        stages_str = "".join(
            c if res["stages"].get(k) else "-"
            for c, k in (("C", "compile"), ("M", "simulate"), ("S", "synth"))
        )

        detail = ""
        if tool_error:
            detail = f"[{tool_error}]"
            excluded_count += 1
        elif res.get("mismatches") is not None:
            detail = f"mismatches={res['mismatches']}/{res.get('samples', 0)}"

        lvl_str = f"L{level}" if level is not None else "ERR"
        print(f"[{idx:3d}] {task_id:<30} {lvl_str:<4} {stages_str:<9} {coeff:4.1f}   {res['elapsed_s']:4.1f}s  {detail}")

        if not tool_error and level is not None:
            level_counts[level] += 1
            total_coeff += coeff
            valid_count += 1

        evaluated.append(res)

    print("-" * 75)
    mean_score = (total_coeff / valid_count) if valid_count > 0 else 0.0

    print(f"\n{'='*75}")
    print(f" 评测成绩汇总 (Pass@1)")
    print(f"{'='*75}")
    print(f" 评测总题数:      {len(evaluated)} 道")
    print(f" 有效计分题数:    {valid_count} 道  (环境/授权异常排除: {excluded_count} 道)")
    print(f" -------------------------------------------------------------------------")
    print(f" L0 (未通过/语法错/接口错):  {level_counts[0]:3d} 题  ({level_counts[0]/max(1,valid_count)*100:5.1f}%)")
    print(f" L1 (可编译/通过语法与端口): {level_counts[1]:3d} 题  ({level_counts[1]/max(1,valid_count)*100:5.1f}%)")
    print(f" L2 (仿真通过/逻辑功能正确): {level_counts[2]:3d} 题  ({level_counts[2]/max(1,valid_count)*100:5.1f}%)")
    print(f" L3 (可综合/综合网表无误):   {level_counts[3]:3d} 题  ({level_counts[3]/max(1,valid_count)*100:5.1f}%)")
    print(f" -------------------------------------------------------------------------")
    print(f" 题集得分 (Pass@1, 满分 1.0): \033[1;32m{mean_score:.4f}\033[0m")
    print(f" 能力项得分 (折算满分 30分):  \033[1;32m{mean_score * 30.0:.2f} / 30.0\033[0m")
    print(f"{'='*75}\n")

    report = {
        "tasks_total": len(evaluated),
        "valid_count": valid_count,
        "excluded_count": excluded_count,
        "level_counts": dict(level_counts),
        "pass_at_1_mean": round(mean_score, 4),
        "capability_score_30": round(mean_score * 30.0, 2),
        "evaluated_records": evaluated,
    }
    report_file = out_dir / "grade_report.json"
    report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[*] 完整判级报告已保存至: {report_file}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch grade RTL solutions against official judge")
    parser.add_argument("--tasks-dir", type=Path, default=REPO_ROOT / "tasks_veval", help="Path to task set")
    parser.add_argument("--solutions-dir", type=Path, required=True, help="Path to solutions directory")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for grade report")
    parser.add_argument("--mode", type=str, default="baseline", help="Mode name (baseline or agent)")
    args = parser.parse_args()

    grade_all(args.tasks_dir, args.solutions_dir, args.out_dir, mode_name=args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
