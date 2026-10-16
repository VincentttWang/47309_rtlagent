#!/usr/bin/env python3
"""Autonomous Agent Pipeline: Waits for Baseline, runs Agent, and grades in real-time.

Self-contained: Zero network requests needed. Paste and run directly on Linux server.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from collections import Counter

REPO_ROOT = Path(__file__).resolve().parent if (Path(__file__).resolve().parent / "run.sh").is_file() else Path("/workspace/FPGA_SocChina_2026")
sys.path.insert(0, str(REPO_ROOT / "docs" / "rtlagent2026_official" / "selftest"))

try:
    from judge import judge
except ImportError:
    # Fallback to direct import path
    sys.path.insert(0, str(REPO_ROOT / "tools" / "official_selftest"))
    from judge import judge

EXCLUDED_TASKS = {
    "Prob099_m2014_q6c", "Prob082_lfsr32", "Prob141_count_clock", "Prob156_review2015_fancytimer",
    "Prob093_ece241_2014_q3", "Prob149_ece241_2013_q4", "Prob062_bugs_mux2",
    "Prob034_dff8", "Prob053_m2014_q4d", "Prob104_mt2015_muxdff", "Prob078_dualedge",
}
# 确保关键环境变量具备默认值
os.environ.setdefault("MODEL_NAME", "gpt-oss-20b")
os.environ.setdefault("LLM_BASE_URL", "http://127.0.0.1:8000/v1")
os.environ.setdefault("TRACK", "rtl")
os.environ.setdefault("FPGA_DEADLINE_S", "360")

def is_baseline_generating() -> bool:
    try:
        out = subprocess.check_output(["ps", "-eo", "cmd"], text=True)
        return any(
            ("baseline.py" in line or "run_baseline.sh" in line or "run_batch_baseline" in line)
            and "auto_agent_pipeline" not in line
            and "watch_and_grade" not in line
            and "grep" not in line
            for line in out.splitlines()
        )
    except Exception:
        return False


def get_tasks(tasks_dir: Path) -> list[Path]:
    all_tasks = sorted([
        d for d in tasks_dir.iterdir()
        if d.is_dir() and ((d / "task.json").is_file() or (d / "prompt.txt").is_file())
    ])
    return [d for d in all_tasks if d.name not in EXCLUDED_TASKS]


GEN_ERROR: Exception | None = None


def run_agent_generator(tasks: list[Path], output_dir: Path, agent_script: Path) -> None:
    global GEN_ERROR
    output_dir.mkdir(parents=True, exist_ok=True)
    total = len(tasks)
    log_all = output_dir / "generation.log"

    try:
        agent_script.chmod(0o755)
    except Exception:
        pass

    cmd_prefix = ["bash", str(agent_script)] if str(agent_script).endswith(".sh") else [str(agent_script)]

    try:
        fail_streak = 0
        with open(log_all, "a", encoding="utf-8") as main_log:
            for idx, task_dir in enumerate(tasks, start=1):
                task_id = task_dir.name
                task_out = output_dir / task_id
                task_out.mkdir(parents=True, exist_ok=True)
                sol_file = task_out / "solution.v"

                if sol_file.is_file() and sol_file.stat().st_size > 0:
                    continue

                t0 = time.time()
                task_log = task_out / "run.log"
                with open(task_log, "w", encoding="utf-8") as lf:
                    proc = subprocess.run(
                        [*cmd_prefix, str(task_dir), str(task_out)],
                        cwd=str(REPO_ROOT),
                        stdout=lf,
                        stderr=subprocess.STDOUT,
                    )
                elapsed = round(time.time() - t0, 1)
                has_sol = sol_file.is_file() and sol_file.stat().st_size > 0
                size = sol_file.stat().st_size if has_sol else 0
                main_log.write(f"[{idx}/{total}] {task_id} rc={proc.returncode} size={size} elapsed={elapsed}s\n")
                main_log.flush()

                if not has_sol:
                    fail_streak += 1
                    err_msg = ""
                    trace_f = task_out / "trace.jsonl"
                    if trace_f.is_file():
                        try:
                            for line in trace_f.read_text(encoding="utf-8").splitlines():
                                d = json.loads(line)
                                if d.get("tool") == "agent_error" or d.get("error"):
                                    err_msg = f"{d.get('error')}: {d.get('excerpt', '')[:120]}"
                        except Exception:
                            pass
                    if not err_msg and task_log.is_file():
                        err_msg = task_log.read_text(encoding="utf-8", errors="replace").strip()[:120]

                    if fail_streak == 1:
                        print(f"\n[!] ⚠️ 题目 {task_id} 未产出有效 solution.v (rc={proc.returncode}, 耗时 {elapsed}s) 诊断: {err_msg or '无具体报错'}", flush=True)
                    elif fail_streak == 3:
                        print(f"\n[!] ❌ 连续检测到 {fail_streak} 道题生成失败！常见原因：", flush=True)
                        print(f"      1. LLM 推理服务未启动 (curl http://127.0.0.1:8000/v1/models)", flush=True)
                        print(f"      2. MODEL_NAME 模型名与服务端不一致", flush=True)
                        print(f"      3. Vivado 工具链或 EDA_TMP 路径未配置", flush=True)
                        print(f"      详情请查看: {task_out}/trace.jsonl", flush=True)
                else:
                    fail_streak = 0
    except Exception as exc:
        GEN_ERROR = exc
        print(f"\n[!] ❌ Agent 生成线程异常退出: {exc}", flush=True)
        import traceback
        traceback.print_exc()


def run_pipeline(tasks_dir: Path, output_dir: Path, workers: int = 8) -> None:
    print(f"\n{'='*75}")
    print(f" 🚀 自动化 Agent 无缝接力流水线 (Auto Agent Pipeline)")
    print(f" 工作根目录: {REPO_ROOT}")
    print(f" 目标题集:   {tasks_dir} (排除11道缺陷题)")
    print(f" 输出目录:   {output_dir}")
    print(f" 评测并发:   {workers} Workers")
    print(f"{'='*75}\n")

    # 1. 监听正在运行的 Baseline 生成进程
    if is_baseline_generating():
        print("[*] 检测到 Baseline 生成进程正在运行中，已进入静默监听...")
        base_out = REPO_ROOT / "runs" / "baseline_all"
        while is_baseline_generating():
            count = len(list(base_out.glob("*/solution.v"))) if base_out.is_dir() else 0
            print(f"\r[*] [等待 Baseline 生成结束] 当前进度: [{count}/145] ... ", end="", flush=True)
            time.sleep(10)
        print("\n[*] 🎉 [完成] Baseline 生成已全部结束！立即无缝切换至 Agent 流水线。")
    else:
        print("[*] 未检测到正在运行的 Baseline 生成进程，立即进入 Agent 流水线。")

    time.sleep(2)

    # 2. 准备题集与启动 Agent 生成
    tasks = get_tasks(tasks_dir)
    total_expected = len(tasks)
    task_map = {t.name: t for t in tasks}

    agent_script = REPO_ROOT / "run.sh"
    if not agent_script.is_file():
        raise FileNotFoundError(f"找不到 run.sh: {agent_script}")
    try:
        agent_script.chmod(0o755)
    except Exception:
        pass

    print(f"\n[*] 启动 Agent 生成子进程 (全量 {total_expected} 题)...")
    import threading
    gen_thread = threading.Thread(
        target=run_agent_generator,
        args=(tasks, output_dir, agent_script),
        daemon=True,
    )
    gen_thread.start()

    # 3. 同步启动实时流水线判级监听器
    print(f"[*] 同步启动 Agent 实时评级监听器 ({workers} 线程并发跑 Vivado)...")
    print(f"{'序号':<10} {'题目 ID':<30} {'等级':<4} {'阶段(CMS)':<9} {'得分':<6} {'耗时':<6} {'判定详情'}")
    print("-" * 75)

    grading_dir = output_dir / "grading"
    logs_dir = grading_dir / "logs"
    results_dir = grading_dir / "results"
    logs_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    submitted_tasks = set()
    graded_tasks = set()
    evaluated_records = []
    level_counts = Counter()
    total_coeff = 0.0
    valid_count = 0
    excluded_count = 0
    last_act = time.time()

    futures = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while True:
            # 扫描已生成完毕的 solution.v
            for task_dir in tasks:
                tid = task_dir.name
                if tid in submitted_tasks:
                    continue
                sol = output_dir / tid / "solution.v"
                if sol.is_file() and sol.stat().st_size > 0:
                    submitted_tasks.add(tid)
                    f = executor.submit(judge, str(task_dir), str(sol), str(logs_dir), 180.0)
                    futures[f] = (tid, task_dir)

            # 收集已完成的任务评测
            done = [f for f in futures if f.done()]
            for f in done:
                tid, tdir = futures.pop(f)
                try:
                    res = f.result()
                except Exception as exc:
                    res = {
                        "task_id": tid, "level": 0, "coefficient": 0.0,
                        "stages": {"compile": False, "simulate": False, "synth": False},
                        "tool_error": f"评测异常: {exc}", "elapsed_s": 0.0,
                    }
                graded_tasks.add(tid)
                evaluated_records.append(res)
                last_act = time.time()

                lvl = res.get("level")
                coeff = res.get("coefficient", 0.0)
                tool_err = res.get("tool_error")

                # 保存单题判级 json
                jf = results_dir / f"agent.{tid}.s0.json"
                jf.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

                stages_str = "".join(
                    c if res.get("stages", {}).get(k) else "-"
                    for c, k in (("C", "compile"), ("M", "simulate"), ("S", "synth"))
                )

                detail = ""
                if tool_err:
                    detail = f"\033[33m[{tool_err}]\033[0m"
                    excluded_count += 1
                elif res.get("mismatches") is not None:
                    m = res["mismatches"]
                    s = res.get("samples", 0)
                    detail = f"\033[32m0/{s} 匹配(通过)\033[0m" if m == 0 else f"\033[31m失配={m}/{s}\033[0m"

                lvl_color = "\033[32m" if lvl == 3 else ("\033[36m" if lvl == 2 else "\033[33m")
                lvl_str = f"{lvl_color}L{lvl}\033[0m" if lvl is not None else "\033[31mERR\033[0m"
                print(f"[{len(graded_tasks):3d}/{total_expected}] {tid:<30} {lvl_str:<13} {stages_str:<9} {coeff:4.1f}   {res['elapsed_s']:4.1f}s  {detail}")

                if not tool_err and lvl is not None:
                    level_counts[lvl] += 1
                    total_coeff += coeff
                    valid_count += 1

            # 判断全部结束条件
            if len(graded_tasks) >= total_expected and not futures:
                print(f"\n[*] 全量 {total_expected} 题 Agent 求解与评测已全部达成！")
                break

            if not gen_thread.is_alive() and not futures:
                if GEN_ERROR:
                    print(f"\n[!] ❌ Agent 生成线程异常中止: {GEN_ERROR}")
                    break
                if (time.time() - last_act) >= 45.0:
                    print("\n[*] 生成线程已完成且无新产物，结束流水线。")
                    break

            time.sleep(1.0)

    # 4. 汇总报告落盘
    mean_score = (total_coeff / valid_count) if valid_count > 0 else 0.0
    report = {
        "tasks_total": len(evaluated_records),
        "valid_count": valid_count,
        "excluded_count": excluded_count,
        "level_counts": dict(level_counts),
        "pass_at_1_mean": round(mean_score, 4),
        "capability_score_30": round(mean_score * 30.0, 2),
        "evaluated_records": evaluated_records,
    }
    report_file = grading_dir / "grade_report.json"
    report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[*] Agent 完整报告已归档至: {report_file}")

    # 5. 自动比对 Baseline 与计算增益
    base_rep_file = REPO_ROOT / "runs" / "baseline_all" / "grading" / "grade_report.json"
    if base_rep_file.is_file():
        try:
            b_rep = json.loads(base_rep_file.read_text(encoding="utf-8"))
            b_p1 = b_rep.get("pass_at_1_mean", 0.0)
            a_p1 = mean_score
            gap = 1.0 - b_p1
            gain = (a_p1 - b_p1) / gap if gap > 1e-6 else 0.0
            gain_score = min(40.0, max(0.0, (gain / 0.6) * 40.0))

            print("\n" + "="*75)
            print(" 🎯 官方终局成绩汇总表 (Baseline vs Agent)")
            print("="*75)
            print(f" Baseline Pass@1:        {b_p1:.4f}  (能力项得分: {b_p1*30:.2f} / 30.0)")
            print(f" Agent    Pass@1:        {a_p1:.4f}  (能力项得分: {a_p1*30:.2f} / 30.0)")
            print(f" -------------------------------------------------------------------------")
            print(f" 绝对提升幅度:           {a_p1 - b_p1:+.4f} ({(a_p1 - b_p1)*100:+.2f}%)")
            print(f" 官方归一化增益 g:       {gain:.4f}")
            print(f" 算法增益项得分 (40分制): \033[1;32m{gain_score:.2f} / 40.0\033[0m")
            print(f" 官方总得分 (满分70分):   \033[1;32m{a_p1*30 + gain_score:.2f} / 70.0\033[0m")
            print("="*75 + "\n")
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous Agent Pipeline")
    parser.add_argument("--tasks-dir", type=Path, default=REPO_ROOT / "tasks_veval")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "runs" / "agent_all")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    run_pipeline(args.tasks_dir, args.output_dir, workers=args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
