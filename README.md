# FPGA_SocChina_2026

> 2026-10-18 当前工程状态：读题—规划—RTL—自测—修复主路径、统一 low、900 秒及原版 baseline 不变。
> 已整合验证范围、逐点候选证据和审查去重，并接入离线 pyslang；说明见
> [验证与解析变更](docs/coverage_and_evidence.md)。下文历史跑分不代表本次修改后的实测。
> 云端仅上传源码不会自动安装新依赖；需构建 Docker 镜像或预先离线安装 frontend 依赖。

<div align="center">

### 2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD）
**赛题 3.1 RTL 本地智能体设计赛道（RTL Track）**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![SystemVerilog](https://img.shields.io/badge/Standard-IEEE%201800%20(SystemVerilog)-00599C.svg)](https://standards.ieee.org/)
[![AMD ROCm](https://img.shields.io/badge/Platform-AMD%20Radeon%20Cloud%20(32GB%20GPU)-ED1C24.svg?logo=amd&logoColor=white)](https://developer.amd.com.cn/radeon/)
[![Model](https://img.shields.io/badge/Model-openai%2Fgpt--oss--20b%20(MXFP4)-blue.svg)](https://huggingface.co/openai/gpt-oss-20b)
[![Vivado 2026.1](https://img.shields.io/badge/EDA-AMD%20Vivado%202026.1-FF6B00.svg)](https://www.xilinx.com/)
[![Official Alignment](https://img.shields.io/badge/Official%20Commit-f7a8bd4-brightgreen.svg)](docs/rtlagent2026_official/)

</div>

---

## 📖 项目简介

**FPGA_SocChina_2026** 是一套面向 **硬件描述语言（RTL）自动生成、静态规则审计、EDA 仿真验证与逻辑综合闭环自修复** 的全自主端到端智能体系统，专为 **2026 全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD 赛题 3.1 RTL 本地智能体设计赛道）** 构建。

针对大语言模型在生成 Verilog / SystemVerilog 时普遍存在的**端口幻觉、时序契约混淆（如异步/同步复位偏差）、锁存器（Latch）误推断与仿真失配**等核心痛点，本项目创新性地建立了 **“算力无人值守抢占 ➜ 形式化硬件契约提取 ➜ 现代 SystemVerilog 结构化生成 ➜ 工业级 Vivado 2026.1 严格三级闭环（L1编译 / L2逐拍仿真 0 失配 / L3芯片综合） ➜ 错误反例自适应修复（Self-Repair） ➜ 8 进程并行极速评测”** 的全自主推理闭环架构。

系统严格适配 **AMD Radeon Cloud 32GB 单卡环境**，基于 ROCm vLLM 部署 **`openai/gpt-oss-20b` (MXFP4)** 硬件加速量化模型，在 145 道全量有效基准赛题集上实现高达 **0.8299 的 Pass@1** 基础能力分，并具备强大的自主修复与算法归一化增益能力。

---

## 🌟 核心技术架构

```mermaid
flowchart TD
    Preempt["0. 算力无人值守抢占<br/>(tools/amd_cloud_autolaunch)"] --> Prompt["1. 自然语言功能规格<br/>(Spec / Prompt / TopModule)"]
    Prompt --> Contract["2. 硬件接口与时序契约抽取<br/>(understand.contract / 守卫审计)"]
    Contract --> LLM["3. 本地模型代码生成<br/>(openai/gpt-oss-20b MXFP4 @ vLLM)"]
    LLM --> SV["4. 结构化 SystemVerilog RTL<br/>(always_ff / logic / 端口守卫)"]
    
    subgraph EDA ["5. 官方 Vivado 2026.1 三级严格递进验证闭环 (8进程并发)"]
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

    style Preempt fill:#fce4ec,stroke:#e91e63
    style Prompt fill:#e1f5fe,stroke:#03a9f4
    style Contract fill:#e8f5e9,stroke:#4caf50
    style LLM fill:#ede7f6,stroke:#673ab7
    style EDA fill:#fff3e0,stroke:#ff9800
    style Success fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
```

### 1. 算力自动抢占与前端锁避障
- **全自动循环抢占**：内置油猴脚本与控制台工具，自动点击 Launch、自动关闭无资源弹窗；
- **清空前端调度锁**：利用 `location.reload()` 绕过 AMD 前端 `window.oneclickCaptcha` 调度死锁，页面重载 3 秒后自动发起下一次请求，抢占成功伴随 Web Audio 原生音效提示。

### 2. 严格时序与接口契约锁定
- **契约推导机制**：在生成 RTL 前，优先从功能规格提取复位类型（同步/异步）、触发沿、多位宽总线及状态机跳转约束；
- **守卫代码生成**：强制约束模型输出符合 IEEE 1800 SystemVerilog 标准规范（使用 `always_ff` 杜绝组合逻辑环路，全面规范默认赋值杜绝 Latch 产生）。

### 3. 官方标准三级递进验证体系
- **Level 1（可编译）**：执行 `xvlog -sv` 语法编译与 `xelab` 设计详细描述，确保 RTL 0 语法缺陷；
- **Level 2（仿真通过）**：调用 `xsim` 与官方 Golden Model 在测试台上逐时钟周期比对，确保输出样本完全匹配（`0/100 匹配(通过)`，0 失配）；
- **Level 3（逻辑综合）**：针对赛题指定目标器件 **`xczu3eg-sbva484-1-e`** 执行 Vivado `synth_design`，施加 5ns（200MHz）严格时钟约束，产出合规网表。

### 4. AMD 32GB 单卡常驻与 `/workspace` 永久卷体系
- **显存精算**：`openai/gpt-oss-20b` (MXFP4) 权重仅占 ~13GB，在 32GB 显存红线内留足 KV Cache 预算；
- **PVC 永久存储**：模型权重持久化存储于 `/workspace/models/gpt-oss-20b`，开机免重复下载；
- **EDA 临时盘**：默认使用本地盘 `/var/tmp/eda`，避免占满4GB的`/tmp`内存盘。

### 5. 128 核高规格 8 进程并行极速评测
- 评测器独立沙箱（`judge_{task_id}_{pid}`）物理隔离；
- 支持 8 进程高并发执行 Vivado 仿真与综合评测，将 145 题总耗时由 1.5 小时压缩至 **10~15 分钟**。

---

## 📁 规范工程目录

```
FPGA_SocChina_2026/
├── run.sh                     # 官方评测单题入口 (智能体模式: 解题 -> 验证 -> 自修复)
├── run_baseline.sh            # 官方基线原版入口，版本 f7a8bd4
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
├── tools/                     # 自动化辅助工具箱
│   └── amd_cloud_autolaunch/  # AMD 云端算力无人值守抢占助手 (油猴脚本+使用文档)
│
├── scripts/                   # 自动化运维、批量测试与统一评测核心工具
│   ├── bench.py               # 🚀 统一流水线总控 CLI (Baseline/Agent、单题/批量、实时评测与报告)
│   ├── grade_solutions.py     # 8 进程并行极速批量判级器
│   ├── export_experiment_report.py # 官方增益计算与 Markdown 实验报告导出器
│   ├── summarize_official_baseline.py # 官方成绩汇总工具
│   ├── run_official_selftest.sh # 官方自测套件验证入口
│   └── package_official.py    # 参赛产物标准化打包器
│
├── model/                     # 模型说明与运行时参数配置 (MODEL.md, runtime_profiles.json)
├── serve/                     # 推理服务接入层 (start.sh, vllm.sh, start_api.sh)
├── skill/                     # 智能体技能包 (契约解析/公共自测/Vivado诊断/语义规划)
├── knowledge/                 # 本地离线硬件与 EDA 错误排障知识库
├── tasks/                     # 自测微型示例题集 (ex01~ex03)
└── docs/                      # 核心技术文档中心 (详见 docs/README.md)
    ├── 04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md # 全链路云端部署操作总手册
    ├── official_alignment_20261015.md # 官方契约对齐与 145 题基准池说明
    ├── gptoss_switch_20261015.md      # GPT-OSS 20B 显存精算与模型部署规范
    ├── Q&A.md                         # 实测与官方答疑高频技术问答
    └── rtlagent2026_official/         # 官方评测与基准规范镜像
```

---

## 🚀 全栈操作工作流 (End-to-End Workflow)

### 阶段 0：算力自动抢占 (Browser)
若平台实例未就绪，使用 [`tools/amd_cloud_autolaunch/`](tools/amd_cloud_autolaunch/)：
1. 浏览器打开 [AMD Radeon Cloud 实例列表页](https://developer.amd.com.cn/radeon/profile)；
2. 安装 Tampermonkey 脚本或在 Console 粘贴运行；
3. 点击 **【⚡ 立即启动自动抢占】**，无人值守直至抢占成功播放提示音。

### 阶段 1：云端初始化与 Git 同步 (Cloud Terminal)
```bash
# 1. 登录云端实例并进入工作目录
cd /workspace/FPGA_SocChina_2026

# 2. 避免本地文件权限变动冲突
git config core.fileMode false

# 3. 同步最新仓库代码 (私有仓库带 PAT)
git checkout -- .
git pull origin main

# 4. 加载环境总控
source env.sh
```

### 阶段 2：Vivado 2026.1 License 授权激活 (新实例必做)
由于云容器虚拟网卡 MAC 随实例重建而动态变化，节点锁定许可证需与当前网卡匹配：
```bash
# 1. 获取当前容器 12 位网卡 MAC
cat /sys/class/net/eth0/address | tr -d ':'

# 2. 到 Xilinx 官网免费申请 License，下载后上传至 /workspace/Xilinx.lic

# 3. 5 秒单题验证授权 (看到 L3 CMS coeff=1.0 即为成功)
python3 docs/rtlagent2026_official/selftest/judge.py \
    --task docs/rtlagent2026_official/tasks/ex01_popcount8 \
    --solution docs/rtlagent2026_official/tasks/ex01_popcount8/reference/solution.sv
```

### 阶段 3：启动常驻推理服务
```bash
# 启动后台常驻 vLLM 引擎 (openai/gpt-oss-20b MXFP4)
./serve/start.sh

# 检查服务健康
curl -s http://127.0.0.1:8000/v1/models | jq .
```

### 阶段 4：统一流水线运行器 (`scripts/bench.py`)

仓库提供功能统一、参数灵活的评测与运行总控脚本 `scripts/bench.py`，支持按需切换 **基线/智能体**、**全量145题/单题/区间** 以及 **生成+并发判级+报告导出**：

```bash
# -------------------------------------------------------------
# 场景 1：Baseline 一键批量生成全量 145 题 + 8 进程并发判级 (极速 10~15 分钟)
# -------------------------------------------------------------
python3 scripts/bench.py --mode baseline --all --grade --workers 3

# -------------------------------------------------------------
# 场景 2：Agent 单题生成 + 立即官方 Vivado 判级 (例如验证第 38 题)
# -------------------------------------------------------------
# 支持输入题号 (如 38)、完整题名或路径 (如 tasks/ex01_popcount8)
python3 scripts/bench.py --mode agent --task 38 --grade

# -------------------------------------------------------------
# 场景 3：Agent 批量生成 + 边生成边流式实时判级 (Stream Grading)
# -------------------------------------------------------------
python3 scripts/bench.py --mode agent --all --grade --stream --workers 3

# -------------------------------------------------------------
# 场景 4：指定特定区间题目评测 (例如测试前 20 题)
# -------------------------------------------------------------
python3 scripts/bench.py --mode agent --range 1-20 --grade

# -------------------------------------------------------------
# 场景 5：仅对已有求解目录评测判级 (不重新调用大模型，生成报告)
# -------------------------------------------------------------
python3 scripts/bench.py --grade-only runs/baseline_all --workers 4 --report

# -------------------------------------------------------------
# 场景 6：全自动无人值守闭环 (自动等待/跑完 Baseline -> 接力跑 Agent -> 导出终局报告)
# -------------------------------------------------------------
nohup python3 scripts/bench.py --mode auto --workers 3 > /var/tmp/bench_auto.log 2>&1 &
tail -f /tmp/bench_auto.log
```

### 阶段 5：成绩同步与团队协同
评测完成后，导出的 Markdown 对比报告直接推送到 GitHub 供团队全员随时查看：
```bash
git add docs/EXPERIMENT_REPORT.md
git commit -m "docs: sync latest benchmark evaluation report"
git push origin main
```

---

## 📊 评测分级与计分规则

当前配置依据官方`f7a8bd4`：单题900秒、服务上下文24576、Agent与baseline统一low思考。
原版baseline输出上限16384、请求超时840秒；新配置需在云端重启推理服务并实测显存。
旧版实验仅作历史开发记录，不能沿用为新配置增益结果。评分分级如下：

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
1. [04. 官方服务器全链路部署与验证总手册](docs/04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)
2. [AMD 云端算力无人值守抢占助手](tools/amd_cloud_autolaunch/README.md)
3. [官方接口对齐与契约规范 (2026-10-15)](docs/official_alignment_20261015.md)
4. [GPT-OSS 20B 模型切换与显存配置说明](docs/gptoss_switch_20261015.md)
5. [评测与排障 FAQ 指南](docs/Q&A.md)
6. [官方技术报告开发稿 (REPORT.md)](REPORT.md)

---

## 📜 鸣谢与声明 (Credits)

- **数据集**：基于 [NVlabs/verilog-eval](https://github.com/NVlabs/verilog-eval) 标准基准；
- **平台支持**：感谢 2026 全国大学生嵌入式芯片与系统设计竞赛组委会及 AMD 提供的算力与 EDA 工具链支持。

---

<div align="center">
<b>FPGA_SocChina_2026 · 助力高可信硬件设计自动化与敏捷 EDA 验证</b>
</div>
