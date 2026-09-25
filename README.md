# RTL-Agent-2026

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

**RTL-Agent-2026** 是一套面向 **硬件数字电路（RTL）自动生成、仿真验证与逻辑综合** 的全自主端到端智能体系统。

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

### 3. 云端大脑 + 本地验证（双端协同混合架构）
* **云端（AMD Radeon Cloud 32GB 单卡）**：充当专用算力池，基于 ROCm vLLM 托管 `Qwen2.5-Coder-32B-Instruct-AWQ` 模型（显存稳态占用 91.9%，留足安全余量给 KV Cache），通过 `rc-tunnel` 暴露推理接口；
* **本地（Windows 工程师站）**：直接调用本地已安装好的 Vivado 2026.1 进行毫秒级编译与综合，免去了在云端安装 100GB Vivado 引起的爆盘风险与昂贵 GPU 计费，测试结果实时回显。

### 4. 赛事官方协议 100% 对齐
* **离线评测**：单题模式输出符合赛题规范的 `solution.v` 与 `trace.jsonl`（记录每次工具调用的 token 与耗时）；
* **在线评测**：内置 FastAPI 服务，完整实现 `GET /v1/health` 健康检查与 `POST /v1/solve` 自动接题接口。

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
├── docs/                     # 完整工程文档中心 (见 docs/README.md)
│   ├── README.md             # 文档索引与快速指引
│   ├── LOCAL_CLOUD_WORKFLOW.md   # 本地-云端联动一页纸实操手册
│   ├── CLOUD_DEPLOYMENT_MANUAL.md# AMD 云端 32GB 单卡部署与避坑指南
│   └── FPGA_Contest_Guide_AMD.pdf# 官方初选赛题指南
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

在 `agent/.env` 中配置你的大模型地址（支持商业 API 或云端 AMD 实例）：

```ini
# 方式 A：连接 AMD Radeon Cloud 云端 32B 模型 (通过 rc-tunnel)
LLM_BASE_URL=https://xxxx.radeoncloud.com/v1
LLM_API_KEY=EMPTY
LLM_MODEL=/workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ

# 方式 B：连接 DeepSeek / SiliconFlow 等商业端点
# LLM_BASE_URL=https://api.deepseek.com
# LLM_API_KEY=sk-xxxxxx
# LLM_MODEL=deepseek-chat

# 本地 Vivado 验证后端 (已自动配置)
VERIFY_BACKEND=vivado
VIVADO_BIN_DIR=D:/Application/Xilinx/2026.1/Vivado/bin
```

---

## 💻 运行与日常评测

### 1. 单题测试（实时编译 + 仿真 + 综合 + 2 轮自修复）
```cmd
run_local_vivado.bat Prob001_zero
```
终端将实时输出求解日志与分级验证状态：
```text
02:01:31 INFO    [Prob001_zero] 契约提取成功
02:01:32 INFO    [code] 代码生成完成 tokens=1286 耗时=1.57s
02:03:49 INFO    [Prob001_zero] 完成 阶段=pass (L1编译通过 + L2波形0失配 + L3综合成功)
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

## ☁️ 云端部署指引 (AMD Radeon Cloud)

当需要将模型或完整服务部署至 AMD Radeon Cloud（ROCm 32GB 单卡）时：
1. **云端部署详尽步骤**：请查阅 [docs/CLOUD_DEPLOYMENT_MANUAL.md](docs/CLOUD_DEPLOYMENT_MANUAL.md)；
2. **极简协同工作流**：请查阅 [docs/LOCAL_CLOUD_WORKFLOW.md](docs/LOCAL_CLOUD_WORKFLOW.md)。

---

## 📜 来源声明与鸣谢 (Provenance & Credits)

- **数据集**：基于开源硬件评测基准 [Verilog-Eval](https://github.com/NVlabs/verilog-eval)（Pinckney et al., 2024）；
- **官方参考**：规范严格遵循 2026 全国大学生嵌入式芯片与系统设计竞赛 FPGA 赛道（AMD）官方 RTL Track 参考工程 `rtlagent2026`；
- **致谢**：感谢开源社区、队友及导师在 Vivado 自动化验证、启发式修复与大模型量化部署方向的宝贵探索与支持。

---

<div align="center">
<b>RTL-Agent-2026 · 助力自动化芯片设计与敏捷 EDA 验证</b>
</div>
