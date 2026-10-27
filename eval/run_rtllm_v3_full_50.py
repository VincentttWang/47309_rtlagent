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

# Global configurations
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
from fpga_agent.spec_interface import declared_module_name
from fpga_agent.generation import GenerationConfig
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.llm import OpenAICompatibleClient

RTLLM_JSON = "/workspace/WYH_FPGA_SocChina/datasets/RTL-BenchMT-4a773170f80b80a216a6ecb6b5948f53684eee22/datasets/rtllm_v2.1.json"
PREV_FINAL_JSON = Path("/workspace/WYH_FPGA_SocChina/runs/rtllm_full_50_final_report.json")
# 并发数必须等于推理服务槽位数（serve_llamacpp.sh 的 -np），否则请求排队会把单题墙钟拉长数倍
WORKERS = int(os.environ.get("EVAL_WORKERS", "2"))
OUTPUT_DIR = Path(os.environ.get("RTLLM_OUTPUT_DIR", "/workspace/WYH_FPGA_SocChina/runs_v3"))
LIVE_JSON = OUTPUT_DIR / "rtllm_v3_full_50_live.json"
FINAL_JSON = OUTPUT_DIR / "rtllm_v3_full_50_final_report.json"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# 失败题现场保留：L3 以下的题目保留 agent 运行目录与 EDA 现场（dut.sv / 各阶段 stdout+stderr），
# 便于事后归因。此前用 TemporaryDirectory 跑完即删，导致"为什么回退"永远只能靠猜。
# KEEP_FAILED_DIRS=0 可恢复旧行为；KEEP_ALL=1 则连通过的题也保留。
ARTIFACT_DIR = Path(os.environ.get("RTLLM_ARTIFACT_DIR", str(OUTPUT_DIR / "artifacts")))
KEEP_FAILED = os.environ.get("KEEP_FAILED_DIRS", "1") != "0"
KEEP_ALL = os.environ.get("KEEP_ALL_DIRS", "0") == "1"


def _clean(d: Path) -> None:
    shutil.rmtree(d, ignore_errors=True)


# Shared thread locks
RESULTS_LOCK = threading.Lock()
COMPLETED_RESULTS = {}

def find_tb_top(tb_code: str) -> str:
    m = re.findall(r"\bmodule\s+([a-zA-Z0-9_]+)", tb_code)
    if m:
        for name in m:
            if "tb" in name.lower() or "test" in name.lower():
                return name
        return m[0]
    return "tb"

def run_vivado_eval(dut_code: str, tb_code: str, dut_top: str, work_dir: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PATH"] = f"/tools/Xilinx/2026.1/Vivado/bin:{env.get('PATH', '')}"
    env["XILINXD_LICENSE_FILE"] = env.get("XILINXD_LICENSE_FILE", "2100@vivado-lic.fpgachina.svc.cluster.local")
    
    dut_file = work_dir / "dut.sv"
    tb_file = work_dir / "tb.sv"
    dut_file.write_text(dut_code, encoding="utf-8")
    tb_file.write_text(tb_code, encoding="utf-8")

    tb_top = find_tb_top(tb_code)

    def _dump(stage: str, cp) -> None:
        """把每个 EDA 阶段的完整 stdout/stderr 落到题目录里，失败时可直接归因。"""
        try:
            (work_dir / f"{stage}.stdout.txt").write_text(cp.stdout or "", encoding="utf-8", errors="replace")
            (work_dir / f"{stage}.stderr.txt").write_text(cp.stderr or "", encoding="utf-8", errors="replace")
        except Exception:
            pass

    # 1. xvlog (L1 syntax)
    cp_xvlog = subprocess.run(
        ["xvlog", "-sv", str(dut_file), str(tb_file)],
        cwd=str(work_dir), env=env, capture_output=True, text=True, timeout=60
    )
    _dump("1_xvlog", cp_xvlog)
    if cp_xvlog.returncode != 0:
        return {"level": 0, "stage": "xvlog", "error": cp_xvlog.stdout[-300:]}

    # 2. xelab (L1 elaboration)
    cp_xelab = subprocess.run(
        ["xelab", "-top", tb_top, "-snapshot", "sim_snap", "-timescale", "1ns/1ps"],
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
    out_lower = out.lower()
    fail_signals = ("your design failed", "final mismatch", "test failed", "fail!", "error!", "mismatch!", "===========error===========")
    pass_signals = ("your design passed", "test passed", "pass!", "all tests passed")

    sim_passed = False
    if not any(s in out_lower for s in fail_signals):
        if any(s in out_lower for s in pass_signals):
            sim_passed = True
        elif re.search(r"error\s*=\s*0\b", out_lower) and "error" in out_lower:
            sim_passed = True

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
    """单次直出基线：一次调用，不做修复、不读诊断。与方案共用同一 generation 配置。"""
    sys_prompt = (
        f"You are an expert Verilog designer. Reply with a single synthesizable "
        f"SystemVerilog module named {dname}. Output only code, no prose, no markdown fences."
    )
    payload = {
        "model": os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": 16384,
        # 与 manifest.generation 一致：基线与方案必须同源
        "reasoning_effort": "low",
    }
    req = urllib.request.Request(
        "http://127.0.0.1:8000/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=700) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data["choices"][0]["message"].get("content") or ""
    fences = re.findall(r"```(?:verilog|systemverilog)?(.*?)```", raw, re.DOTALL | re.IGNORECASE)
    if fences:
        candidates = [c for c in fences if "module " in c]
        return (max(candidates, key=len) if candidates else fences[0]).strip()
    return raw.strip()


def run_agent_solver(prompt: str, dname: str, tools, kb, client, work_dir: Path | None = None) -> str:
    # The dataset identifier is not the specification: some entries ship a
    # directory name whose spelling differs from the module the spec declares
    # and the testbench instantiates. Always let the specification win.
    design_top = declared_module_name(prompt, dname)
    if design_top != dname:
        print(f"[*] design_top from specification: {design_top} (directory: {dname})", flush=True)
    task = PublicRTLTask(
        task_id=dname,
        prompt=prompt,
        design_top=design_top
    )
    gen_config = GenerationConfig(
        model=os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        temperature=0.0,
        top_p=0.01,
        max_tokens=4096,
        seed=0
    )
    ctrl_config = ControllerConfig(
        max_rounds=4,
        total_timeout_seconds=600.0,
        part="xczu3eg-sbva484-1-e",
        clock_period_ns=5.0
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

def evaluate_single_task(task_item: dict, tools, kb, client, total_count: int, baseline_cache: dict) -> dict:
    idx = task_item["index"]
    dname = task_item["design_name"]
    prompt = task_item["design_prompt"]
    tb = task_item["testbench"]
    
    t_start = time.time()
    print(f"[*] [Task {idx+1:02d}/{total_count:02d}] 开始评估: {dname} ...", flush=True)

    # 0. 现场目录：失败题保留 agent 运行目录 + EDA 全量日志，供事后归因。
    art = ARTIFACT_DIR / re.sub(r"[^\w.-]", "_", str(dname))

    # 1. 基线：缓存命中则复用，否则**现场跑**一次直出 + 同一套 EDA 判定。
    # 历史实现把 else 分支写死成 (0, "unknown", 0.0)，等于从未测量基线，
    # 使得 g 的分母恒为 0、增益项长期虚高。这里恢复真实采集。
    if dname in baseline_cache:
        base_lvl = baseline_cache[dname]["baseline_level"]
        base_stage = baseline_cache[dname]["baseline_stage"]
        base_time = baseline_cache[dname].get("baseline_time_s", 0.0)
    else:
        t0 = time.time()
        try:
            base_code = call_baseline(prompt, dname)
            (art / "eda_baseline").mkdir(parents=True, exist_ok=True)
            (art / "eda_baseline" / "baseline_raw.txt").write_text(base_code, encoding="utf-8")
            base_eval = run_vivado_eval(base_code, tb, dname, art / "eda_baseline")
            base_lvl = base_eval["level"]
            base_stage = base_eval.get("stage", "unknown")
        except Exception as e:
            import traceback
            base_lvl, base_stage = 0, "exception"
            print(f"[!] {dname} baseline EXC: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
        base_time = time.time() - t0
        if not KEEP_FAILED or base_stage != "exception":
            _clean(art / "eda_baseline")

    # 2. Agent (Run 3 with Generalized Fixes)
    t1 = time.time()
    try:
        agent_code = run_agent_solver(prompt, dname, tools, kb, client, art / "agent_run")
        agent_eval = run_vivado_eval(agent_code, tb, dname, art / "eda_agent")
        agent_lvl = agent_eval["level"]
        agent_stage = agent_eval.get("stage", "unknown")
    except Exception as e:
        import traceback
        agent_lvl = 0
        agent_stage = "exception"
        agent_eval = {"error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc()[-1500:]}
        print(f"[!] {dname} EXC: {type(e).__name__}: {e}", flush=True)
    agent_time = time.time() - t1

    # 3. 决定现场去留：未到 L3 或基线异常时保留
    kept = bool(KEEP_ALL or (KEEP_FAILED and (agent_lvl < 3 or base_stage == "exception")))
    if not kept:
        _clean(art)

    delta = agent_lvl - base_lvl
    mark = "▲ +" if delta > 0 else ("▼ " if delta < 0 else "= ")
    print(f"[+] [Task {idx+1:02d}/{total_count:02d}] {dname:<22} | Base: L{base_lvl} ({base_stage}) | Agent (V3): L{agent_lvl} ({agent_stage}) | {mark}{delta} (用时: {time.time()-t_start:.1f}s)", flush=True)

    record = {
        "index": idx,
        "task": dname,
        "category": task_item.get("design_id", "").split("_")[0] if "_" in task_item.get("design_id", "") else "Other",
        "baseline_level": base_lvl,
        "baseline_stage": base_stage,
        "baseline_time_s": round(base_time, 2),
        "agent_level": agent_lvl,
        "agent_stage": agent_stage,
        "agent_time_s": round(agent_time, 2),
        "delta": delta,
        "error": agent_eval.get("error"),
        "artifact_dir": str(art) if kept else None,
    }

    # Save to live results
    with RESULTS_LOCK:
        COMPLETED_RESULTS[dname] = record
        with open(LIVE_JSON, "w", encoding="utf-8") as f:
            json.dump(COMPLETED_RESULTS, f, indent=2)

    return record

def main():
    print("=" * 80, flush=True)
    print("  🚀 RTLLM v2.0 全量 50 题盲测 (Run 3: 泛化性修复全量验证) 流水线启动", flush=True)
    model_label = os.environ.get("MODEL_NAME", "qwen3.8-27b")
    print(f"  基础模型:   {model_label} (本地离线 llama.cpp 服务)")
    print("  评测工具链: AMD Vivado 2026.1 (xvlog, xelab, xsim, synth_design)", flush=True)
    print("  目标器件:   xczu3eg-sbva484-1-e (时钟: 5.0ns, 200MHz)", flush=True)
    print(f"  并发调度:   {WORKERS} Workers 并行流水线（= 服务槽位数 -np）", flush=True)
    print("=" * 80, flush=True)

    with open(RTLLM_JSON, "r", encoding="utf-8") as f:
        tasks = json.load(f)

    for i, t in enumerate(tasks):
        t["index"] = i

    # 细则 3.2 要求基线与方案同批次、同配置，因此默认**不复用**历史基线。
    # 历史实现无条件复用上一轮报告的 baseline 字段，而上一轮恰好全是
    # level=0 / stage=unknown / time=0.0（采集故障），导致后续每一轮的 g 都被
    # 除以一个假的 0 基线，增益项长期虚高。只有显式开启且缓存本身有效才复用。
    baseline_cache = {}
    if os.environ.get("RTLLM_REUSE_BASELINE") == "1" and PREV_FINAL_JSON.is_file():
        try:
            with open(PREV_FINAL_JSON, "r", encoding="utf-8") as f:
                prev_data = json.load(f)
            for item in prev_data.get("tasks", []):
                if (item.get("baseline_stage") not in (None, "", "unknown", "exception")
                        and float(item.get("baseline_time_s") or 0) > 0):
                    baseline_cache[item["task"]] = item
            print(f"[*] 复用历史基线 {len(baseline_cache)} 题（仅接受 stage 有效且耗时>0 的记录）", flush=True)
        except Exception as e:
            print(f"[!] 读取 Baseline 缓存失败: {e}", flush=True)
    elif PREV_FINAL_JSON.is_file():
        print("[*] 忽略历史基线（默认同批次重测；确需复用请设 RTLLM_REUSE_BASELINE=1）", flush=True)

    print(f"[*] 成功加载全部 {len(tasks)} 道 RTLLM 题目，正在初始化 EDA 工具链与知识库...", flush=True)
    tools = resolve_vivado_tools(Path("/tools/Xilinx/2026.1/Vivado/bin"))
    knowledge = VivadoKnowledgeBase.from_json(ROOT / "knowledge" / "vivado_errors.json")
    # 客户端单次超时必须 >= 控制器总预算，否则控制器永远跑不满自己的预算
    client = OpenAICompatibleClient(base_url="http://127.0.0.1:8000/v1", timeout_seconds=700.0)

    # Check for existing completed results in runs_v3 to allow resuming
    if LIVE_JSON.is_file():
        try:
            with open(LIVE_JSON, "r", encoding="utf-8") as f:
                saved = json.load(f)
                valid_saved = {k: v for k, v in saved.items() if v.get("agent_stage") != "exception"}
                COMPLETED_RESULTS.update(valid_saved)
                print(f"[*] 发现当前批次已有断点进度，已载入 {len(valid_saved)} 题有效已测结果（已排除 {len(saved)-len(valid_saved)} 题异常记录）。", flush=True)
        except Exception:
            pass

    # 冒烟测试用：RTLLM_TASK_FILTER=accu,multi_16bit 只跑指定题目
    _filter = [n.strip() for n in os.environ.get("RTLLM_TASK_FILTER", "").split(",") if n.strip()]
    if _filter:
        tasks = [t for t in tasks if t["design_name"] in _filter]
        COMPLETED_RESULTS.clear()
    pending_tasks = [t for t in tasks if t["design_name"] not in COMPLETED_RESULTS]
    print(f"[*] 待评测题目数: {len(pending_tasks)} / {len(tasks)} 题", flush=True)

    t_all_start = time.time()

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as executor:
        futures = {
            executor.submit(evaluate_single_task, t, tools, knowledge, client, len(tasks), baseline_cache): t
            for t in pending_tasks
        }
        for future in concurrent.futures.as_completed(futures):
            try:
                future.result()
            except Exception as e:
                task_failed = futures[future]
                print(f"[!] 任务异常: {task_failed.get('design_name')}: {e}", flush=True)

    total_duration = time.time() - t_all_start
    print("\n" + "=" * 80, flush=True)
    print(f"  🏁 RTLLM v2.0 (Run 3) 全部 50 题评测完成！总耗时: {total_duration/60:.2f} 分钟", flush=True)
    print("=" * 80, flush=True)

    # Compile final metrics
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

    # Pass@1 (L3 strictly)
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
        "benchmark": "RTLLM_v2.0_Blind_Test_Run3_Generalized_Fix",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": os.environ.get("MODEL_NAME", "qwen3.8-27b"),
        "summary": summary,
        "tasks": sorted_results
    }

    with open(FINAL_JSON, "w", encoding="utf-8") as f:
        json.dump(final_report, f, indent=2)

    print(f"\n[+] 最终评估报告已保存至: {FINAL_JSON}")
    print("\n" + "=" * 60)
    print("            RTLLM v2.0 (Run 3 泛化性修复) 最终赛果统计            ")
    print("=" * 60)
    print(f"  题目总数:             {summary['total_tasks']} 题")
    print(f"  Baseline 严格通过率:  {summary['baseline_pass_l3']} / {summary['total_tasks']} ({summary['baseline_pass_at_1']:.1%})")
    print(f"  Agent (Run 3) 严格通过率:{summary['agent_pass_l3']} / {summary['total_tasks']} ({summary['agent_pass_at_1']:.1%})")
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
