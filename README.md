# RTL 智能体 (AMD 赛道 · 队伍 47309)

[![Contest](https://img.shields.io/badge/Contest-2026_AMD_FPGA_Innovation_Design-blue.svg)](https://github.com/VincentttWang/47309_rtlagent)
[![Track](https://img.shields.io/badge/Track-RTL_Local_Agent-darkgreen.svg)](https://github.com/VincentttWang/47309_rtlagent)
[![Team](https://img.shields.io/badge/Team-47309-orange.svg)](https://github.com/VincentttWang/47309_rtlagent)
[![Model](https://img.shields.io/badge/Model-Qwen3.8--27B--Q6__K-purple.svg)](model/MODEL.md)
[![VerilogEval Score](https://img.shields.io/badge/VerilogEval_145-0.9007_(pass%401)-success.svg)](docs/TESTING.md)
[![Normalized Gain](https://img.shields.io/badge/Gain_g-0.787_(40.0_pts_Max)-red.svg)](docs/TESTING.md)
[![L0 Failures](https://img.shields.io/badge/L0_Rate-0%2F145_(0%25)-brightgreen.svg)](docs/TESTING.md)
[![Device](https://img.shields.io/badge/Target-AMD_xczu3eg--sbva484--1--e-lightgrey.svg)](docs/ARCHITECTURE.md)

面向 **2026 AMD 杯 FPGA 创新设计大赛 · RTL 本地智能体赛道**的自主智能体系统。在**断网沙箱、单卡 32 GB 显存**的极端约束下，实现从自然语言与图表规格**直接端到端产出可综合 Verilog**，并通过真实的 EDA 工具链（Vivado 2026.1）反馈闭环完成定向自动化修复。

---

## 核心亮点与战绩

- **自测集加权得分系数 0.9007**：在 145 题 VerilogEval 官方有效自测集上，方案得分达 **0.9007**（L3=127 / L1=18 / L0=0），同模型同配置基线为 **0.5338**。
- **归一化增益封顶 g = 0.787**：超越 0.6 阈值，斩获增益分全部 **40.0 分（满分封顶）**，能力分达 **27.02 / 30**。
- **零回归与五轮高稳健性**：独立跑批 5 轮，加权 `pass@5` 达 **0.9338**（二值 L3 达 91.72%），五轮极差仅 `0.011`。
- **三道防线抗 L0 零分**：L1 接口空壳保底 + 45s 死线看门狗 + <2s 期限客户端，实测全集 **L0 = 0**。
- **单卡 32GB 显存合规运行**：Qwen3.8-27B（GGUF Q6_K），llama.cpp + ROCm，实测双槽并发显存仅 **26.7 GB / 32 GB**；MTP 投机解码吞吐提速 118%（54.9 tok/s）。
- **设计 100% 由模型生成**：严禁确定性脚本绕过模型直出 RTL；`run.sh` 出口配备事后合规正则闸门，145 题 trace 中脚本合成标记出现 **0 次**。

---

## 官方提交材料 (Deliverables)

所有提交评审的核心材料归档于 [`submission/`](submission/) 目录：

| 材料文件 | 形式与规格 | 核心内容说明 |
|---|---|---|
| [`submission/47309_report.md`](submission/47309_report.md) | 设计报告（Markdown 源码） | 13 节完整技术报告，含系统架构、实测数据、逐题失败根因与大模型人机协作记录 |
| [`submission/47309_report.pdf`](submission/47309_report.pdf) | 设计报告（PDF 打印版） | 提交系统正式版本，含高清控制流图与消融对比表 |
| [`submission/47309_poster.pptx`](submission/47309_poster.pptx) | 作品海报（可编辑 PPTX） | 官方比赛学术海报源文件（中英双语版） |
| [`submission/47309_poster_zh.png`](submission/47309_poster_zh.png) | 作品海报（中文 4K 图） | 3840×2160 超高清海报图 |
| [`submission/47309_poster_en.png`](submission/47309_poster_en.png) | 作品海报（英文 4K 图） | 3840×2160 超高清海报图 |
| [`submission/47309_defence_slides.pptx`](submission/47309_defence_slides.pptx) | 答辩演示文稿 | 14 页答辩幻灯片，附带逐页详细演讲文稿备注（Speaker Notes） |
| [`results/rtl_agent_results.xlsx`](results/rtl_agent_results.xlsx) | 实验台账工作簿 | 涵盖 145 题自测集五轮独立运行、RTLLM 50、CVDP 50 及消融实验的完整逐题数据 |

> 注：63 MB 作品演示视频已按大赛要求单独上传提交系统；代码版本严格对齐 2026-10-31 封存的主分支（`main`）。

---

## 总体系统架构

系统采用**题面结构驱动的双路分流**与**证据优先的 EDA 反馈闭环**：

```mermaid
flowchart TD
    In["run.sh (输入题面 prompt.txt)"] --> Route{"scripts/route.py\n题面结构无偏分流\n(4 条正文正则，不看题名)"}
    
    %% 结构分支
    Route -- "命中图表结构 (29题)" --> CXD["agent/cxd_pipeline (结构专用管线)"]
    CXD --> S1["① 结构抄录与合法性校验\n(K-map 6/6 | 状态表 11/11 | 波形 9/12)"]
    S1 --> S2["② 确定性算术/布尔化简\n(Quine-McCluskey SOP / Moore 次态方程)"]
    S2 --> S3["③ 模型封装 Verilog 模块\n(LLM 按方程写代码，max_tokens=2048)"]
    S3 --> S4["④ 机械构造 Testbench & 仿真\n(xsim 逐拍比对，支持 ≤2 轮定向修复)"]
    
    %% 通用分支
    Route -- "通用散文规格 (116题)" --> FPGA["agent/fpga_agent (通用智能体管线)"]
    FPGA --> F1["① 确定性接口契约抽取\n(强制锁定端口名、位宽与极性)"]
    F1 --> F2["② 模型结构化读题 & 条件规划\n(复杂度超阈值触发，简单题跳过)"]
    F2 --> F3["③ 模型生成 RTL & 前端静态预检\n(slang/AST 查悬空端口、位宽截断、多驱动)"]
    F3 --> F4["④ Vivado 编译展开 (xvlog + xelab)\n(提取首个因果根因错误码，过滤衍生报错)"]
    F4 --> F5["⑤ 行为验证 (xsim) & 证据门控修复\n(仅对可复现+可定位失配启动修复，≤4轮)"]
    
    %% 交付闸门
    S4 --> Gate{"事后合规正则闸门\n(扫描 trace.jsonl)"}
    F5 --> Gate
    
    Gate -- "出现 *_synth 脚本拼接" --> Discard["丢弃产物并强制 fpga_agent 重跑"]
    Gate -- "100% LLM 生成" --> Out["输出 solution.v + trace.jsonl\n(异常自动回退 L1 接口空壳保底)"]
```

### 三大核心工程机制
1. **证据优先的修复门控**：验证失败必须同时满足“可复现”（连续两次稳定出现）与“可定位”（明确指出信号名与期望/实际差异）才允许进入修复轮。18 道不可定位题全部省下重试预算，实现 145 题零回归。
2. **检查器先验证再上岗**：任何新增确定性检查必须先在官方参考实现上跑出零误报（[docs/CHECK_VALIDATION.md](docs/CHECK_VALIDATION.md)），杜绝“判据主观合理但误伤正确代码”。
3. **抗 L0 零分的三道防线**：
   - *第一道*：模块缺失或编译未过时，自动生成合法接口空壳，保底 **0 分 → 0.2 分（L1）**；
   - *第二道*：死线看门狗在单题 900s 预算前 45 秒强制收尾落盘；
   - *第三道*：期限客户端在剩余不足 2 秒时主动抛错，杜绝连接悬挂。

---

## 实测成绩与消融分析

### 1. 三套基准横向对比

官方评分口径：
- $\text{能力分} = 30 \times \frac{1}{N}\sum \text{系数}$（L0=0, L1=0.2, L2=0.7, L3=1.0）
- $\text{归一化增益 } g = \frac{a - b}{1 - b}$，$\text{增益分} = 40 \times \min\left(\frac{g}{0.6}, 1.0\right)$

| 评测基准 | 题数 | 同源基线系数 b | 本方案系数 a | 归一化增益 g | 能力分（/30） | 增益分（/40） |
|---|---|---|---|---|---|---|
| **VerilogEval v2** | **145** | **0.5338** | **0.9007** | **0.787** | **27.02** | **40.00（满分封顶）** |
| RTLLM v2.1 | 50 | 0.5800 | **0.7000** | **0.286** | 21.00 | 19.05 |
| CVDP 50（自建） | 50 | 0.5640 | **0.7040** | **0.321** | 21.12 | 21.41 |

### 2. VerilogEval 145 题分级明细（第 1 轮主表）

| 模式 | L0（0分） | L1（0.2分） | L2（0.7分） | L3（1.0分） | 加权系数 | 二值 L3 通过率 |
|---|---|---|---|---|---|---|
| 同模型基线 | 50 | 22 | 0 | 73 | 0.5338 | 50.34% (73/145) |
| **本方案智能体** | **0** | **18** | **0** | **127** | **0.9007** | **87.59% (127/145)** |

### 3. 多轮稳定性 (pass@1 vs pass@5)

| 统计指标 | 本方案智能体 | 同模型基线 | 净提升 |
|---|---:|---:|---|
| **加权得分 pass@1** | **0.9007** | 0.5338 | +0.3669 |
| **加权得分 pass@5** | **0.9338** | 0.5338 | +0.4000 |
| **二值 L3 pass@1** | **0.8759** (127/145) | 0.5034 (73/145) | +37.25% |
| **二值 L3 pass@5** | **0.9172** (133/145) | 0.5034 (73/145) | +41.38% |

- 五轮逐轮得分：`0.9007`、`0.9062`、`0.9007`、`0.9117`、`0.9062`，五轮均值 **0.9051**，极差仅 `0.011`。

### 4. 思考强度消融实验 (`low` vs `off`)

在同一台宿主机单卡 W7900 上完整对照评测：

| 评测题集 | 思考档位 | 智能体得分 (L3/L1/L0) | 基线得分 (L3/L1/L0) | 归一化增益 g | 增益分（/40） |
|---|---|---|---|---|---|
| **VerilogEval 145** | `low` | **0.9007** (127/18/0) | 0.5338 (73/22/50) | **0.787** | **40.00（封顶）** |
| | `off` | 0.8676 (121/24/0) | 0.5697 (77/28/40) | 0.692 | 40.00 |
| **RTLLM 50** | `low` | **0.7000** (32/15/3) | 0.5800 (27/10/13) | **0.286** | **19.05** |
| | `off` | 0.6200 (27/20/3) | 0.6200 (28/15/7) | **0.000** | **0.00** |
| **CVDP 50** | `low` | **0.7040** (32/16/2) | 0.5640 (25/16/9) | **0.321** | **21.41** |
| | `off` | 0.6600 (29/20/1) | 0.6200 (27/20/3) | 0.105 | 7.00 |

> **关键发现**：在 RTLLM 上关闭思考后智能体增益 $g = 0.000$（直接归零）。这充分证明多步智能体的“规格理解 + 状态规划 + 定向修复”高度依赖低预算思考；单发基线关思考虽略微减少截断，但多步智能体坚决锁定 `reasoning_effort=low`。

---

## 四项技能包 (`skill/`)

| 技能名称 | 对应核心代码 | 解决的问题与验证成效 |
|---|---|---|
| **`rtl-module-interface-contract`** | `agent/fpga_agent/rtl_checks.py` | 端口名/方向/位宽与题面契约校验；枚举越界检查；悬空端口检查（40 道参考实现 0 误报，命中 2 道待修题 100% 翻盘转 L3） |
| **`rtl-semantic-planning`** | `agent/fpga_agent/compact_plan.py` | 散文长题面时序约束与状态机划分；复杂度自适应触发，简单题不调用规划 |
| **`rtl-public-verification-repair`** | `agent/fpga_agent/controller.py` | 确定性自测与可定位修复门控；Skid buffer 握手检查（1 道真阳性全查出，31 道正常题 0 误报）；实现 145 题零回归 |
| **`vivado-diagnostic-retrieval`** | `agent/fpga_agent/knowledge.py` | 错误签名检索；跳过级联衍生报错（如 `VRFC 10-8530` 模块被忽略），强制提取首个因果根因错误码 |

---

## 快速上手与运行

### 1. 容器镜像构建

```bash
# 基于大赛官方指定 digest 构建提交镜像
docker build -t rtlagent .
```

### 2. 启动本地推理与投题服务

```bash
cd /workspace/rtlagent && source env.sh

# 启动底层 llama-server 推理服务 (端口 8000)
START_API=0 bash serve/start.sh

# 启动托管投题服务 (端口 7860, supervisor 守护进程托管，2秒异常自动重启)
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start
```

### 3. 单题运行

```bash
# 官方标准单题入口
./run.sh <input_dir> <output_dir>

# 产物说明:
# <output_dir>/solution.v   : 必须包含完整 TopModule
# <output_dir>/trace.jsonl  : 逐次模型调用、耗时与工具诊断追溯
```

### 4. 批量评测与判级

```bash
# 145 题智能体全量自测与自动判级 (2 workers 并发)
python3 -u scripts/bench.py --mode agent --all --grade --workers 2 \
        --tasks-dir tasks_veval --output-dir /root/runs/agent_145

# 145 题同源基线跑批
python3 -u scripts/bench.py --mode baseline --all --grade --workers 2 \
        --tasks-dir tasks_veval --output-dir /root/runs/baseline_145
```

---

## 仓库结构导航

```
.
├── submission/             # 提交系统的六份核心交付物（报告 MD/PDF、海报双语、答辩PPT）
├── agent/
│   ├── fpga_agent/         # 通用读题与多轮修复主智能体（契约抽取、规划、验证、门控修复）
│   └── cxd_pipeline/       # 结构化图表题目专用处理管线（K-map、状态表、波形解析）
├── docs/                   # 开发者与评测技术文档
│   ├── ARCHITECTURE.md     # 总体架构设计与执行数据流
│   ├── RUNBOOK.md          # 实例运维、部署与故障排查 SOP
│   ├── TESTING.md          # 评测体系、口径、稳定性与消融结果
│   ├── MODULE_MAP.md       # 模块依赖关系与 AST 可达性地图
│   ├── CHECK_VALIDATION.md # 新增确定性检查的四条硬门槛规范
│   └── OFFICIAL_SUBMISSION_AND_TUNNEL_GUIDE.md # 官方投题与 rc-tunnel 测通指南
├── skill/                  # 四个规范化技能包（附带 implementation-map）
├── knowledge/              # Vivado 错误码知识库 (vivado_errors.json)
├── model/                  # 模型规格声明 (MODEL.md) 与运行时配置
├── results/                # 实验工作簿 (rtl_agent_results.xlsx)
├── grading/                # 逐题判级 JSON（145 题五轮、off 对照、RTLLM / CVDP）
├── scripts/                # 路由 (route.py)、自测跑批 (bench.py) 与诊断脚本
├── serve/                  # llama-server 与投题 API 启动脚本
├── eval/                   # RTLLM、CVDP 与四阶段全量评测脚本
├── Dockerfile              # 官方镜像 Docker 构建规范
├── env.sh                  # 环境变量配置
├── manifest.json           # 官方参赛契约元数据清单
└── run.sh                  # 官方单题总入口
```

---

## 开发者文档索引

按需求场景查阅 [`docs/README.md`](docs/README.md)：
- **理解整体设计**：阅读 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **部署恢复与服务运维**：查阅 [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- **评测复现与消融实验**：参考 [`docs/TESTING.md`](docs/TESTING.md)
- **规则准入与误报核验**：查阅 [`docs/CHECK_VALIDATION.md`](docs/CHECK_VALIDATION.md)
- **模型与显存参数**：核对 [`model/MODEL.md`](model/MODEL.md)
- **代码提交与变更履历**：查阅 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)
