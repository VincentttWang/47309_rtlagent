import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import urllib.request

# Global environment configurations
os.environ["PATH"] = f"/tools/Xilinx/2026.1/Vivado/bin:{os.environ.get('PATH', '')}"
os.environ["MODEL_NAME"] = os.environ.get("MODEL_NAME", "qwen3.8-27b")
os.environ["LLM_BASE_URL"] = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1")
os.environ["XILINXD_LICENSE_FILE"] = os.environ.get("XILINXD_LICENSE_FILE", "/workspace/Xilinx.lic")

ROOT = Path("/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc")
sys.path.insert(0, str(ROOT / "agent"))

from fpga_agent.agent import run_agent
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.config import resolve_vivado_tools
from fpga_agent.controller import ControllerConfig
from fpga_agent.generation import GenerationConfig
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.llm import OpenAICompatibleClient

# 题库语料与 agent 代码分离：agent 统一取 gptoss 分支，题库仍在 FPGA_SocChina_2026
DATA_ROOT = Path("/workspace/FPGA_SocChina_2026")
CVDP_DIR = DATA_ROOT / "tasks_cvdp"
MANIFEST_FILE = CVDP_DIR / "cvdp_manifest.json"
# 并发数必须等于推理服务槽位数（serve_llamacpp.sh 的 -np），否则请求排队会把单题墙钟拉长数倍
WORKERS = int(os.environ.get("EVAL_WORKERS", "2"))
OUTPUT_DIR = Path(os.environ.get("CVDP_OUTPUT_DIR", str(ROOT / "runs_cvdp_q6")))
LIVE_JSON = OUTPUT_DIR / "cvdp_50_live.json"
FINAL_JSON = OUTPUT_DIR / "cvdp_50_final_report.json"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# 失败题现场保留：L3 以下的题目保留 agent 运行目录与 EDA 现场（dut.sv / 各阶段 stdout+stderr），
# 便于事后归因。此前用 TemporaryDirectory 跑完即删，"为什么回退"永远只能靠猜。
# KEEP_FAILED_DIRS=0 恢复旧行为；KEEP_ALL_DIRS=1 连通过的题也保留。
ARTIFACT_DIR = Path(os.environ.get("CVDP_ARTIFACT_DIR", str(OUTPUT_DIR / "artifacts")))
KEEP_FAILED = os.environ.get("KEEP_FAILED_DIRS", "1") != "0"
KEEP_ALL = os.environ.get("KEEP_ALL_DIRS", "0") == "1"


def _clean(d: Path) -> None:
    shutil.rmtree(d, ignore_errors=True)


# Thread locking for progress persistence
RESULTS_LOCK = threading.Lock()
COMPLETED_RESULTS = {}

def run_vivado_eval(dut_code: str, ref_file: Path, tb_file: Path, dut_top: str, work_dir: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PATH"] = f"/tools/Xilinx/2026.1/Vivado/bin:{env.get('PATH', '')}"
    env["XILINXD_LICENSE_FILE"] = env.get("XILINXD_LICENSE_FILE", "2100@vivado-lic.fpgachina.svc.cluster.local")
    
    dut_file = work_dir / "dut.sv"
    dut_file.write_text(dut_code, encoding="utf-8")

    def _dump(stage: str, cp) -> None:
        """把每个 EDA 阶段的完整 stdout/stderr 落到题目录里，失败时可直接归因。"""
        try:
            (work_dir / f"{stage}.stdout.txt").write_text(cp.stdout or "", encoding="utf-8", errors="replace")
            (work_dir / f"{stage}.stderr.txt").write_text(cp.stderr or "", encoding="utf-8", errors="replace")
        except Exception:
            pass

    # 1. xvlog (L1 syntax)
    cp_xvlog = subprocess.run(
        ["xvlog", "-sv", str(dut_file), str(ref_file), str(tb_file)],
        cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=60
    )
    _dump("1_xvlog", cp_xvlog)
    if cp_xvlog.returncode != 0:
        return {"level": 0, "stage": "xvlog", "error": cp_xvlog.stdout[-300:]}

    # 2. xelab (L1 elaboration)
    cp_xelab = subprocess.run(
        ["xelab", "-top", "tb", "-snapshot", "sim_snap", "-timescale", "1ns/1ps"],
        cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=120
    )
    _dump("2_xelab", cp_xelab)
    if cp_xelab.returncode != 0:
        return {"level": 0, "stage": "xelab", "error": cp_xelab.stdout[-300:]}

    # 3. xsim (L2 simulation)
    cp_xsim = subprocess.run(
        ["xsim", "sim_snap", "-R"],
        cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=120
    )
    _dump("3_xsim", cp_xsim)
    out = cp_xsim.stdout
    sim_passed = "Mismatches: 0 in" in out

    if not sim_passed:
        return {"level": 1, "stage": "xsim", "passed": False, "output": out[-300:]}

    # 4. synth_design (L3 FPGA synthesis on xczu3eg)
    tcl_file = work_dir / "synth.tcl"
    tcl_file.write_text(f"""
read_verilog -sv {dut_file.as_posix()}
synth_design -top {dut_top} -part xczu3eg-sbva484-1-e -mode out_of_context
exit
""", encoding="utf-8")
    cp_synth = subprocess.run(
        ["vivado", "-mode", "batch", "-source", str(tcl_file), "-nojournal", "-nolog"],
        cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=180
    )
    _dump("4_synth", cp_synth)
    synth_passed = "synth_design completed successfully" in cp_synth.stdout or "Finished Synthesize" in cp_synth.stdout

    return {"level": 3 if synth_passed else 2, "stage": "synth" if synth_passed else "xsim", "passed": True}

def call_baseline(prompt: str, dname: str) -> str:
    sys_prompt = f"You are an expert Verilog designer. Reply with a single synthesizable SystemVerilog module named {dname}. Output only code — no prose, no markdown fences."
    payload = {
        "model": os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.0,
        "max_tokens": 6144,
        "reasoning_effort": "low",
    }
    req = urllib.request.Request(
        f"{os.environ.get('LLM_BASE_URL', 'http://127.0.0.1:8000/v1')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        raw = data["choices"][0]["message"]["content"]
    
    m = re.findall(r"```(?:verilog|systemverilog)?(.*?)```", raw, re.DOTALL | re.IGNORECASE)
    if m:
        candidates = [c for c in m if f"module {dname}" in c or "module " in c]
        return (max(candidates, key=len) if candidates else m[0]).strip()
    return raw.strip()

def run_agent_solver(prompt: str, tid: str, top: str, part: str, period_ns: float, tools, kb, client, work_dir: Path | None = None) -> str:
    task = PublicRTLTask(
        task_id=tid,
        prompt=prompt,
        design_top=top
    )
    gen_config = GenerationConfig(
        model=os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        temperature=0.0,
        top_p=0.01,
        max_tokens=6144,
        reasoning_effort="low",
        seed=0
    )
    ctrl_config = ControllerConfig(
        max_rounds=4,
        total_timeout_seconds=600.0,
        part=part,
        clock_period_ns=period_ns
    )
    # work_dir 由调用方指定时（保留现场），不再用 TemporaryDirectory，跑完由调用方决定去留。
    if work_dir is None:
        run_dir = Path(tempfile.mkdtemp())
        ephemeral = True
    else:
        _clean(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        run_dir = work_dir
        ephemeral = False
    try:
        res = run_agent(
            task=task,
            run_dir=run_dir,
            tools=tools,
            client=client,
            generation_config=gen_config,
            controller_config=ctrl_config,
            knowledge_base=kb
        )
        final_file = res.get("final_rtl_file") or (run_dir / "initial_generation" / "candidate.sv")
        return Path(final_file).read_text(encoding="utf-8")
    finally:
        if ephemeral:
            _clean(run_dir)

def evaluate_single_cvdp_task(item: dict, tools, kb, client, total_count: int) -> dict:
    idx = item["index"]
    tid = item["task_id"]
    tdir = CVDP_DIR / tid
    
    prompt = (tdir / "prompt.txt").read_text(encoding="utf-8")
    ref_file = tdir / "ref.sv"
    tb_file = tdir / "tb.sv"
    task_meta = json.loads((tdir / "task.json").read_text(encoding="utf-8"))
    
    top = task_meta.get("top", "TopModule")
    part = task_meta.get("part", "xczu3eg-sbva484-1-e")
    period_ns = float(task_meta.get("period_ns", 5.0))
    category = item.get("category", "general")
    difficulty = item.get("difficulty", "medium")

    t_start = time.time()
    print(f"[*] [Task {idx:02d}/{total_count:02d}] 开始评测: {tid} ({difficulty}) ...", flush=True)

    # 0. 现场目录：失败题保留 agent 运行目录 + EDA 全量日志，供事后归因。
    art = ARTIFACT_DIR / re.sub(r"[^\w.-]", "_", str(tid))

    # 1. Baseline Evaluation
    t0 = time.time()
    try:
        base_code = call_baseline(prompt, top)
        (art / "eda_baseline").mkdir(parents=True, exist_ok=True)
        (art / "eda_baseline" / "baseline_raw.txt").write_text(base_code, encoding="utf-8")
        base_eval = run_vivado_eval(base_code, ref_file, tb_file, top, art / "eda_baseline")
        base_lvl = base_eval["level"]
        base_stage = base_eval.get("stage", "unknown")
    except Exception as e:
        import traceback
        base_lvl = 0
        base_stage = "exception"
        base_eval = {"error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc()[-1500:]}
        print(f"[!] {tid} BASE EXC: {type(e).__name__}: {e}", flush=True)
    base_time = time.time() - t0
    if not KEEP_FAILED or base_stage != "exception":
        _clean(art / "eda_baseline")

    # 2. Agent Evaluation
    t1 = time.time()
    try:
        agent_code = run_agent_solver(prompt, tid, top, part, period_ns, tools, kb, client, art / "agent_run")
        agent_eval = run_vivado_eval(agent_code, ref_file, tb_file, top, art / "eda_agent")
        agent_lvl = agent_eval["level"]
        agent_stage = agent_eval.get("stage", "unknown")
    except Exception as e:
        import traceback
        agent_lvl = 0
        agent_stage = "exception"
        agent_eval = {"error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc()[-1500:]}
        print(f"[!] {tid} AGENT EXC: {type(e).__name__}: {e}", flush=True)
    agent_time = time.time() - t1

    # 3. 决定现场去留：未到 L3 或基线异常时保留
    kept = bool(KEEP_ALL or (KEEP_FAILED and (agent_lvl < 3 or base_stage == "exception")))
    if not kept:
        _clean(art)

    delta = agent_lvl - base_lvl
    mark = "▲ +" if delta > 0 else ("▼ " if delta < 0 else "= ")
    print(f"[+] [Task {idx:02d}/{total_count:02d}] {tid:<42} | Base: L{base_lvl} ({base_stage}) | Agent: L{agent_lvl} ({agent_stage}) | {mark}{delta} (用时: {time.time()-t_start:.1f}s)", flush=True)

    record = {
        "index": idx,
        "task_id": tid,
        "name": item.get("name", tid),
        "category": category,
        "difficulty": difficulty,
        "baseline_level": base_lvl,
        "baseline_stage": base_stage,
        "baseline_time_s": round(base_time, 2),
        "agent_level": agent_lvl,
        "agent_stage": agent_stage,
        "agent_time_s": round(agent_time, 2),
        "delta": delta,
        "base_error": base_eval.get("error"),
        "agent_error": agent_eval.get("error"),
        "artifact_dir": str(art) if kept else None,
    }

    # Save to live results incrementally
    with RESULTS_LOCK:
        COMPLETED_RESULTS[tid] = record
        with open(LIVE_JSON, "w", encoding="utf-8") as f:
            json.dump(COMPLETED_RESULTS, f, indent=2)

    return record

def main():
    print("=" * 80, flush=True)
    print("  🚀 CVDP 50 题权威基准盲测 (Baseline vs Agent) 全流程启动", flush=True)
    print(f"  基础模型:   {os.environ.get('MODEL_NAME', 'qwen3.8-27b')} (本地离线推理服务)")
    print("  评测工具链: AMD Vivado 2026.1 (xvlog, xelab, xsim, synth_design)", flush=True)
    print("  目标器件:   xczu3eg-sbva484-1-e (时钟: 5.0ns, 200MHz)", flush=True)
    print(f"  并发调度:   {WORKERS} Workers 并行流水线（= 服务槽位数 -np）", flush=True)
    print("=" * 80, flush=True)

    with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
        tasks = json.load(f)

    tools = resolve_vivado_tools(Path("/tools/Xilinx/2026.1/Vivado/bin"))
    knowledge = VivadoKnowledgeBase.from_json(ROOT / "knowledge" / "vivado_errors.json")
    # 客户端单次超时必须 >= 控制器总预算，否则控制器永远跑不满自己的预算
    client = OpenAICompatibleClient(base_url=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1"), timeout_seconds=700.0)

    # Resume capability
    if LIVE_JSON.is_file():
        try:
            with open(LIVE_JSON, "r", encoding="utf-8") as f:
                saved = json.load(f)
                valid_saved = {k: v for k, v in saved.items() if v.get("agent_stage") != "exception" and v.get("baseline_stage") != "exception"}
                COMPLETED_RESULTS.update(valid_saved)
                print(f"[*] 发现当前批次已有断点进度，已载入 {len(valid_saved)} 题有效已测结果（已排除 {len(saved)-len(valid_saved)} 题异常记录）。", flush=True)
        except Exception:
            pass

    pending_tasks = [t for t in tasks if t["task_id"] not in COMPLETED_RESULTS]
    print(f"[*] 待评测题目数: {len(pending_tasks)} / {len(tasks)} 题", flush=True)

    t_all_start = time.time()

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as executor:
        futures = {
            executor.submit(evaluate_single_cvdp_task, t, tools, knowledge, client, len(tasks)): t
            for t in pending_tasks
        }
        for future in concurrent.futures.as_completed(futures):
            try:
                future.result()
            except Exception as e:
                task_failed = futures[future]
                print(f"[!] 任务异常: {task_failed.get('task_id')}: {e}", flush=True)

    total_duration = time.time() - t_all_start
    print("\n" + "=" * 80, flush=True)
    print(f"  🏁 CVDP 全部 50 题评测完成！总耗时: {total_duration/60:.2f} 分钟", flush=True)
    print("=" * 80, flush=True)

    sorted_results = sorted(COMPLETED_RESULTS.values(), key=lambda x: x["index"])

    coeff = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}
    base_scores = [coeff[r["baseline_level"]] for r in sorted_results]
    agent_scores = [coeff[r["agent_level"]] for r in sorted_results]

    base_mean = sum(base_scores) / len(sorted_results)
    agent_mean = sum(agent_scores) / len(sorted_results)

    if base_mean < 1.0:
        g = max(0.0, (agent_mean - base_mean) / (1.0 - base_mean))
    else:
        g = 1.0

    score_cap = 30.0 * agent_mean
    score_gain = 40.0 * min(g / 0.6, 1.0)
    score_total = score_cap + score_gain

    base_pass_l3 = sum(1 for r in sorted_results if r["baseline_level"] == 3)
    agent_pass_l3 = sum(1 for r in sorted_results if r["agent_level"] == 3)

    summary = {
        "total_tasks": len(sorted_results),
        "baseline_pass_l3": base_pass_l3,
        "baseline_pass_at_1": round(base_pass_l3 / len(sorted_results), 4),
        "baseline_mean_coefficient": round(base_mean, 4),
        "agent_pass_l3": agent_pass_l3,
        "agent_pass_at_1": round(agent_pass_l3 / len(sorted_results), 4),
        "agent_mean_coefficient": round(agent_mean, 4),
        "relative_gain_g": round(g, 4),
        "score_capability_30": round(score_cap, 2),
        "score_gain_40": round(score_gain, 2),
        "projected_total_70": round(score_total, 2),
        "improved_count": sum(1 for r in sorted_results if r["delta"] > 0),
        "regressed_count": sum(1 for r in sorted_results if r["delta"] < 0),
        "neutral_count": sum(1 for r in sorted_results if r["delta"] == 0),
        "total_duration_minutes": round(total_duration / 60, 2),
    }

    final_report = {
        "benchmark": "CVDP_50_Blind_Test",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        "summary": summary,
        "tasks": sorted_results
    }

    with open(FINAL_JSON, "w", encoding="utf-8") as f:
        json.dump(final_report, f, indent=2)

    print(f"\n[+] 最终评估报告已保存至: {FINAL_JSON}")
    print("\n" + "=" * 60)
    print("            CVDP 50 题盲测最终赛果统计            ")
    print("=" * 60)
    print(f"  题目总数:             {summary['total_tasks']} 题")
    print(f"  Baseline 严格通过率:  {summary['baseline_pass_l3']} / 50 ({summary['baseline_pass_at_1']:.1%})")
    print(f"  Agent 严格通过率:     {summary['agent_pass_l3']} / 50 ({summary['agent_pass_at_1']:.1%})")
    print(f"  正向提升题目 (▲):     {summary['improved_count']} 题")
    print(f"  负向退化题目 (▼):     {summary['regressed_count']} 题")
    print(f"  相对增益率 g:         {summary['relative_gain_g']:.2%}")
    print(f"  --------------------------------------------------")
    print(f"  能力分 (满分30):      {summary['score_capability_30']:.2f}")
    print(f"  增益分 (满分40):      {summary['score_gain_40']:.2f}")
    print(f"  总投射分 (满分70):    {summary['projected_total_70']:.2f}")
    print("=" * 60)

if __name__ == "__main__":
    main()
