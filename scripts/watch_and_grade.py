#!/usr/bin/env python3
"""Live Watcher & Grader: Monitors solutions as they are generated and grades them in real time in parallel.

Usage:
    python3 scripts/watch_and_grade.py --tasks-dir tasks_veval --solutions-dir runs/baseline_all --workers 8
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import time

# Add official selftest directory to sys.path to reuse official judge logic
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from scripts.grading_report import build_report, print_report
JUDGE_DIR = REPO_ROOT / "docs" / "rtlagent2026_official" / "selftest"
sys.path.insert(0, str(JUDGE_DIR))

try:
    from judge import judge
except ImportError:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "official_selftest"))
    from judge import judge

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

# 11 flawed/inconsistent tasks documented in official README
EXCLUDED_TASKS = {
    "Prob099_m2014_q6c", "Prob082_lfsr32", "Prob141_count_clock", "Prob156_review2015_fancytimer",
    "Prob093_ece241_2014_q3", "Prob149_ece241_2013_q4", "Prob062_bugs_mux2",
    "Prob034_dff8", "Prob053_m2014_q4d", "Prob104_mt2015_muxdff", "Prob078_dualedge",
}


def is_generator_running() -> bool:
    """Check if any baseline or agent generation process is active."""
    try:
        import subprocess
        out = subprocess.check_output(["ps", "-eo", "cmd"], text=True)
        return any(
            ("run_batch_baseline" in line or "run_baseline" in line or "baseline.py" in line or "official_entry" in line)
            and "watch_and_grade" not in line
            for line in out.splitlines()
        )
    except Exception:
        return True


def watch_and_grade(
    tasks_dir: Path,
    solutions_dir: Path,
    out_dir: Path | None = None,
    mode_name: str = "baseline",
    poll_interval: float = 1.0,
    idle_exit_seconds: float = 45.0,
    workers: int = 8,
) -> dict:
    if not tasks_dir.is_dir():
        raise FileNotFoundError(f"题集目录不存在: {tasks_dir}")

    solutions_dir.mkdir(parents=True, exist_ok=True)
    out_dir = out_dir or (solutions_dir / "grading")
    logs_dir = out_dir / "logs"
    results_dir = out_dir / "results"
    logs_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    # Collect valid tasks to evaluate (excluding the 11 bad ones)
    all_tasks = sorted([
        d for d in tasks_dir.iterdir()
        if d.is_dir() and ((d / "task.json").is_file() or (d / "prompt.txt").is_file())
    ])
    tasks = [d for d in all_tasks if d.name not in EXCLUDED_TASKS]
    total_expected = len(tasks)
    task_map = {t.name: t for t in tasks}

    print(f"\n{'='*75}")
    print(f" 🚀 实时流水线判级监听器已启动 (Watch & Grade - 并行加速版)")
    print(f" 监听目录:   {solutions_dir.resolve()}")
    print(f" 目标题集:   {tasks_dir.resolve()} (有效题数: {total_expected} 题)")
    print(f" 评测并发:   {workers} Workers")
    print(f" 模式:       检测到产物即刻多线程并发判级，持续监听直到全部完成")
    print(f"{'='*75}\n")
    print(f"{'序号':<10} {'题目 ID':<30} {'等级':<4} {'阶段(CMS)':<9} {'得分':<6} {'耗时':<6} {'判定详情'}")
    print("-" * 75)

    graded_tasks = set()
    submitted_tasks = set()
    evaluated_records = []
    last_action_time = time.time()

    # Pre-load any existing results if resuming
    for res_file in results_dir.glob(f"{mode_name}.*.s0.json"):
        try:
            record = json.loads(res_file.read_text(encoding="utf-8"))
            # A previous empty-output snapshot must not hide a newly generated solution.
            if record.get("grading_basis") == "empty_solution_rule":
                continue
            tid = record.get("task_id")
            if tid and tid in task_map and tid not in graded_tasks:
                graded_tasks.add(tid)
                submitted_tasks.add(tid)
                evaluated_records.append(record)
        except Exception:
            pass

    if graded_tasks:
        print(f"[*] 发现历史已判级记录 {len(graded_tasks)} 题，继续监听新题目...\n")

    futures = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while True:
            # 1. Scan for newly ready solution.v files
            for task_dir in tasks:
                task_id = task_dir.name
                if task_id in submitted_tasks:
                    continue

                sol_file = solutions_dir / task_id / "solution.v"
                if not sol_file.is_file():
                    sol_file = solutions_dir / f"{task_id}.v"

                # Check if file exists and has content
                if sol_file.is_file() and sol_file.stat().st_size > 0:
                    submitted_tasks.add(task_id)
                    f = executor.submit(
                        judge,
                        task_dir=str(task_dir),
                        solution_path=str(sol_file),
                        outdir=str(logs_dir),
                        timeout_s=180.0,
                    )
                    futures[f] = (task_id, task_dir, sol_file)

            # 2. Check completed futures (non-blocking)
            done_futures = [f for f in futures if f.done()]
            for f in done_futures:
                task_id, task_dir, sol_file = futures.pop(f)
                try:
                    res = f.result()
                except Exception as exc:
                    res = {
                        "task_id": task_id,
                        "level": 0,
                        "coefficient": 0.0,
                        "stages": {"compile": False, "simulate": False, "synth": False},
                        "tool_error": f"评测异常: {exc}",
                        "elapsed_s": 0.0,
                    }

                graded_tasks.add(task_id)
                evaluated_records.append(res)
                last_action_time = time.time()

                level = res.get("level")
                coeff = res.get("coefficient", 0.0)
                tool_error = res.get("tool_error")

                # Save individual json record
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
                print(f"[{len(graded_tasks):3d}/{total_expected}] {task_id:<30} {lvl_str:<13} {stages_str:<9} {coeff:4.1f}   {res['elapsed_s']:4.1f}s  {detail}")


            # 3. Check exit conditions
            if len(graded_tasks) >= total_expected and not futures:
                print(f"\n[*] 题集全部 {total_expected} 题已全部完成评测！")
                break

            generator_active = is_generator_running()
            if not generator_active and not futures:
                idle = time.time() - last_action_time
                if idle >= idle_exit_seconds:
                    print(f"\n[*] 生成进程已退出，且等待 {idle_exit_seconds:.0f}s 无新产物，自动结束监听。")
                    break

            time.sleep(poll_interval)

    # Print final summary
    print("-" * 75)
    report = build_report([task.name for task in tasks], evaluated_records, solutions_dir,
                          results_dir=results_dir, mode=mode_name)
    print_report(report)
    report_file = out_dir / "grade_report.json"
    report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[*] 完整报告已归档至: {report_file}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Live streaming watcher and grader for RTL solutions")
    parser.add_argument("--tasks-dir", type=Path, default=REPO_ROOT / "tasks_veval", help="Path to task set")
    parser.add_argument("--solutions-dir", type=Path, default=REPO_ROOT / "runs" / "baseline_all", help="Path to solutions directory")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for grading report")
    parser.add_argument("--mode", type=str, default="baseline", help="Mode name (baseline or agent)")
    parser.add_argument("--interval", type=float, default=1.0, help="Polling interval in seconds")
    parser.add_argument("--idle-exit", type=float, default=60.0, help="Seconds of inactivity after generator exits before stopping")
    parser.add_argument("--workers", type=int, default=8, help="Parallel worker threads for judging (default: 8)")
    args = parser.parse_args()

    watch_and_grade(
        tasks_dir=args.tasks_dir,
        solutions_dir=args.solutions_dir,
        out_dir=args.out_dir,
        mode_name=args.mode,
        poll_interval=args.interval,
        idle_exit_seconds=args.idle_exit,
        workers=args.workers,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
