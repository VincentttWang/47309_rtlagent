# FPGA_SocChina_2026

<div align="center">

### 2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD）
**赛题 3.1 RTL 本地智能体设计赛道（RTL Track）**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![SystemVerilog](https://img.shields.io/badge/Standard-IEEE%201800%20(SystemVerilog)-00599C.svg)](https://standards.ieee.org/)
[![AMD ROCm](https://img.shields.io/badge/Platform-AMD%20ROCm%20(32GB%20GPU)-ED1C24.svg?logo=amd&logoColor=white)](https://developer.amd.com.cn/radeon/)
[![Vivado 2026.1](https://img.shields.io/badge/EDA-Xilinx%20Vivado%202026.1-FF6B00.svg)](https://www.xilinx.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

</div>

---

## 📖 项目简介

**FPGA_SocChina_2026** 是一套面向 **硬件描述语言（RTL）自动生成、仿真验证与逻辑综合** 的全自主端到端智能体系统，专为 **2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD 赛题 3.1 RTL Track）** 设计与实现。

针对大语言模型在硬件描述语言（HDL）中普遍存在的**语法混淆、时序幻觉（如异步/同步复位先验偏差）、锁存器误推断**等痛点，本项目创新性地引入了 **“自然语言预解析 → 硬件契约提取与守卫审计 → 现代 SystemVerilog 生成 → 工业级 EDA 实时编译/仿真/综合闭环 → 错误引导自适应修复 (Self-Repair)”** 的全链路架构，在 Verilog-Eval 等 156 道标准赛题集上实现了高精度、高可综合率的 RTL 自动化产出。

---

## 🌟 核心技术亮点

```mermaid
flowchart TD
    Prompt["自然语言功能规格<br/>(Spec / Prompt)"] --> Contract["1. 硬件契约推导与守卫审计<br/>(understand.contract)"]
    Contract --> LLM["2. 结构化代码生成<br/>(Qwen2.5-Coder-32B AWQ)"]
    LLM --> SV["3. 现代 SystemVerilog RTL<br/>(always_ff / logic / TopModule)"]
    
    subgraph EDA ["4. 工业级 EDA 评测与反馈闭环 (Vivado 2026.1)"]
        L1["Level 1: 语法编译 & 细化<br/>(xvlog --sv + xelab)"]
        L2["Level 2: 逐拍时钟仿真比对<br/>(xsim 官方测试台 0 失配)"]
        L3["Level 3: 目标器件逻辑综合<br/>(synth_design xczu3eg, 5ns时钟)"]
        L1 -->|PASS| L2 -->|PASS| L3
    end
    
    SV --> L1
    L1 -.->|编译报错| Repair["5. 自动自修复引擎 (Self-Repair Loop)"]
    L2 -.->|失配反例| Repair
    L3 -.->|时序/综合告警| Repair
    Repair -->|注入诊断上下文| LLM
    L3 -->|全部通过| Success(["🏆 阶段达成: PASS (满分通过)"])

    style Prompt fill:#e1f5fe,stroke:#03a9f4
    style Contract fill:#e8f5e9,stroke:#4caf50
    style LLM fill:#ede7f6,stroke:#673ab7
    style EDA fill:#fff3e0,stroke:#ff9800
    style Success fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
```

### 1. 严格时序契约锁定（Contract Extraction）
* **压制模型幻觉**：开源大模型因预训练语料偏差，极其容易在遇到同步复位时习惯性写出课本式的 `always @(posedge clk or posedge reset)`（异步复位）。
* **契约审计机制**：Agent 在生成代码前，第一阶段先执行确定性推导与时序规则提取（明确约束 `reset_type == synchronous` 与时钟边沿），在代码生成时强行施加守卫约束，生成规范的现代 **IEEE 1800 SystemVerilog (`always_ff` + `logic`)** 代码，彻底解决仿真失配问题。

### 2. 官方标准三级 EDA 严格闭环验证
* **Level 1（可编译）**：调用 `xvlog --sv` 语法分析与 `xelab` 设计细化，确保语法 0 错误；
* **Level 2（逐拍仿真匹配）**：调用 `xsim` 与官方 Golden Model 在测试台上逐时钟周期比对，确保输出样本 0 失配（`Mismatches: 0`）；
* **Level 3（逻辑综合与时序收敛）**：针对赛题指定目标芯片 **`xczu3eg-sbva484-1-e`** 执行 Vivado `synth_design`，施加 5ns（200MHz）时钟约束，确保无不期望的 Latch 推断且时序收敛。

### 3. 云端大脑 + 本地验证（两阶段高效解耦架构）
* **云端（AMD Radeon Cloud 32GB 单卡）**：充当专用算力池，基于 ROCm vLLM 托管 `Qwen2.5-Coder-32B-Instruct-AWQ` 模型，通过原生安全的 **SSH 端口隧道**（`ssh -L 8000:localhost:8000`）点对点直连本地；
* **本地（Windows 工程师站）**：
  - **阶段 1（高并发代码生成）**：通过并发脚本 2~3 分钟内完成全量 156 题的代码推演与落盘，随后云端即可关机停止计费；
  - **阶段 2（离线批量综合评测）**：直接调用本地已安装好的 Vivado 2026.1 进行逐拍仿真与真实芯片综合打分，零云端算力消耗，彻底避免 GPU 空转浪费。

### 4. 完整的基线与智能体消融对比体系
* **Baseline 直出**：提供标准大模型纯 Zero-shot 代码生成作为实验对照组；
* **+Agent 增强**：提供形式化契约与现代 SystemVerilog 守卫约束作为实验组；
* **自动化评测报告**：支持离线全自动输出编译通过率、功能仿真（Pass@1）及综合通过率的消融对比分析。

---

## 📁 目录结构说明

```
FPGA_SocChina_2026/
├── run_local_vivado.bat       # 【本地一键脚本】支持自检、单题运行、批量刷题 (带 Vivado 验证)
├── agent/                    # 智能体核心业务目录
│   ├── run.sh                # 官方评测单题入口 (走智能体)
│   ├── run_baseline.sh       # 官方评测单题入口 (基线直出，用于计量算法增益)
│   ├── requirements.txt      # Python 核心依赖清单
│   ├── agent/                # 核心引擎 (pipeline, cli, verify, vivado_verify, llm)
│   ├── understand/           # 契约抽取、语法分析与时序守卫流水线
│   ├── serve/                # 服务接入层 (vllm.sh, serve_api.py, start_all.sh)
│   ├── eval/                 # 契约自评与评分工具
│   └── tools/                # 环境自检与上云打包工具 (check_local_env.py, pack_cloud.py)
├── docs/                     # 完整工程技术规范中心 (见 docs/README.md)
│   ├── README.md             # 规范总索引与速查导航
│   ├── 01_QUICK_START_WORKFLOW.md          # 本地-云端两阶段实操与提速流水线
│   ├── 02_AMD_CLOUD_DEPLOYMENT.md          # AMD 32GB 单卡云端配置与 SSH 隧道
│   ├── 03_MODEL_AND_AGENT_CUSTOMIZATION.md # 模型更换、智能体修改与即时装载指南
│   └── FPGA_Contest_Guide_AMD.pdf          # 官方初选赛题指南规范
└── standard_data/            # 竞赛题集 (Verilog-Eval 156 题，不入库)
```

---

## 🚀 快速上手 (Quick Start)

### 1. 本地环境准备

推荐使用 Conda 管理本地 Python 环境（要求 Python 3.10 或 3.11）：

```bash
# 1. 创建并激活虚拟环境
conda create -n fpga-agent python=3.11 -y
conda activate fpga-agent

# 2. 安装必要运行依赖
cd agent
pip install -r requirements.txt
```

### 2. 环境自检与连通性验证

项目提供了自动化自检脚本，自动检查本地 Vivado 工具链（`xvlog`, `xelab`, `xsim`, `vivado`）及网络连通性：

```cmd
run_local_vivado.bat --check
```

输出 `[√] 本地 Vivado 工具链完备！支持一键实时编译、仿真和综合` 即表示环境就绪。

### 3. 配置模型端点 (`agent/.env`)

在 `agent/.env` 中配置大模型连接信息（通过 SSH 隧道直连云端 AMD 32GB/48GB GPU）：

```ini
# 连接通过 SSH 本地端口转发映射的云端 vLLM 服务
LLM_BASE_URL=http://127.0.0.1:8000/v1
LLM_API_KEY=none
LLM_MODEL=/workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ
LLM_DISABLE_PROXY=1

# 本地 Vivado 2026.1 验证后端 (已自动配置)
VERIFY_BACKEND=vivado
VIVADO_BIN_DIR=D:/Application/Xilinx/2026.1/Vivado/bin
```

---

## 💻 两阶段极速开发与全量评测

### 阶段一：云端极速高并发批量生成（2~3 分钟搞定 156 题）
在本地终端中运行一键脚本（自动 8 路并发榨干 GPU 算力）：
```powershell
# 1. 一键全量并发生成 Baseline（纯大模型直出对照组）
.\generate_baseline.ps1

# 2. 一键全量并发生成 +Agent 模式（形式化契约实验组）
.\generate_agent.ps1
```
> **省钱提示**：生成完毕后，所有 Verilog 源码已妥善保存在本地 `agent/outputs/`，此时可直接在 AMD 控制台停止/删除云端实例，后续不再消耗一分钱算力！

### 阶段二：本地离线 Vivado 自动化仿真与综合打分
完全脱离网络和云端，在本地电脑上让 Vivado 2026.1 自动批量执行 `xvlog`、`xsim` 逐拍仿真与 `synth_design` 芯片综合：
```powershell
# 1. 离线评测全量 Baseline 产物 (单线程模式)
.\evaluate_all.ps1 -Mode baseline

# 2. 离线评测全量 Agent 产物 (支持多线程并发加速，如 4 线程)
.\evaluate_all.ps1 -Mode agent -Workers 4
```
评测引擎支持**独立沙盒并发、实时落盘与断点续跑**，完成后自动在 `outputs/` 下生成结构化指标 JSON 及科研消融对比分析报告！


### 附：单题快速调试与自修复开发
```powershell
.\run_local_vivado.ps1 Prob001_zero
```
终端将实时输出求解日志与分级验证状态：
```text
20:06:27 INFO    HTTP Request: POST http://127.0.0.1:8000/v1/chat/completions "HTTP/1.1 200 OK"
20:06:27 INFO    [code] tokens=1355 耗时=4.43s
20:09:02 INFO    [Prob001_zero] 完成 阶段=pass (L1编译通过 + L2波形0失配 + L3综合成功)
[agent] Prob001_zero -> agent\outputs\agent\Prob001_zero\top_module.sv  阶段=pass
```


### 2. 批量刷题与通过率统计
```cmd
# 跑前 5 题快速验证
run_local_vivado.bat --limit 5

# 跑全量 156 题集并生成评估报告
run_local_vivado.bat --all
```
运行完毕后，汇总报表将输出至 `agent/outputs/summary_agent.json`。

---

## 📚 团队工程文档导航 (Documentation Hub)

请查阅 `docs/` 目录下的 3 份核心技术规范手册：
1. **[01. 本地-云端两阶段实操与提速流水线](docs/01_QUICK_START_WORKFLOW.md)**：包含并发生成、SSH 隧道打通、关机省钱与 Vivado 4 进程并发综合；
2. **[02. AMD 云端 32GB 单卡部署手册](docs/02_AMD_CLOUD_DEPLOYMENT.md)**：包含 ROCm vLLM 32B 推理部署、ModelScope 国内极速下载、显存精算与 PVC 存储挂载；
3. **[03. 模型更换与智能体定制指南](docs/03_MODEL_AND_AGENT_CUSTOMIZATION.md)**：专为算法调优打造，包含更换不同模型（14B/DeepSeek/Ollama）、修改契约规则与即改即生效机制。

---

## 📜 来源声明与鸣谢 (Provenance & Credits)

- **数据集**：基于开源硬件评测基准 [Verilog-Eval](https://github.com/NVlabs/verilog-eval)（Pinckney et al., 2024）；
- **官方参考**：规范严格遵循 2026 全国大学生嵌入式芯片与系统设计竞赛 FPGA 赛道（AMD）官方 RTL Track 参考工程 `rtlagent2026`；
- **致谢**：感谢开源社区、队友及导师在 Vivado 自动化验证、启发式修复与大模型量化部署方向的宝贵探索与支持。

---

<div align="center">
<b>FPGA_SocChina_2026 · 助力自动化芯片设计与敏捷 EDA 验证</b>
</div>
