import json
from pathlib import Path

def analyze():
    base_dir = Path("outputs/baseline")
    agent_dir = Path("outputs/agent")
    
    print("=" * 60)
    print("      FPGA_SocChina_2026 运行成果深度分析报告")
    print("=" * 60)
    
    # 1. Baseline 分析
    base_summary_file = Path("outputs/summary_baseline.json")
    base_problems = []
    base_passed = 0
    base_failed = 0
    base_tokens = 0
    base_elapsed = 0.0
    
    if base_summary_file.exists():
        try:
            with open(base_summary_file, "r", encoding="utf-8") as f:
                base_data = json.load(f)
            # Check structure
            if isinstance(base_data, list):
                base_problems = base_data
            elif isinstance(base_data, dict):
                base_problems = base_data.get("results", []) or list(base_data.values())
        except Exception as e:
            print(f"[!] 读取 summary_baseline.json 失败: {e}")
            
    base_folders = [d for d in base_dir.iterdir() if d.is_dir()] if base_dir.exists() else []
    print(f"\n[1] Baseline (纯大模型直出):")
    print(f"    - 本地输出目录数: {len(base_folders)} 题")
    
    # 检查代码产物
    valid_base_code = 0
    for f in base_folders:
        code_file = f / "top_module.sv"
        if not code_file.exists():
            code_file = f / "solution.v"
        if code_file.exists() and code_file.stat().st_size > 10:
            valid_base_code += 1
    print(f"    - 有效 Verilog 代码生成数: {valid_base_code} / {len(base_folders)}")
    
    # 2. Agent 分析
    agent_folders = [d for d in agent_dir.iterdir() if d.is_dir()] if agent_dir.exists() else []
    print(f"\n[2] Agent (智能体模式):")
    print(f"    - 本地输出目录数: {len(agent_folders)} 题")
    
    valid_agent_code = 0
    contracts_generated = 0
    agent_errors = []
    
    for f in agent_folders:
        code_file = f / "top_module.sv"
        if not code_file.exists():
            code_file = f / "solution.v"
        if code_file.exists() and code_file.stat().st_size > 10:
            valid_agent_code += 1
            
        contract_file = f / "contract.json"
        if contract_file.exists():
            contracts_generated += 1
            
        trace_file = f / "trace.jsonl"
        if trace_file.exists():
            try:
                with open(trace_file, "r", encoding="utf-8") as tf:
                    lines = tf.readlines()
                    for line in lines:
                        if "error" in line.lower():
                            agent_errors.append((f.name, line.strip()))
            except Exception:
                pass
                
    print(f"    - 有效 Verilog 代码生成数: {valid_agent_code} / {len(agent_folders)}")
    print(f"    - 成功提取行为契约数 (Contract): {contracts_generated} / {len(agent_folders)}")
    
    # 3. 对比分析
    base_names = set(d.name for d in base_folders)
    agent_names = set(d.name for d in agent_folders)
    overlap = base_names.intersection(agent_names)
    
    print(f"\n[3] 进度与对比情况:")
    print(f"    - 两者共同完成的题数: {len(overlap)} 题")
    if agent_folders:
        sorted_agent = sorted(agent_folders, key=lambda x: x.name)
        print(f"    - Agent 已完成的第一题: {sorted_agent[0].name}")
        print(f"    - Agent 中断前完成的最后一题: {sorted_agent[-1].name}")
        
    # 采样看一道完成的题目
    if overlap:
        sample_p = list(overlap)[0]
        print(f"\n[4] 样本代码抽检对比 (题目: {sample_p}):")
        b_code = (base_dir / sample_p / "top_module.sv")
        a_code = (agent_dir / sample_p / "top_module.sv")
        if b_code.exists():
            print(f"    - [Baseline] 代码行数: {len(b_code.read_text(encoding='utf-8').splitlines())} 行")
        if a_code.exists():
            print(f"    - [Agent]    代码行数: {len(a_code.read_text(encoding='utf-8').splitlines())} 行")
            
    print("\n" + "=" * 60)

if __name__ == "__main__":
    analyze()
