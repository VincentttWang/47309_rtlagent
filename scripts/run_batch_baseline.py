#!/usr/bin/env python3
"""Batch runner for official competition Baseline / Agent across all 145 valid VerilogEval tasks.

Features:
1. Automatically detects and imports dataset_spec-to-rtl using official veval_import.py.
2. Filters out the 11 flawed/inconsistent tasks explicitly documented in official selftest/README.md.
3. Calls untouched official run_baseline.sh or run.sh for each task.
4. Supports auto-resume: skips already completed non-empty solutions on restart.
5. Emits structured progress, timing, and an aggregated summary.json.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.solve_timing import run_solver, return_message

# 11 tasks explicitly documented as defective or contradictory in official selftest/README.md:
# 4 defect tasks (reference itself fails Vivado simulation/elaboration/timeout)
# 7 inconsistent tasks (prompt contradicts testbench/reference or initial-state sensitive)
EXCLUDED_TASKS = {
    "Prob099_m2014_q6c",
    "Prob082_lfsr32",
    "Prob141_count_clock",
    "Prob156_review2015_fancytimer",
    "Prob093_ece241_2014_q3",
    "Prob149_ece241_2013_q4",
    "Prob062_bugs_mux2",
    "Prob034_dff8",
    "Prob053_m2014_q4d",
    "Prob104_mt2015_muxdff",
    "Prob078_dualedge",
}


def prepare_tasks(repo_root: Path, tasks_dir: Path) -> list[Path]:
    """Ensure tasks directory is ready and return sorted list of 145 valid tasks."""
    if not tasks_dir.is_dir() or not any(tasks_dir.glob("Prob*")):
        print(f"[*] 目标题集目录 {tasks_dir} 未就绪，正在准备...")
        
        # Look for raw verilog-eval sources
        raw_candidates = [
            repo_root / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl",
            repo_root / "verilog-eval" / "dataset_spec-to-rtl",
            Path("/workspace/verilog-eval/dataset_spec-to-rtl"),
        ]
        raw_dir = next((p for p in raw_candidates if p.is_dir()), None)

        if not raw_dir:
            print("[*] 本地未找到 dataset_spec-to-rtl，正在从国内加速镜像拉取 verilog-eval...")
            clone_cmd = [
                "git", "clone", "--depth", "1",
                "https://ghproxy.net/https://github.com/NVlabs/verilog-eval.git",
                str(repo_root / "verilog-eval"),
            ]
            res = subprocess.run(clone_cmd)
            if res.returncode != 0:
                print("[!] git clone 失败，尝试备用地址...")
                subprocess.run([
                    "git", "clone", "--depth", "1",
                    "https://gitee.com/mirrors/verilog-eval.git",
                    str(repo_root / "verilog-eval"),
                ], check=True)
            raw_dir = repo_root / "verilog-eval" / "dataset_spec-to-rtl"

        importer = repo_root / "docs" / "rtlagent2026_official" / "selftest" / "veval_import.py"
        print(f"[*] 正在调用官方转换器 {importer.name} 转换数据集...")
        subprocess.run(
            [sys.executable, str(importer), "--src", str(raw_dir), "--out", str(tasks_dir)],
            check=True,
        )

    # Collect and filter valid tasks
    all_task_dirs = sorted([d for d in tasks_dir.iterdir() if d.is_dir() and ((d / "task.json").is_file() or (d / "prompt.txt").is_file())])
    valid_tasks = [d for d in all_task_dirs if d.name not in EXCLUDED_TASKS]
    excluded_found = [d.name for d in all_task_dirs if d.name in EXCLUDED_TASKS]

    print(f"[*] 题集扫描完成：共发现 {len(all_task_dirs)} 题")
    print(f"[*] 自动排除官方缺陷/矛盾题 {len(excluded_found)} 道: {', '.join(sorted(excluded_found))}")
    print(f"[*] 最终有效评测集题数：{len(valid_tasks)} 道")
    return valid_tasks


def run_batch(repo_root: Path, tasks: list[Path], output_dir: Path, mode: str = "baseline", limit: int | None = None) -> None:
    """Run baseline or agent sequentially across all valid tasks."""
    runner_script = repo_root / ("run.sh" if mode == "agent" else "run_baseline.sh")
    if not runner_script.is_file():
        raise FileNotFoundError(f"找不到启动脚本: {runner_script}")

    output_dir.mkdir(parents=True, exist_ok=True)
    target_tasks = tasks[:limit] if limit else tasks
    total = len(target_tasks)
    mode_title = "智能体 (Agent)" if mode == "agent" else "基线 (Baseline)"

    print(f"\n{'='*70}")
    print(f" 🚀 开始批量运行官方 {mode_title} (共 {total} 道题)")
    print(f" 启动入口: {runner_script.resolve()}")
    print(f" 输出目录: {output_dir.resolve()}")
    print(f"{'='*70}\n")

    results = []
    total_start = time.time()
    skipped_count = 0
    success_count = 0

    for idx, task_dir in enumerate(target_tasks, start=1):
        task_id = task_dir.name
        task_out = output_dir / task_id
        task_out.mkdir(parents=True, exist_ok=True)
        solution_file = task_out / "solution.v"

        # Check resume condition
        if solution_file.is_file() and solution_file.stat().st_size > 0:
            print(f"[{idx:3d}/{total}] {task_id:<32} [跳过] 已有生成结果 ({solution_file.stat().st_size} 字节)")
            skipped_count += 1
            results.append({
                "task_id": task_id,
                "status": "cached",
                "bytes": solution_file.stat().st_size,
                "elapsed_s": 0.0,
            })
            continue

        print(f"[{idx:3d}/{total}] 正在运行 {task_id}...", end="", flush=True)
        timing = run_solver(["bash", str(runner_script), str(task_dir), str(task_out)],
                            cwd=repo_root, task_id=task_id, output_dir=task_out, mode=mode)
        elapsed = timing["solve_elapsed_s"]
        print("\n" + return_message(timing), flush=True)
        has_solution = solution_file.is_file() and solution_file.stat().st_size > 0
        file_size = solution_file.stat().st_size if has_solution else 0

        if timing["return_code"] == 0 and has_solution:
            print(f"\r[{idx:3d}/{total}] {task_id:<32} [成功] 耗时 {elapsed:5.1f}s | 大小: {file_size:4d} 字节")
            success_count += 1
            status = "success"
        else:
            print(f"\r[{idx:3d}/{total}] {task_id:<32} [异常] RC={timing['return_code']} | 大小: {file_size} 字节 (详见 run.log)")
            status = "failed"

        results.append({
            "task_id": task_id,
            "status": status,
            "return_code": timing["return_code"],
            "bytes": file_size,
            "elapsed_s": elapsed,
            "solve_elapsed_s": elapsed,
            "done_at_beijing": timing["done_at_beijing"],
            "returned_at": timing["returned_at"],
        })

    total_elapsed = round(time.time() - total_start, 2)
    valid_results = [r for r in results if r.get("bytes", 0) > 0]

    summary = {
        "benchmark": "VerilogEval-v2-145",
        "mode": mode,
        "total_tasks": total,
        "completed_solutions": len(valid_results),
        "skipped_resumed": skipped_count,
        "newly_generated": success_count,
        "total_wall_clock_s": total_elapsed,
        "avg_time_per_task_s": round(total_elapsed / max(1, total - skipped_count), 2) if (total - skipped_count) > 0 else 0.0,
        "results": results,
    }

    summary_file = output_dir / "summary.json"
    summary_file.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n{'='*70}")
    print(f" 批量 {mode_title} 运行完成！")
    print(f" - 总题数: {total} 道 (已成功产出解: {len(valid_results)}/{total})")
    print(f" - 总耗时: {total_elapsed} 秒")
    print(f" - 汇总文件已保存至: {summary_file}")
    print(f"{'='*70}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch runner for 145 official tasks (baseline or agent)")
    parser.add_argument("--mode", choices=["baseline", "agent"], default="baseline", help="Run mode: baseline or agent (default: baseline)")
    parser.add_argument("--tasks-dir", type=Path, default=None, help="Directory containing converted tasks (default: tasks_veval)")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output directory (default: runs/<mode>_all)")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N tasks (for quick test)")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    tasks_dir = args.tasks_dir or (repo_root / "tasks_veval")
    if args.output_dir:
        output_dir = args.output_dir if args.output_dir.is_absolute() else (repo_root / args.output_dir)
    else:
        output_dir = repo_root / "runs" / f"{args.mode}_all"

    tasks = prepare_tasks(repo_root, tasks_dir)
    run_batch(repo_root, tasks, output_dir, mode=args.mode, limit=args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
