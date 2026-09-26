import argparse
import concurrent.futures
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

# Add project root to sys.path
AGENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENT_ROOT))

from agent.config import RunConfig
from agent.pipeline import Problem
from agent.verify import verify, VerifyResult

def evaluate_batch(mode: str = "baseline", limit: int = 0, skip_synth: bool = False, workers: int = 1):
    run_cfg = RunConfig()
    dataset_dir = Path(run_cfg.dataset_dir)
    vivado_bin = run_cfg.vivado_bin_dir
    
    target_dir = Path("outputs") / mode
    if not target_dir.exists():
        print(f"[错误] 目标目录不存在: {target_dir}")
        return
        
    problem_folders = sorted([d for d in target_dir.iterdir() if d.is_dir()])
    if limit > 0:
        problem_folders = problem_folders[:limit]
        
    total = len(problem_folders)
    checkpoint_file = Path("outputs") / f"checkpoint_{mode}.json"
    
    # 读取已有的 checkpoint 缓存
    checkpoint_data = {}
    if checkpoint_file.exists():
        try:
            with open(checkpoint_file, "r", encoding="utf-8") as f:
                checkpoint_data = json.load(f)
            print(f"[*] 检测到断点缓存，已完成 {len(checkpoint_data)} 题，将自动跳过已评测项。")
        except Exception as e:
            print(f"[!] 读取断点缓存失败，将重新评测: {e}")
            checkpoint_data = {}

    print("=" * 75)
    print(f"[*] 启动高可靠断点离线 Vivado 评测 | 模式: {mode} | 总计: {total} 题")
    print(f"[*] Vivado 工具链路径: {vivado_bin}")
    print(f"[*] 综合检查开关: {'开启 (synth_design 真实芯片综合)' if not skip_synth else '关闭 (仅编译+仿真)'}")
    print(f"[*] 并行调度线程数: {workers} Worker(s)")
    print("=" * 75)
    
    results = dict(checkpoint_data)
    lock = threading.Lock()
    start_time = time.time()
    
    def eval_one(item):
        idx, folder = item
        prob_name = folder.name
        
        # 1. 检查是否已经在断点缓存中
        with lock:
            if prob_name in results and results[prob_name].get("stage") is not None:
                r = results[prob_name]
                stage = r.get("stage", "none")
                print(f"[{idx:>3}/{total}] {prob_name:<28} -> [已缓存] 阶段: {stage:<6}")
                return
            
        code_file = folder / "top_module.sv"
        if not code_file.exists():
            code_file = folder / "solution.v"
            
        if not code_file.exists() or code_file.stat().st_size < 10:
            with lock:
                print(f"[{idx:>3}/{total}] {prob_name:<28} -> 缺少或无效代码文件 (跳过)")
                results[prob_name] = {
                    "problem": prob_name,
                    "stage": "missing_code",
                    "compiled": False,
                    "simulated": False,
                    "synth": False,
                    "mismatches": -1,
                    "log": "缺少或无效代码文件"
                }
                with open(checkpoint_file, "w", encoding="utf-8") as f:
                    json.dump(results, f, indent=2, ensure_ascii=False)
            return
            
        try:
            problem = Problem.from_dataset(dataset_dir, prob_name)
            if not (problem.test_path and problem.ref_path):
                with lock:
                    print(f"[{idx:>3}/{total}] {prob_name:<28} -> 缺少测试基准文件 (跳过)")
                    results[prob_name] = {
                        "problem": prob_name,
                        "stage": "missing_tb",
                        "compiled": False,
                        "simulated": False,
                        "synth": False,
                        "mismatches": -1,
                        "log": "缺少测试基准文件"
                    }
                    with open(checkpoint_file, "w", encoding="utf-8") as f:
                        json.dump(results, f, indent=2, ensure_ascii=False)
                return
                
            t0 = time.time()
            v = verify(
                problem.test_path,
                problem.ref_path,
                code_file.resolve(),
                backend="vivado",
                vivado_bin_dir=vivado_bin or None,
                prompt=problem.prompt,
            )
            elapsed = time.time() - t0
            stage = v.stage
            
            with lock:
                results[prob_name] = {
                    "problem": prob_name,
                    "stage": stage,
                    "compiled": v.compiled,
                    "simulated": v.simulated,
                    "synth": v.synth,
                    "mismatches": v.mismatches,
                    "samples": v.samples,
                    "elapsed_sec": round(elapsed, 2)
                }
                # 实时保存 checkpoint
                with open(checkpoint_file, "w", encoding="utf-8") as f:
                    json.dump(results, f, indent=2, ensure_ascii=False)
                    
                print(f"[{idx:>3}/{total}] {prob_name:<28} -> 阶段: {stage:<6} (编译:{v.compiled}, 仿真:{v.simulated}, 综合:{v.synth}) 耗时:{elapsed:.1f}s")
            
        except Exception as e:
            with lock:
                print(f"[{idx:>3}/{total}] {prob_name:<28} -> 评测异常: {e}")
                results[prob_name] = {
                    "problem": prob_name,
                    "stage": "error",
                    "compiled": False,
                    "simulated": False,
                    "synth": False,
                    "mismatches": -1,
                    "log": str(e)
                }
                with open(checkpoint_file, "w", encoding="utf-8") as f:
                    json.dump(results, f, indent=2, ensure_ascii=False)
                
    items = list(enumerate(problem_folders, 1))
    if workers > 1:
        print(f"[*] 启动线程池并行调度 (Worker = {workers})...")
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            list(executor.map(eval_one, items))
    else:
        for item in items:
            eval_one(item)
                
    # 最终汇总统计
    total_eval = len(results)
    compiled_cnt = sum(1 for r in results.values() if r.get("compiled"))
    sim_cnt = sum(1 for r in results.values() if r.get("simulated"))
    pass_cnt = sum(1 for r in results.values() if r.get("stage") == "pass")
    
    print("\n" + "=" * 75)
    print(f"[*] 离线批量评测全部完成 [{mode} 模式]:")
    print(f"    - 总计评测题目: {total_eval}")
    if total_eval > 0:
        print(f"    - 可编译通过 (Compiled):    {compiled_cnt} / {total_eval} ({compiled_cnt/total_eval*100:.1f}%)")
        print(f"    - 仿真零失配 (Simulated):   {sim_cnt} / {total_eval} ({sim_cnt/total_eval*100:.1f}%)")
        print(f"    - 真实综合通过 (PASS@1):    {pass_cnt} / {total_eval} ({pass_cnt/total_eval*100:.1f}%)")
    print(f"    - 总耗时: {round(time.time() - start_time, 1)} 秒")
    print("=" * 75)
    
    report_file = Path("outputs") / f"eval_report_{mode}.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump({
            "mode": mode,
            "total_evaluated": total_eval,
            "compiled": compiled_cnt,
            "simulated": sim_cnt,
            "passed": pass_cnt,
            "compile_rate": round(compiled_cnt / total_eval * 100, 2) if total_eval > 0 else 0,
            "sim_rate": round(sim_cnt / total_eval * 100, 2) if total_eval > 0 else 0,
            "pass_rate": round(pass_cnt / total_eval * 100, 2) if total_eval > 0 else 0,
            "results": list(results.values())
        }, f, indent=2, ensure_ascii=False)
    print(f"[*] 正式评测报告已沉淀至: {report_file}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="高可靠断点离线 Vivado 批量评测工具")
    parser.add_argument("--mode", choices=["baseline", "agent"], default="baseline", help="评测模式")
    parser.add_argument("--limit", type=int, default=0, help="评测题数 (默认0为全部)")
    parser.add_argument("--workers", type=int, default=1, help="并行线程数 (推荐 2-4)")
    parser.add_argument("--skip-synth", action="store_true", help="跳过综合阶段，仅做编译与仿真")
    args = parser.parse_args()
    
    evaluate_batch(mode=args.mode, limit=args.limit, skip_synth=args.skip_synth, workers=args.workers)

