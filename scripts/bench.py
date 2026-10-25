#!/usr/bin/env python3
"""Unified Benchmark & Pipeline CLI for FPGA_SocChina_2026.

Supports flexible task selection and full-stack execution:
  - Baseline or Agent generation across all 145 tasks or a single task (e.g. task 38).
  - Optional official Vivado 2026.1 L0~L3 grading (default 3 workers).
  - Stream grading (grade concurrently while generating).
  - Automatic comparison report generation.

Examples:
  1. Generate all 145 baseline tasks and grade with 3 workers:
     python3 scripts/bench.py --mode baseline --all --grade

  2. Run Agent on a single task (task 38) and immediately grade it:
     python3 scripts/bench.py --mode agent --task 38 --grade

  3. Run Agent on an explicit task folder:
     python3 scripts/bench.py --mode agent --task tasks/ex01_popcount8 --grade

  4. Run Agent across all tasks with realtime stream grading:
     python3 scripts/bench.py --mode agent --all --grade --stream --workers 3

  5. Grade an existing solution folder without re-generating:
     python3 scripts/bench.py --grade-only runs/agent_all --workers 4 --report

  6. Full auto pipeline (finish baseline -> run agent -> stream grade -> export report):
     python3 scripts/bench.py --mode auto --workers 3
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "docs" / "rtlagent2026_official" / "selftest"))
sys.path.append(str(REPO_ROOT / "tools" / "official_selftest"))
from grading_report import build_report, print_report
from solve_timing import run_solver, return_message

# 11 defective/inconsistent tasks documented in official selftest/README.md
EXCLUDED_TASKS = {
    "Prob099_m2014_q6c", "Prob082_lfsr32", "Prob141_count_clock", "Prob156_review2015_fancytimer",
    "Prob093_ece241_2014_q3", "Prob149_ece241_2013_q4", "Prob062_bugs_mux2",
    "Prob034_dff8", "Prob053_m2014_q4d", "Prob104_mt2015_muxdff", "Prob078_dualedge",
}


def ensure_environment() -> None:
    """Ensure essential environment defaults are loaded if not in shell."""
    if "XILINX_VIVADO" not in os.environ and Path("/tools/Xilinx/2026.1/Vivado").is_dir():
        os.environ["XILINX_VIVADO"] = "/tools/Xilinx/2026.1/Vivado"
        os.environ["PATH"] = f"/tools/Xilinx/2026.1/Vivado/bin:{os.environ.get('PATH', '')}"

    if "XILINXD_LICENSE_FILE" not in os.environ:
        for lic_candidate in [
            Path("/workspace/Xilinx.lic"),
            Path("/workspace/licenses/Xilinx.lic"),
            Path.home() / ".Xilinx" / "Xilinx.lic",
        ]:
            if lic_candidate.is_file():
                os.environ["XILINXD_LICENSE_FILE"] = str(lic_candidate)
                break

    if "MODEL_NAME" not in os.environ:
        os.environ["MODEL_NAME"] = "gpt-oss-20b"
    if "LLM_BASE_URL" not in os.environ:
        os.environ["LLM_BASE_URL"] = "http://127.0.0.1:8000/v1"
    if "EDA_TMP" not in os.environ:
        os.environ["EDA_TMP"] = "/var/tmp/eda"
    os.environ.setdefault('AGENT_TMP','/var/tmp')
    os.environ.setdefault('SELFTEST_TMP','/var/tmp')
    os.environ.setdefault('OMP_NUM_THREADS','16')
    os.environ.setdefault('FPGA_DEADLINE_S','900')
    os.environ.setdefault('XILINXD_LICENSE_FILE','2100@vivado-lic.fpgachina.svc.cluster.local')
    os.environ.setdefault('FLEXLM_TIMEOUT','300000000')
    if "TRACK" not in os.environ:
        os.environ["TRACK"] = "rtl"


def is_pool(path: Path) -> bool:
    """A task bank is any directory whose children are task folders.

    The first bank was named ``ProbNNN_*``, so the probe used to look for that
    prefix. Other banks (``cvdp_01_*``) have the same ``task.json``/``prompt.txt``
    layout and were rejected outright, silently falling back to tasks_veval.
    """
    if not path.is_dir():
        return False
    return any(child.is_dir() and ((child / "task.json").is_file()
                                   or (child / "prompt.txt").is_file())
               for child in path.iterdir())


def resolve_task_pool(tasks_dir: Path) -> list[Path]:
    """Scan and return all valid tasks in sorted order."""
    if not is_pool(tasks_dir):
        # Look for candidate directories
        candidates = [
            REPO_ROOT / "tasks_veval",
            REPO_ROOT / "tasks",
            Path("/workspace/tasks_veval"),
            Path("/workspace/FPGA_SocChina_2026/tasks_veval"),
        ]
        found = next((p for p in candidates if is_pool(p)), None)
        if found:
            tasks_dir = found
        else:
            # Fallback to local tasks directory if present
            if (REPO_ROOT / "tasks").is_dir():
                tasks_dir = REPO_ROOT / "tasks"

    all_dirs = sorted([
        d for d in tasks_dir.iterdir()
        if d.is_dir() and ((d / "task.json").is_file() or (d / "prompt.txt").is_file())
    ])
    valid_tasks = [d for d in all_dirs if d.name not in EXCLUDED_TASKS]
    return valid_tasks


def select_target_tasks(
    all_tasks: list[Path],
    task_spec: str | None = None,
    range_spec: str | None = None,
) -> list[Path]:
    """Select specific tasks based on task name, number/index, or range."""
    if not task_spec and not range_spec:
        return all_tasks

    if range_spec:
        # Format e.g. "1-20" or "30-50"
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", range_spec.strip())
        if m:
            start_idx = max(1, int(m.group(1))) - 1
            end_idx = min(len(all_tasks), int(m.group(2)))
            return all_tasks[start_idx:end_idx]
        else:
            raise ValueError(f"无效的范围格式: {range_spec}，示例: --range 1-20")

    if task_spec:
        spec = task_spec.strip()
        # Direct directory path check
        p = Path(spec)
        if p.is_dir():
            return [p]
        if (REPO_ROOT / spec).is_dir():
            return [REPO_ROOT / spec]

        # Numeric index check (e.g. "38", "1")
        if spec.isdigit():
            target_num = int(spec)
            # Try matching Prob{num:03d} or Prob{num}
            prefix_pattern = f"Prob{target_num:03d}_"
            for t in all_tasks:
                if t.name.startswith(prefix_pattern) or t.name.startswith(f"Prob{target_num}_"):
                    return [t]
            # If not matched by prefix, use 1-indexed position in pool
            if 1 <= target_num <= len(all_tasks):
                return [all_tasks[target_num - 1]]

        # Fuzzy string / prefix match
        matched = [t for t in all_tasks if spec.lower() in t.name.lower()]
        if matched:
            return matched[:1]

        raise ValueError(f"未在题库中找到符合 '{spec}' 的题目。共扫描到 {len(all_tasks)} 道有效题。")

    return all_tasks


def select_explicit_tasks(all_tasks: list[Path], specs: list[str]) -> list[Path]:
    """Select exact task IDs/numbers, never fall back to a pool position."""
    selected = []
    for spec in specs:
        matches = [task for task in all_tasks if task.name == spec or (
            spec.isdigit() and re.match(rf"^Prob0*{int(spec)}_", task.name))]
        if len(matches) != 1:
            raise ValueError(f"Task {spec!r} must identify exactly one available task; found {len(matches)}")
        if matches[0] not in selected:
            selected.append(matches[0])
    return selected


def allocate_run_directory(root: Path, prefix: str = "run") -> Path:
    """Atomically allocate an independent numbered namespace, preserving outputs."""
    if prefix not in {"run", "baseline_extra"}:
        raise ValueError("Output prefix must be run or baseline_extra")
    root.mkdir(parents=True, exist_ok=True)
    numbers = [int(match.group(1)) for path in root.iterdir()
               if (match := re.fullmatch(re.escape(prefix) + r"([1-9][0-9]*)", path.name))]
    number = max(numbers, default=0) + 1
    while True:
        path = root / f"{prefix}{number}"
        try:
            path.mkdir()
            return path.resolve()
        except FileExistsError:
            number += 1


def default_output_directory(tasks: list[Path], mode: str) -> Path:
    """Extra-dataset runs have separate baseline numbering; legacy defaults stay put."""
    extra = bool(tasks) and (tasks[0].parent / "dataset_manifest.json").is_file()
    if extra:
        return allocate_run_directory(REPO_ROOT / "runs",
                                      "baseline_extra" if mode == "baseline" else "run")
    return REPO_ROOT / "runs" / ("agent_all" if mode == "agent" else "baseline_all")


def run_single_generation(
    runner_script: Path,
    task_dir: Path,
    out_dir: Path,
    timeout_s: float = 900.0,
) -> tuple[int, float, int]:
    """Run runner script for a single task and return (rc, elapsed_s, size_bytes)."""
    task_out = out_dir / task_dir.name
    task_out.mkdir(parents=True, exist_ok=True)
    sol_file = task_out / "solution.v"

    # Quick skip if already generated non-empty solution
    if sol_file.is_file() and sol_file.stat().st_size > 0:
        return 0, 0.0, sol_file.stat().st_size

    timing = run_solver(
        ["bash", str(runner_script), str(task_dir.resolve()), str(task_out.resolve())],
        cwd=REPO_ROOT, task_id=task_dir.name, output_dir=task_out,
        mode="baseline" if runner_script.name == "run_baseline.sh" else "agent",
        timeout_s=timeout_s, log_name="generation.log",
    )
    print(return_message(timing), flush=True)
    return timing["return_code"], timing["solve_elapsed_s"], timing["solution_bytes"]


def grade_task_single(
    task_dir: Path,
    sol_file: Path,
    timeout_s: float = 180.0,
) -> dict:
    """Grade a single task using the official judge."""
    try:
        from judge import judge
        return judge(
            task_dir=str(task_dir.resolve()),
            solution_path=str(sol_file.resolve()),
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return {
            "task_id": task_dir.name,
            "level": 0,
            "coefficient": 0.0,
            "stages": {"compile": False, "simulate": False, "synth": False},
            "tool_error": f"评测器异常: {exc}",
            "elapsed_s": 0.0,
        }


def format_grade_line(idx: int, total: int, res: dict) -> str:
    tid = res.get("task_id", "unknown")
    lvl = res.get("level")
    coeff = res.get("coefficient", 0.0)
    tool_err = res.get("tool_error")

    stages_str = "".join(
        c if res.get("stages", {}).get(k) else "-"
        for c, k in (("C", "compile"), ("M", "simulate"), ("S", "synth"))
    )

    detail = ""
    if tool_err:
        detail = f"\033[33m[{tool_err}]\033[0m"
    elif res.get("mismatches") is not None:
        m = res["mismatches"]
        s = res.get("samples", 0)
        detail = f"\033[32m0/{s} 匹配(通过)\033[0m" if m == 0 else f"\033[31m失配={m}/{s}\033[0m"

    lvl_color = "\033[32m" if lvl == 3 else ("\033[36m" if lvl == 2 else "\033[33m")
    lvl_str = f"{lvl_color}L{lvl}\033[0m" if lvl is not None else "\033[31mERR\033[0m"
    return f"[{idx:3d}/{total}] {tid:<30} {lvl_str:<13} {stages_str:<9} {coeff:4.1f}   {res.get('elapsed_s', 0):4.1f}s  {detail}"


def execute_pipeline(args: argparse.Namespace) -> int:
    ensure_environment()
    # Streaming Agent generation may run its own Vivado alongside graders.
    limit=3 if args.mode.lower() in ('agent','auto') and args.stream and not args.grade_only else 4
    if args.workers<1:raise ValueError('workers must be positive')
    if args.workers>limit:
        print(f'[*] EDA resource limit: grading workers {args.workers} -> {limit}',flush=True)
        args.workers=limit
    tasks_dir = Path(args.tasks_dir)
    all_valid_tasks = resolve_task_pool(tasks_dir)
    target_tasks = select_target_tasks(all_valid_tasks, args.task, args.range)
    if getattr(args, "tasks", None):
        if args.task or args.range or getattr(args, "all", False):
            raise ValueError("Use --tasks alone, not with --task/--range/--all")
        target_tasks = select_explicit_tasks(all_valid_tasks, args.tasks)

    mode = args.mode.lower()
    total_tasks = len(target_tasks)

    # 1. Grade-only mode
    if args.grade_only or mode == "grade-only":
        sol_dir = Path(args.grade_only) if args.grade_only else Path(args.output_dir)
        grade_selected_tasks(target_tasks, sol_dir, args.workers, args.timeout, "eval")
        if args.report:
            from export_experiment_report import main as export_main
            export_main()
        return 0

    # 2. Setup script & output folder
    if mode == "auto":
        print("\n" + "=" * 75)
        print(" 🚀 启动全自动流水线 (Auto Pipeline: Baseline -> Agent -> 8-Worker Grade -> Report)")
        print("=" * 75)
        # 2.1 检查后台是否有正在运行的基线生成
        def is_baseline_active() -> bool:
            try:
                out = subprocess.check_output(["ps", "-eo", "cmd"], text=True)
                return any(
                    ("baseline.py" in line or "run_baseline.sh" in line)
                    and "bench.py" not in line
                    and "grep" not in line
                    for line in out.splitlines()
                )
            except Exception:
                return False

        base_out = REPO_ROOT / "runs" / "baseline_all"
        if is_baseline_active():
            print("[*] 检测到外部 Baseline 生成进程正在运行中，已进入静默监听等待...")
            while is_baseline_active():
                c = len(list(base_out.glob("*/solution.v"))) if base_out.is_dir() else 0
                print(f"\r[*] [等待 Baseline 生成结束] 当前进度: [{c}/{total_tasks}] ... ", end="", flush=True)
                time.sleep(10)
            print("\n[*] Baseline 外部生成结束。")
        else:
            existing_base = list(base_out.glob("*/solution.v")) if base_out.is_dir() else []
            if len(existing_base) < total_tasks:
                print(f"[*] 阶段 1/3: 批量生成 Baseline ({len(existing_base)}/{total_tasks} 已就绪)...")
                args_base = argparse.Namespace(**vars(args))
                args_base.mode = "baseline"
                args_base.output_dir = str(base_out)
                args_base.grade = True
                args_base.stream = True
                args_base.report = False
                execute_pipeline(args_base)
            else:
                print(f"[*] Baseline 产物已完备 ({len(existing_base)} 题)，跳过生成。")
                if not (base_out / "grading" / "grade_report.json").is_file():
                    print("[*] 正在对现有 Baseline 进行 8 进程并发判级...")
                    from grade_solutions import grade_all
                    grade_all(tasks_dir=tasks_dir, solutions_dir=base_out, workers=args.workers, mode_name="baseline")

        # 2.2 执行 Agent 生成与实时判级
        print("\n[*] 阶段 2/3: 批量生成 Agent 并同步实时评测...")
        agent_out = REPO_ROOT / "runs" / "agent_all"
        args_agent = argparse.Namespace(**vars(args))
        args_agent.mode = "agent"
        args_agent.output_dir = str(agent_out)
        args_agent.grade = True
        args_agent.stream = True
        args_agent.report = True
        execute_pipeline(args_agent)

        # 2.3 自动导出最终实验对比报告
        print("\n[*] 阶段 3/3: 导出终局实验对比报告...")
        from export_experiment_report import main as export_main
        export_main()
        return 0

    runner_script = REPO_ROOT / ("run.sh" if mode == "agent" else "run_baseline.sh")
    output_dir = Path(args.output_dir) if args.output_dir else default_output_directory(target_tasks, mode)
    output_dir.mkdir(parents=True, exist_ok=True)
    declared=json.loads((REPO_ROOT/'manifest.json').read_text(encoding='utf-8'))
    (output_dir / "run_manifest.json").write_text(json.dumps({
        "mode": mode, "task_ids": [task.name for task in target_tasks],
        "tasks_total": total_tasks, "tasks_dir": str(tasks_dir.resolve()),
        "output_dir": str(output_dir.resolve()), "stream_grading": bool(args.grade and args.stream),
        "workers": args.workers,
        "official_revision":declared['official_revision'],"generation":declared.get('generation',{}),
        "configured_context":declared['context'],"deadline_s":float(os.environ.get('FPGA_DEADLINE_S','900')),
        "solver_timeout_s":args.timeout,
        "reading_max_tokens":int(os.environ.get('READING_MAX_TOKENS','4096')) if mode=='agent' else None,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    mode_title = "智能体 (Agent)" if mode == "agent" else "基线 (Baseline)"
    print(f"\n{'='*75}")
    print(f" 🚀 FPGA_SocChina_2026 统一运行器: {mode_title}")
    print(f" 目标题数:   {total_tasks} 题 (来自 {tasks_dir.name})")
    print(f" 输出目录:   {output_dir.resolve()}")
    print(f" 启动入口:   {runner_script.name}")
    print(f" 自动评测:   {'启用 (并发 ' + str(args.workers) + ' Workers)' if args.grade else '跳过'}")
    print(f"{'='*75}\n")

    # 3. Execution loop (Sequential generation with optional stream grading)
    graded_results = []
    stream_futures = {}
    completed_count = 0
    result_lock = threading.Lock()

    def show_completed(future):
        nonlocal completed_count
        res = future.result()
        with result_lock:
            completed_count += 1
            print(format_grade_line(completed_count, total_tasks, res), flush=True)

    if args.grade and args.stream and total_tasks > 1:
        executor = ProcessPoolExecutor(max_workers=args.workers)
    else:
        executor = None

    fail_streak = 0
    t_start = time.time()

    for idx, t_dir in enumerate(target_tasks, start=1):
        task_id = t_dir.name
        rc, elapsed, size = run_single_generation(runner_script, t_dir, output_dir, timeout_s=args.timeout)

        status_str = f"rc={rc} size={size}B elapsed={elapsed}s"
        if size > 0:
            status_color = "\033[32m"
            fail_streak = 0
        else:
            status_color = "\033[31m"
            fail_streak += 1

        print(f"[{idx:3d}/{total_tasks}] {task_id:<30} {status_color}{status_str}\033[0m")

        if fail_streak == 3 and mode == "agent":
            print(f"\n[!] ⚠️ 连续检测到 3 道题生成 0 字节，请检查推理后端: curl {os.environ.get('LLM_BASE_URL', 'http://127.0.0.1:8000/v1')}/models")

        sol_file = output_dir / task_id / "solution.v"
        if not sol_file.is_file():
            sol_file = output_dir / f"{task_id}.v"

        # Stream grading dispatch
        if executor and sol_file.is_file() and sol_file.stat().st_size > 0:
            fut = executor.submit(grade_task_single, t_dir, sol_file, args.timeout)
            stream_futures[fut] = (idx, task_id)
            fut.add_done_callback(show_completed)

    # 4. Grading phase
    if args.grade:
        print(f"\n{'-'*75}")
        print(f" ⚖️ 正在执行官方 Vivado 2026.1 分级评测 (L0~L3)...")
        print(f"{'-'*75}")

        if executor:
            # Collect stream grading results
            for fut in as_completed(stream_futures):
                res = fut.result()
                graded_results.append(res)
            executor.shutdown(wait=True)
            save_grade_report(target_tasks, graded_results, output_dir, mode, args.workers)
        elif total_tasks == 1:
            # Single task grading
            sol_file = output_dir / target_tasks[0].name / "solution.v"
            if not sol_file.is_file():
                sol_file = output_dir / f"{target_tasks[0].name}.v"
            if sol_file.is_file() and sol_file.stat().st_size > 0:
                res = grade_task_single(target_tasks[0], sol_file, args.timeout)
                graded_results.append(res)
                print(format_grade_line(1, 1, res))
            save_grade_report(target_tasks, graded_results, output_dir, mode, args.workers)
        else:
            grade_selected_tasks(target_tasks, output_dir, args.workers, args.timeout, mode)

    total_time = round(time.time() - t_start, 1)
    print(f"\n[*] 任务全部完成，总耗时: {total_time}s\n")

    # 5. Optional report export
    if args.report:
        from export_experiment_report import main as export_main
        export_main()

    return 0


def save_grade_report(tasks, records, output_dir, mode, workers):
    grading_dir = output_dir / "grading"
    report = build_report([task.name for task in tasks], records, output_dir,
                          results_dir=grading_dir / "results", mode=mode,
                          extra={"workers": workers})
    (grading_dir / "grade_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_report(report)
    return report


def grade_selected_tasks(tasks, output_dir, workers, timeout_s, mode):
    """Grade exactly the selected scope, including missing outputs in the report."""
    from grading_report import solution_path
    work = [(task, solution_path(output_dir, task.name)) for task in tasks]
    work = [(task, sol) for task, sol in work if sol.is_file() and sol.stat().st_size > 0]
    records = []
    if workers <= 1:
        for task, sol in work:
            records.append(grade_task_single(task, sol, timeout_s))
            print(format_grade_line(len(records), len(tasks), records[-1]), flush=True)
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(grade_task_single, task, sol, timeout_s) for task, sol in work]
            for future in as_completed(futures):
                records.append(future.result())
                print(format_grade_line(len(records), len(tasks), records[-1]), flush=True)
    return save_grade_report(tasks, records, output_dir, mode, workers)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Unified FPGA_SocChina_2026 Benchmarking & Pipeline CLI",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--mode", type=str, default="baseline",
        choices=["baseline", "agent", "auto", "grade-only"],
        help="运行模式: baseline (基线直出), agent (智能体), auto (全自动流水线), grade-only (仅评测)",
    )
    parser.add_argument(
        "--task", type=str, default=None,
        help="指定单题运行，支持: 题号 (如 38), 完整题名 (如 Prob038_count1to10), 或相对路径 (如 tasks/ex01_popcount8)",
    )
    parser.add_argument(
        "--tasks", nargs="+", default=None,
        help="指定多道题的精确题号或题名，如 --tasks 31 35 37 38 40（不是题库序号）",
    )
    parser.add_argument(
        "--range", type=str, default=None,
        help="指定题目序号区间 (如 1-20)",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="全量运行题库中的全部 145 道有效题目 (默认)",
    )
    parser.add_argument(
        "--grade", action="store_true",
        help="生成完成后自动调用 Vivado 2026.1 进行官方 L0~L3 分级评测",
    )
    parser.add_argument(
        "--stream", action="store_true",
        help="边生成边并发判级 (生成一道立即评测一道)",
    )
    parser.add_argument(
        "--workers", type=int, default=3,
        help="Vivado评分进程数（默认3，为Agent内部EDA预留1个名额）",
    )
    parser.add_argument(
        "--grade-only", type=str, default=None,
        help="跳过生成，仅对指定的解目录进行批量评测",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="评测完成后自动生成/更新 docs/EXPERIMENT_REPORT.md",
    )
    parser.add_argument(
        "--tasks-dir", type=str, default="tasks_veval",
        help="题库目录路径 (默认: tasks_veval)",
    )
    parser.add_argument(
        "--output-dir", type=str, default=None,
        help="输出产物目录路径 (默认: runs/baseline_all 或 runs/agent_all)",
    )
    parser.add_argument(
        "--timeout", type=float, default=900.0,
        help="单题超时上限 (秒)",
    )

    args = parser.parse_args()
    return execute_pipeline(args)


if __name__ == "__main__":
    raise SystemExit(main())
