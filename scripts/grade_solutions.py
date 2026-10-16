#!/usr/bin/env python3
"""Batch grader: Evaluates correctness levels (L0-L3) for all generated solutions in parallel.

Usage:
    python3 scripts/grade_solutions.py --tasks-dir tasks_veval --solutions-dir runs/baseline_all --workers 8
    python3 scripts/grade_solutions.py --tasks-dir tasks --solutions-dir runs/batch_test/baseline --workers 16
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import sys
import time
from collections import Counter

# Add official selftest directory to sys.path to reuse official judge logic
REPO_ROOT = Path(__file__).resolve().parents[1]
JUDGE_DIR = REPO_ROOT / "docs" / "rtlagent2026_official" / "selftest"
sys.path.insert(0, str(JUDGE_DIR))

try:
    from judge import judge
except ImportError:
    raise ImportError(f"Cannot import judge from {JUDGE_DIR}")

# Auto-detect and export XILINXD_LICENSE_FILE if not present in environment
if "XILINXD_LICENSE_FILE" not in os.environ:
    for lic_candidate in [
        Path("/workspace/Xilinx.lic"),
        Path("/workspace/licenses/Xilinx.lic"),
        Path.home() / ".Xilinx" / "Xilinx.lic",
    ]:
        if lic_candidate.is_file():
            os.environ["XILINXD_LICENSE_FILE"] = str(lic_candidate)
            break

COEFF = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}

# 11 flawed/inconsistent tasks documented in official selftest/README.md
EXCLUDED_TASKS = {
    "Prob099_m2014_q6c", "Prob082_lfsr32", "Prob141_count_clock", "Prob156_review2015_fancytimer",
    "Prob093_ece241_2014_q3", "Prob149_ece241_2013_q4", "Prob062_bugs_mux2",
    "Prob034_dff8", "Prob053_m2014_q4d", "Prob104_mt2015_muxdff", "Prob078_dualedge",
}


def _judge_worker(item: tuple[str, str, str, float]) -> dict:
    task_dir_str, sol_file_str, logs_dir_str, timeout_s = item
    try:
        return judge(
            task_dir=task_dir_str,
            solution_path=sol_file_str,
            outdir=logs_dir_str,
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return {
            "task_id": Path(task_dir_str).name,
            "level": 0,
            "coefficient": 0.0,
            "stages": {"compile": False, "simulate": False, "synth": False},
            "tool_error": f"评测器异常: {exc}",
            "elapsed_s": 0.0,
        }


def grade_all(
    tasks_dir: Path,
    solutions_dir: Path,
    out_dir: Path | None = None,
    mode_name: str = "eval",
    workers: int = 8,
    timeout_s: float = 180.0,
) -> dict:
    if not tasks_dir.is_dir():
        raise FileNotFoundError(f"题集目录不存在: {tasks_dir}")
    if not solutions_dir.is_dir():
        raise FileNotFoundError(f"解产物目录不存在: {solutions_dir}")

    out_dir = out_dir or (solutions_dir / "grading")
    logs_dir = out_dir / "logs"
    results_dir = out_dir / "results"
    logs_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    # Collect valid tasks excluding the 11 known defective tasks
    tasks = sorted([
        d for d in tasks_dir.iterdir()
        if d.is_dir() and ((d / "task.json").is_file() or (d / "prompt.txt").is_file())
        and d.name not in EXCLUDED_TASKS
    ])

    work_items = []
    missing_tasks = []
    for task_dir in tasks:
        task_id = task_dir.name
        sol_file = solutions_dir / task_id / "solution.v"
        if not sol_file.is_file():
            sol_file = solutions_dir / f"{task_id}.v"
        if sol_file.is_file() and sol_file.stat().st_size > 0:
            work_items.append((str(task_dir), str(sol_file), str(logs_dir), timeout_s))
        else:
            missing_tasks.append(task_id)

    total_tasks = len(work_items)
    print(f"\n{'='*75}")
    print(f" 🚀 批量多进程评测判级 (L0~L3)")
    print(f" 题集来源:   {tasks_dir.resolve()} (有效排除后: {len(tasks)} 题)")
    print(f" 待评测解:   {total_tasks} 题 (未生成/空解: {len(missing_tasks)} 题)")
    print(f" 并行进程:   {workers} Workers")
    print(f" 结果落盘:   {out_dir.resolve()}")
    print(f"{'='*75}\n")

    print(f"{'序号':<10} {'题目 ID':<30} {'等级':<4} {'阶段(CMS)':<9} {'得分':<6} {'耗时':<6} {'详情'}")
    print("-" * 75)

    level_counts = Counter()
    total_coeff = 0.0
    valid_count = 0
    excluded_count = 0
    evaluated = []

    completed = 0
    t_start = time.time()

    if workers <= 1:
        # Sequential execution
        for item in work_items:
            res = _judge_worker(item)
            completed += 1
            _process_result(res, completed, total_tasks, mode_name, results_dir,
                            level_counts, evaluated)
            if not res.get("tool_error") and res.get("level") is not None:
                total_coeff += res.get("coefficient", 0.0)
                valid_count += 1
            elif res.get("tool_error"):
                excluded_count += 1
    else:
        # Parallel execution with ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_judge_worker, item) for item in work_items]
            for future in as_completed(futures):
                res = future.result()
                completed += 1
                _process_result(res, completed, total_tasks, mode_name, results_dir,
                                level_counts, evaluated)
                if not res.get("tool_error") and res.get("level") is not None:
                    total_coeff += res.get("coefficient", 0.0)
                    valid_count += 1
                elif res.get("tool_error"):
                    excluded_count += 1

    total_elapsed = round(time.time() - t_start, 1)
    print("-" * 75)
    mean_score = (total_coeff / valid_count) if valid_count > 0 else 0.0

    print(f"\n{'='*75}")
    print(f" 评测成绩汇总 (Pass@1) - 总耗时: {total_elapsed}s (并发数: {workers})")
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
        "total_elapsed_s": total_elapsed,
        "workers": workers,
        "evaluated_records": evaluated,
    }
    report_file = out_dir / "grade_report.json"
    report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[*] 完整判级报告已保存至: {report_file}")
    return report


def _process_result(res: dict, completed: int, total_tasks: int, mode_name: str,
                    results_dir: Path, level_counts: Counter, evaluated: list):
    task_id = res.get("task_id", "unknown")
    level = res.get("level")
    coeff = res.get("coefficient", 0.0)
    tool_error = res.get("tool_error")

    # Save single json record
    json_file = results_dir / f"{mode_name}.{task_id}.s0.json"
    json_file.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

    stages_str = "".join(
        c if res.get("stages", {}).get(k) else "-"
        for c, k in (("C", "compile"), ("M", "simulate"), ("S", "synth"))
    )

    detail = ""
    if tool_error:
        detail = f"\033[33m[{tool_error}]\033[0m"
    elif res.get("mismatches") is not None:
        m = res["mismatches"]
        s = res.get("samples", 0)
        detail = f"\033[32m0/{s} 匹配(通过)\033[0m" if m == 0 else f"\033[31m失配={m}/{s}\033[0m"

    lvl_color = "\033[32m" if level == 3 else ("\033[36m" if level == 2 else "\033[33m")
    lvl_str = f"{lvl_color}L{level}\033[0m" if level is not None else "\033[31mERR\033[0m"

    print(f"[{completed:3d}/{total_tasks}] {task_id:<30} {lvl_str:<13} {stages_str:<9} {coeff:4.1f}   {res['elapsed_s']:4.1f}s  {detail}")

    if not tool_error and level is not None:
        level_counts[level] += 1
    evaluated.append(res)


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch grade RTL solutions against official judge in parallel")
    parser.add_argument("--tasks-dir", type=Path, default=REPO_ROOT / "tasks_veval", help="Path to task set")
    parser.add_argument("--solutions-dir", type=Path, required=True, help="Path to solutions directory")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for grade report")
    parser.add_argument("--mode", type=str, default="baseline", help="Mode name (baseline or agent)")
    parser.add_argument("--workers", type=int, default=8, help="Number of parallel judge workers (default: 8)")
    parser.add_argument("--timeout", type=float, default=180.0, help="Per-task judge timeout in seconds")
    args = parser.parse_args()

    grade_all(
        tasks_dir=args.tasks_dir,
        solutions_dir=args.solutions_dir,
        out_dir=args.out_dir,
        mode_name=args.mode,
        workers=args.workers,
        timeout_s=args.timeout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
