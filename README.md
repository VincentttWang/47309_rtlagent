# RTL 智能体（队伍 47309）

面向 **AMD RTL 智能体赛道**的 FPGA RTL 自动设计智能体：在断网沙箱、单卡 32 GB 显存的约束下，让本地部署的开源大模型从题面直接产出可综合的 Verilog。

- 模型：Qwen3.8-27B（GGUF Q6_K），llama.cpp + ROCm，单卡全量卸载
- 推理上下文：`-c 36864 -np 2`（**18432 / 槽**，容纳官方基线的 16384 输出预算）
- 工具链：Vivado 2026.1（`xvlog → xelab → xsim → synth_design`，器件 `xczu3eg-sbva484-1-e`）
- 实测显存：**27.0 GB / 32 GB**
- 思考档位：`low`（三套题集消融后锁定，见报告 §6.6）

**成绩（自测集，非官方题集）**：VerilogEval 145 题系数 **0.9007**（L0 = 0 / L1 = 18 / L3 = 127），
同模型基线 0.5338，增益 **g = 0.787**（封顶 40 分）。

---

## 提交材料

| 材料 | 位置 |
|---|---|
| 设计报告（MD / PDF） | [`submission/47309_report.md`](submission/47309_report.md)、[`submission/47309_report.pdf`](submission/47309_report.pdf) |
| 作品海报（中英双语） | [`submission/47309_poster.pptx`](submission/47309_poster.pptx)、[`submission/47309_poster_zh.png`](submission/47309_poster_zh.png)、[`submission/47309_poster_en.png`](submission/47309_poster_en.png) |
| 答辩演示文稿 | [`submission/47309_defence_slides.pptx`](submission/47309_defence_slides.pptx) |

清单与对应关系见 [`submission/README.md`](submission/README.md)。投题评测所用代码为 2026-10-31 10:00 封存的默认分支。

---

## 快速开始

```bash
git clone <repo> && cd rtlagent
source env.sh                 # 模型名、Vivado 路径、token 预算、临时目录
bash serve/start.sh           # 拉起 llama-server(8000)
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start   # 托管投题服务(7860)，退出后 2 秒自动重启

./run.sh <input_dir> <output_dir>   # 官方单题入口 → solution.v + trace.jsonl
```

`<input_dir>` 只需含 `prompt.txt`（可选 `interface.txt`）。`<output_dir>` 产出：
`solution.v`（必须含 `TopModule`）与 `trace.jsonl`（逐次模型/工具调用可追溯）。

本地自测用 `scripts/bench.py`，三套基准的跑法见 [docs/TESTING.md](docs/TESTING.md)。

---

## 架构

```
run.sh
  ├─ scripts/route.py            题面结构分类（K-map 网格 / 真值表 / one-hot 边表 / 波形表）
  │    ├─ 命中 → agent/cxd_pipeline   （模型按方程写模块，handoff 路径）
  │    └─ 其他 → agent/fpga_agent     （主链路）
  └─ official_entry.solve()
       ├─ 读题    端口契约抽取 + 表结构识别 + LLM 语义卡片
       ├─ 规划    guidance 块（技能包）+ 低思考预算
       ├─ 生成    LLM → RTL 前端校验（端口/位宽/驱动）
       ├─ 验证    xvlog → xelab → xsim → synth
       ├─ 修复    只修"可复现且可定位"的失败，最多 4 轮
       └─ 交付    完整且 xvlog + xelab 均通过才直出；否则写接口空壳保底 L1
```

### 三个关键取舍

1. **证据优先的修复门控**：失败必须能被复现、且能指出"哪个信号、期望什么值"才进入修复轮。不可定位的失败不烧预算——18 道 L1 题修 4 轮依然是错，这部分没有收益。
2. **检查器先验证再上岗**：任何新增确定性检查必须先在参考实现上跑出零误报，否则不进主链路（见 [docs/CHECK_VALIDATION.md](docs/CHECK_VALIDATION.md)）。
3. **合规优先于分数**：能由脚本直接产出 RTL 的确定性转写器（边表/真值表 → SOP）**默认关闭**（`VC_DET_PATHS=0`）。规则要求设计由模型生成，这条线不越；145 题 trace 中 `*_synth` 出现 0 次。

### 抗 L0 的三道防线

| 机制 | 触发 | 效果 |
|---|---|---|
| L1 兜底 | 模型未给出完整模块，或候选未通过 `xvlog` / `xelab` | 写端口空壳，**0 分 → 0.2 分** |
| 死线看门狗 | 死线前 45 秒仍无产物 | 抢在进程被 kill 前落盘 |
| 期限客户端 | 剩余 <2 秒 | 抛 `TimeoutError`，不悬挂 |

145 题实测 **L0 = 0**。

---

## 目录结构

| 路径 | 内容 |
|---|---|
| `agent/fpga_agent/` | 主 agent：控制流、生成、校验、修复、投题 API |
| `agent/cxd_pipeline/` | 表类题专用管线（`handoff` 路径，由模型写模块） |
| `scripts/route.py` | 题面结构分类器（只按结构，不按题名） |
| `scripts/bench.py` | 自测跑批与判分入口 |
| `serve/` | 推理服务与投题服务的启动脚本 |
| `skill/` | 4 个技能包（`SKILL.md`；其中 vetting 一项另附 `references/`） |
| `knowledge/vivado_errors.json` | Vivado 错误码 → 根因 → 修法 |
| `model/MODEL.md` | 模型声明：来源、revision、量化、显存与上下文 |
| `eval/` | RTLLM / CVDP / 245 三套评测入口与题集压缩包 |
| `results/` | 三套基准的汇总表；逐题判级 JSON 随提交系统的代码包提供 |
| `submission/` | **提交系统的六份材料** |
| `docs/` | 文档，索引见 [docs/README.md](docs/README.md) |

---

## 当前成绩（自测集，非官方题集）

官方口径：`能力 = 30 × Σ系数 / 题数`（L0=0 / L1=0.2 / L2=0.7 / L3=1.0）；
`增益 = 40 × min(g/0.6, 1)`，`g = (方案 − 基线) / (1 − 基线)`。

| 基准 | 题数 | 基线 | 方案 | g | 能力/30 | 增益/40 |
|---|---|---|---|---|---|---|
| **VerilogEval v2** | 145 | **0.5338** | **0.9007** | **0.787** | **27.02** | **40.00（封顶）** |
| RTLLM v2.1 | 50 | 0.5800 | **0.7000** | **0.286** | 21.00 | 19.1 |
| CVDP 50（自建） | 50 | 0.5640 | **0.7040** | **0.321** | 21.12 | 21.4 |

- 145 的基线与方案在同一套配置下各跑五轮（每槽 18432 上下文、`low` 档）；五轮逐轮 0.9007 / 0.9062 / 0.9007 / 0.9117 / 0.9062，极差 0.011。pass@5 = 0.9338。
- RTLLM / CVDP 为同日补充批次，题集与 145 不同，**不与 145 横向比较**。
- 三套均为**自测集**，不等价于官方评测题。

口径与可信度说明见 [docs/TESTING.md](docs/TESTING.md)。

---

## 已知限制

1. **官方题集不公开**：上表只证明"能跑通、有增益"，不能外推成官方分数。
2. **18 道 L1 稳定失败**：8 道卡在把散文规格还原成状态图，4 道位序/位宽推理，2 道波形反推，其余为组合化简、复合电路与改错。逐题根因见报告 §8.1。
3. **路由题 trace 形态不同**：`cxd_pipeline` 的逐次请求/响应写在 `diagnostics/llm/*.txt`，主链路写在 `trace.jsonl`，两者都保留但不统一。
4. **CVDP 自测**用自写 `ref.sv` 逐拍比对，不是官方 cocotb harness。
5. **确定性转写器默认关闭**：边表/真值表 → RTL 可达 6/6，但违反"设计由模型生成"，仅保留为自测工具。

---

## 文档

按阅读顺序组织，索引见 **[docs/README.md](docs/README.md)**：

| 想了解 | 读 |
|---|---|
| 做了什么、结果如何 | [submission/47309_report.md](submission/47309_report.md) |
| 为什么这样设计 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 怎么重新部署 | [docs/RUNBOOK.md](docs/RUNBOOK.md) |
| 怎么验证改动 | [docs/CHECK_VALIDATION.md](docs/CHECK_VALIDATION.md) |
| 怎么复现成绩 | [docs/TESTING.md](docs/TESTING.md) |
| 模型声明 | [model/MODEL.md](model/MODEL.md) |
