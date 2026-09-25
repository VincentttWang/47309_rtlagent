"""本地开发与校验环境一键体检工具。

检测项：
1. Python 依赖包（openai, dotenv, tenacity）
2. 配置文件 .env 与大模型服务连通性
3. 本地 Vivado 2026.1 工具链（xvlog, xelab, xsim, vivado）
4. 本地题集数据集是否存在
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

# 将 agent 目录加入 sys.path
AGENT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = AGENT_ROOT.parent
sys.path.insert(0, str(AGENT_ROOT))

def print_header(title: str):
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}")

def check_python_packages() -> bool:
    print_header("1. Python 运行环境与依赖检查")
    print(f"[*] 当前 Python: {sys.executable} (v{sys.version.split()[0]})")
    
    required = {
        "openai": "大模型 API 通信库",
        "dotenv": "环境变量配置读取",
        "tenacity": "网络重试机制",
    }
    all_ok = True
    for pkg, desc in required.items():
        try:
            if pkg == "dotenv":
                import dotenv
            else:
                __import__(pkg)
            print(f"  [√] {pkg:<12} : 已安装 ({desc})")
        except ImportError:
            print(f"  [X] {pkg:<12} : 未安装 ({desc}) -> 请运行 pip install {pkg}")
            all_ok = False
    return all_ok

def check_env_config() -> dict:
    print_header("2. 配置文件 (.env) 与大模型端点检查")
    env_file = AGENT_ROOT / ".env"
    if not env_file.exists():
        print(f"  [!] 未找到 {env_file}，从 .env.example 复制...")
        example = AGENT_ROOT / ".env.example"
        if example.exists():
            import shutil
            shutil.copy(example, env_file)
            print(f"  [√] 已自动创建 .env 模板")
        else:
            print(f"  [X] 缺少 .env.example")

    from dotenv import dotenv_values
    cfg = dotenv_values(env_file)
    
    base_url = cfg.get("LLM_BASE_URL", "")
    model = cfg.get("LLM_MODEL", "")
    api_key = cfg.get("LLM_API_KEY", "")
    backend = cfg.get("VERIFY_BACKEND", "vivado")
    vivado_dir = cfg.get("VIVADO_BIN_DIR", "")
    
    print(f"  [-] LLM_BASE_URL   : {base_url or '(未配置)'}")
    print(f"  [-] LLM_MODEL      : {model or '(未配置)'}")
    print(f"  [-] VERIFY_BACKEND : {backend}")
    print(f"  [-] VIVADO_BIN_DIR : {vivado_dir or '(未配置)'}")
    
    # 测试网络连通性
    if base_url:
        print(f"\n  [*] 正在测试端点连通性: {base_url} ...")
        try:
            import urllib.request
            t0 = time.time()
            # 尝试访问 models 接口或根路径
            test_url = base_url.rstrip("/") + "/models"
            req = urllib.request.Request(
                test_url,
                headers={"Authorization": f"Bearer {api_key}" if api_key else ""},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                elapsed = (time.time() - t0) * 1000
                print(f"  [√] 端点通信正常！HTTP {resp.status}，延迟 {elapsed:.1f}ms")
        except Exception as exc:
            print(f"  [!] 端点探测提示: {exc}")
            print(f"      (提示：如果是云端隧道，请确认云端 rc-tunnel 已开启；如果是 DeepSeek，可直接测试)")
    return cfg

def check_vivado(cfg: dict) -> bool:
    print_header("3. 本地 Vivado EDA 工具链检查 (L1编译 + L2仿真 + L3综合)")
    bin_dir = cfg.get("VIVADO_BIN_DIR") or "D:/Application/Xilinx/2026.1/Vivado/bin"
    bin_path = Path(bin_dir)
    
    tools = ["xvlog", "xelab", "xsim", "vivado"]
    descriptions = {
        "xvlog": "Verilog/SystemVerilog 语法解析器 (L1 编译)",
        "xelab": "设计细化与仿真器构建器 (L1 编译)",
        "xsim": "时钟逐拍仿真比对器 (L2 仿真)",
        "vivado": "逻辑综合与资源评估引擎 (L3 综合)",
    }
    
    all_ok = True
    found_paths = {}
    for name in tools:
        # Windows 上优先找 .bat
        bat = bin_path / f"{name}.bat"
        exe = bin_path / f"{name}.exe"
        cmd = bin_path / name
        path = None
        if bat.exists():
            path = bat
        elif exe.exists():
            path = exe
        elif cmd.exists():
            path = cmd
        else:
            w = shutil.which(name)
            if w:
                path = Path(w)
                
        if path:
            found_paths[name] = str(path)
            print(f"  [√] {name:<8} : 存在 ({descriptions[name]})")
        else:
            all_ok = False
            print(f"  [X] {name:<8} : 未找到！请检查 {bin_dir}")
            
    if all_ok:
        print(f"\n  [√] 本地 Vivado 工具链完备！支持一键实时编译、仿真和综合。")
    else:
        print(f"\n  [X] 部分工具缺失，请在 .env 中正确配置 VIVADO_BIN_DIR。")
    return all_ok

def check_dataset() -> bool:
    print_header("4. 本地题集数据集检查")
    data_dir = PROJECT_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
    if data_dir.exists():
        prompts = list(data_dir.glob("*_prompt.txt"))
        print(f"  [√] 找到本地赛题数据集: {data_dir}")
        print(f"      题目数量: {len(prompts)} 道")
        return True
    else:
        print(f"  [X] 未找到题集目录: {data_dir}")
        return False

def main():
    print("============================================================")
    print("   FPGA/RTL Agent 本地环境自检工具 (Local Environment Check)")
    print("============================================================")
    
    p_ok = check_python_packages()
    cfg = check_env_config()
    v_ok = check_vivado(cfg)
    d_ok = check_dataset()
    
    print_header("诊断总结")
    if p_ok and v_ok and d_ok:
        print("  >>> 【恭喜】本地运行与 Vivado 实时校验环境已完全就绪！")
        print("  >>> 使用方法：")
        print("      1. 单题测试：python -m agent.cli --problem Prob001_zero --verify --verify-backend vivado")
        print("      2. 批量测试：python -m agent.cli --all --limit 5 --verify --verify-backend vivado")
    else:
        print("  >>> 【提示】请根据上方提示修复标记为 [X] 的项目。")
    print("=" * 60 + "\n")

if __name__ == "__main__":
    main()
