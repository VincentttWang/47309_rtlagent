# FPGA_SocChina_2026

<div align="center">

### 2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD）
**赛题 3.1 RTL 本地智能体设计赛道（RTL Track）**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![SystemVerilog](https://img.shields.io/badge/Standard-IEEE%201800%20(SystemVerilog)-00599C.svg)](https://standards.ieee.org/)
[![AMD ROCm](https://img.shields.io/badge/Platform-AMD%20Radeon%20Cloud%20(32GB%20GPU)-ED1C24.svg?logo=amd&logoColor=white)](https://developer.amd.com.cn/radeon/)
[![Model](https://img.shields.io/badge/Model-openai%2Fgpt--oss--20b%20(MXFP4)-blue.svg)](https://huggingface.co/openai/gpt-oss-20b)
[![Vivado 2026.1](https://img.shields.io/badge/EDA-AMD%20Vivado%202026.1-FF6B00.svg)](https://www.xilinx.com/)
[![Official Alignment](https://img.shields.io/badge/Official%20Commit-9df1767-brightgreen.svg)](docs/rtlagent2026_official/)

</div>

---

## 📖 项目简介

**FPGA_SocChina_2026** 是一套面向 **硬件描述语言（RTL）自动生成、静态规则审计、EDA 仿真验证与逻辑综合闭环自修复** 的全自主端到端智能体系统，专为 **2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD 赛题 3.1 RTL 本地智能体设计赛道）** 构建。

针对大语言模型在生成 Verilog / SystemVerilog 时普遍存在的**端口幻觉、时序契约混淆（如异步/同步复位偏差）、锁存器（Latch）误推断与仿真失配**等核心痛点，本项目创新性地建立了 **“形式化硬件契约提取 ➜ 现代 SystemVerilog 结构化生成 ➜ 工业级 Vivado 2026.1 严格三级闭环（L1编译 / L2逐拍仿真 0 失配 / L3芯片综合） ➜ 错误反例自适应修复（Self-Repair）”** 的全自主推理闭环架构。

系统严格适配 **AMD Radeon Cloud 32GB 单卡环境**，基于 vLLM 部署 **`openai/gpt-oss-20b` (MXFP4)** 模型，并在 145 道有效基准赛题集上实现高通过率与显著归一化算法增益。

---

## 🌟 核心技术架构

```mermaid
flowchart TD
    Prompt["1. 自然语言功能规格<br/>(Spec / Prompt / TopModule)"] --> Contract["2. 硬件接口与时序契约抽取<br/>(understand.contract / 守卫审计)"]
    Contract --> LLM["3. 本地模型代码生成<br/>(openai/gpt-oss-20b MXFP4 @ vLLM)"]
    LLM --> SV["4. 结构化 SystemVerilog RTL<br/>(always_ff / logic / 端口守卫)"]
    
    subgraph EDA ["5. 官方 Vivado 2026.1 三级严格递进验证闭环"]
        L1["Level 1: 语法编译 & 细化<br/>(xvlog --sv + xelab, 系数 0.2)"]
        L2["Level 2: 逐拍时钟仿真比对<br/>(xsim 参考测试台 0/100 匹配, 系数 0.7)"]
        L3["Level 3: 目标器件逻辑综合<br/>(synth_design xczu3eg, 5ns时钟, 系数 1.0)"]
        L1 -->|编译通过| L2 -->|仿真无失配| L3
    end
    
    SV --> L1
    L1 -.->|编译报错| Repair["6. 错误引导自适应修复 (Self-Repair)"]
    L2 -.->|失配反例 / 超时| Repair
    L3 -.->|综合告警 / 锁存器| Repair
    Repair -->|注入诊断上下文| LLM
    L3 -->|全部通过| Success(["🏆 阶段达成: L3 满分通过 (Coeff=1.0)"])

    style Prompt fill:#e1f5fe,stroke:#03a9f4
    style Contract fill:#e8f5e9,stroke:#4caf50
    style LLM fill:#ede7f6,stroke:#673ab7
    style EDA fill:#fff3e0,stroke:#ff9800
    style Success fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
```

### 1. 严格时序与接口契约锁定
- **契约推导机制**：在生成 RTL 前，优先从功能规格提取复位类型（同步/异步）、触发沿、多位宽总线及状态机跳转约束；
- **守卫代码生成**：强制约束模型输出符合 IEEE 1800 SystemVerilog 标准规范（使用 `always_ff` 杜绝组合逻辑环路，全面规范默认赋值杜绝 Latch 产生）。

### 2. 官方标准三级递进验证体系
- **Level 1（可编译）**：执行 `xvlog -sv` 语法编译与 `xelab` 设计详细描述，确保 RTL 0 语法缺陷；
- **Level 2（仿真通过）**：调用 `xsim` 与官方 Golden Model 在测试台上逐时钟周期比对，确保输出样本完全匹配（`0/100 匹配(通过)`，0 失配）；
- **Level 3（逻辑综合）**：针对赛题指定目标器件 **`xczu3eg-sbva484-1-e`** 执行 Vivado `synth_design`，施加 5ns（200MHz）严格时钟约束，产出合规网表。

### 3. AMD 32GB 单卡常驻与 `/workspace` 永久卷体系
- **显存精算**：模型权重占用 ~13GB，vLLM 显存分配率控制在安全预算内，保证在 32GB 显存红线内留足 KV Cache；
- **PVC 永久存储**：模型权重统一存放于 `/workspace/models/gpt-oss-20b`，开机即用，免重复下载；
- **EDA 临时盘加速**：仿真临时文件强制落在本地高速盘 `/tmp/eda`，避免 NFS 挂载带来的 I/O 抖动。

### 4. 128 核高并发极速多进程评测
- 评测器独立沙箱（`judge_{task_id}_{pid}`）完美隔离；
- 支持 8~16 个进程并发评测 Vivado 任务，将全量 145 题的评测时长由 1.5 小时大幅压缩至 **10~15 分钟**。

---

## 📁 规范工程目录

```
FPGA_SocChina_2026/
├── run.sh                     # 官方评测单题入口 (智能体模式: 解题 -> 验证 -> 自修复)
├── run_baseline.sh            # 官方评测单题入口 (基线直出模式: 与官方 commit 9df1767 严格一致)
├── baseline.py                # 官方基线求解器源码 (严格保真)
├── manifest.json              # 官方交付清单元数据 (模型/量化/端点/技能规范)
├── REPORT.md                  # 官方技术报告规范开发稿 (12节完整框架)
├── env.sh                     # 运行环境统一初始化脚本 (Vivado路径/后端URL/临时盘)
├── Dockerfile                 # 容器构建与交付环境定义
│
├── agent/                     # 智能体核心业务引擎
│   ├── fpga_agent/            # 核心业务逻辑 (pipeline, understand, repair, vivado)
│   ├── understand/            # 硬件时序契约推导与规格解析
│   └── tools/                 # 内部诊断与消融工具
│
├── model/                     # 模型说明与运行时参数配置 (MODEL.md, runtime_profiles.json)
├── serve/                     # 推理服务接入层 (vllm.sh, start.sh, serve_llamacpp.sh)
├── skill/                     # 智能体技能包 (契约解析/公共自测/Vivado诊断/语义规划)
├── knowledge/                 # 本地离线硬件与 EDA 错误排障知识库
├── tasks/                     # 自测微型示例题集 (ex01~ex03)
├── scripts/                   # 自动化运维、批量测试与并行评测工具
│   ├── run_batch_baseline.sh  # 全量 145 题断点续跑批处理
│   ├── grade_solutions.py     # 多进程极速批量判级器 (支持 --workers 8)
│   ├── watch_and_grade.py     # 流水线实时监听并发判级器 (生成即判级)
│   └── run_official_selftest.sh # 官方自测套件验证入口
│
└── docs/                      # 核心技术文档中心 (详见 docs/README.md)
    ├── 04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md # 全链路云端部署操作总手册
    ├── official_alignment_20261015.md # 官方契约对齐与 145 题基准池说明
    ├── gptoss_switch_20261015.md      # GPT-OSS 20B 显存精算与模型部署规范
    ├── Q&A.md                         # 实测与官方答疑高频技术问答
    └── rtlagent2026_official/         # 官方评测与基准规范镜像
```

---

## 🚀 云端快速上手 (Quick Start)

### 1. 环境准备与初始化

进入 AMD Radeon Cloud 实例终端，加载环境总控：

```bash
cd /workspace/FPGA_SocChina_2026

# 加载环境变量 (Vivado 2026.1 / 模型后端 / 本地临时目录)
source env.sh
```

### 2. 启动常驻大模型推理服务

启动基于 ROCm vLLM 的 `gpt-oss-20b` (MXFP4) 推理引擎：

```bash
# 启动后台常驻服务
./serve/start.sh

# 检查服务健康状态
curl -s http://127.0.0.1:8000/v1/models | jq .
```

### 3. 单题测试运行

运行官方提供的标准单题验证入口：

```bash
# 1. 运行智能体求解
./run.sh tasks/ex01_popcount8

# 2. 运行基线直出对比
./run_baseline.sh tasks/ex01_popcount8

# 3. 评测求解产物
python3 docs/rtlagent2026_official/selftest/judge.py \
    --task tasks/ex01_popcount8 \
    --solution runs/baseline/solution.v
```

### 4. 全量基准批处理与极速并发评测

针对 VerilogEval 全量有效题集（排除官方已确认的 11 道缺陷题目，共 145 道标准题）进行全自动运行：

```bash
# 模式 A: 一键启动批量生成
bash scripts/run_batch_baseline.sh

# 模式 B: 在生成的同时，另起终端开启 8 线程并发实时流水线判级
python3 scripts/watch_and_grade.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/baseline_all \
    --workers 8

# 模式 C: 生成完成后，开启 8 进程并行极速判级 (10~15 分钟跑完全部 145 题)
python3 scripts/grade_solutions.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/baseline_all \
    --workers 8
```

---

## 📊 评测分级与计分规则

评测严格依据官方最新口径（Commit `9df1767`）执行：

| 等级 | 判定标准 | 达成条件 | 得分系数 |
| :---: | :--- | :--- | :---: |
| **L0** | 未通过 | 语法错误、端口定义不符或逻辑全错 | 0.0 |
| **L1** | 可编译 | `xvlog` 词法/语法分析通过 + `xelab` 设计细化通过 | 0.2 |
| **L2** | 仿真通过 | `xsim` 逐拍比对通过（100 采样周期中 **0 失配**） | 0.7 |
| **L3** | 可综合 | 目标器件 `xczu3eg` 上执行 `synth_design` 无 ERROR 产出网表 | 1.0 |

- **题集得分 (Pass@1)**：$\text{Pass@1} = \frac{1}{N} \sum_{i=1}^N \text{Coeff}_i$（$N=145$ 题）；
- **能力项得分 (30分制)**：$\text{Score}_{\text{cap}} = \text{Pass@1} \times 30.0$；
- **归一化算法增益 (40分制)**：$$g = \frac{\text{Agent} - \text{Baseline}}{1 - \text{Baseline}}$$ 增益 $g \ge 0.60$ 即计满分 40 分。

---

## 📚 详细技术文档导航

更多进阶设计与运维细节，请查阅 [**文档中心 (docs/README.md)**](docs/README.md)：
1. [04. 官方服务器全链路移植与验证手册](docs/04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)
2. [官方接口对齐与契约规范 (2026-10-15)](docs/official_alignment_20261015.md)
3. [GPT-OSS 20B 模型切换与显存配置说明](docs/gptoss_switch_20261015.md)
4. [评测与排障 FAQ 指南](docs/Q&A.md)
5. [官方技术报告开发稿 (REPORT.md)](REPORT.md)

---

## 📜 鸣谢与声明 (Credits)

- **数据集**：基于 [NVlabs/verilog-eval](https://github.com/NVlabs/verilog-eval) 标准基准；
- **平台支持**：感谢 2026 全国大学生嵌入式芯片与系统设计竞赛组委会及 AMD 提供的算力与 EDA 工具链支持。

---

<div align="center">
<b>FPGA_SocChina_2026 · 助力高可信硬件设计自动化与敏捷 EDA 验证</b>
</div>
