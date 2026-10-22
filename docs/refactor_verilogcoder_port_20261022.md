# 按 VerilogCoder 重写 Agent 方案

- 日期：2026-10-22
- 分支：`refactor/impl-p0p1`
- 依据：`D:\work_office\code\fpga_project\AMD2026\examples\VerilogCoder`
- 前一份方案 `refactor_plan_20261022.md` 作废（其中 P1-2 的前提已被数据推翻）

---

## 0. 三条前提

1. **那 6 道回落题不作锚点。** 它们只是一次跑分的现象，用来找问题可以，不作为验收对象，也不为它们写特例。验收只看整体：145 题全量 + 变异 100 全量。
2. **重构不是增量。** 现有规则层该删就删，不保留兼容。
3. **不做正则/关键词比对。** 题面理解、行为约束、测试生成都交给模型与 EDA 反馈。

---

## 1. 现在的问题

`agent/` 39 684 行，其中一大半在做"把题面用正则翻译成结构，再按家族挑一个特制 testbench"：

| 模块 | 行数 | 性质 |
|---|---:|---|
| `agent/understand/`（表解析、卡诺图化简、散文直译、fsm 契约） | 8 700 | 规则读题 |
| `agent/fpga_agent/public_*.py`、`*relations*.py`（17 个家族测试台） | 3 224 | 按家族硬编码 |
| `rtl_checks.py` | 1 590 | 160 处正则 |
| `self_test.py` | 1 651 | 家族分支 + 模型兜底 |
| `spec_ir.py` / `semantic_contract.py` / `semantic_ir.py` | 1 639 | 正则抽语义 |

这套东西在母题上有效，在"只翻一个语义点"的变异题上增益归零——不是因为它写错了，而是因为它识别的是**写法**而不是**行为**。继续加规则只会越来越脆。

---

## 2. 目标架构（对齐 VerilogCoder）

```
spec ──► 1 Planner：子任务链 + 实体抽取
          │   subtasks[{id, content, parent_tasks}]  ← LLM
          │   signals / state_transition_descriptions / signal_examples  ← LLM
          ▼
        2 TCRG：plan + 实体建知识图，BFS 检索，把相关信号/跳转/示例贴回每个子任务
          ▼
        3 Completion：按子任务顺序生成（ICL 示例 + 已完成部分 + 当前子任务），拼成完整模块
          ▼
        4 Verification：xvlog 语法 → xsim 仿真（自检 tb）→ 功能判定
          ▼
        5 Debug：parse_mismatch → AST 依赖图 k 层回溯 → 表格化波形 → 代码片段 → 模型改 → 回到 4
```

与当前实现的区别：没有"读题器"，没有"契约注入"，没有家族测试台；题面只进 LLM，反馈只从 EDA 和波形来。

---

## 3. 代码取舍

### 删除

| 路径 | 行数 |
|---|---:|
| `agent/understand/`（全部） | 8 700 |
| `agent/fpga_agent/public_*.py` + `*relations*.py` | 3 224 |
| `agent/fpga_agent/spec_ir.py`、`semantic_contract.py`、`semantic_ir.py` | 1 639 |
| `agent/fpga_agent/plan_conditions.py`、`plan_consistency.py`、`plan_quality.py`、`plan_review.py`、`plan_revision.py`、`compact_plan.py` | 1 110 |
| `agent/fpga_agent/read_router.py`、`reading_schema.py`、`literal_checks.py`、`rtl_edits.py`、`behavior_coverage.py` | 1 093 |
| `agent/fpga_agent/design_contract.py` 的正则段（保留端口/位宽结构检查，改用 pyslang） | ~600 |
| `agent/agent/`（旧目录，与 fpga_agent 重复） | 3 761 |

### 保留 / 改造

| 路径 | 处置 |
|---|---|
| `llm.py` | 保留，加统一的 token/时间预算 |
| `trace.py` | 保留 |
| `vivado.py` | 保留（xvlog/xelab/xsim/synth 封装），只做工具调用 |
| `evaluation.py` | 保留判级骨架，去掉正则诊断分类 |
| `candidate.py` | 保留（保留最优、回归校验） |
| `benchmark.py`、`cli.py`、`scripts/`、`tests/` | 保留，作为评测与回归入口 |
| `controller.py`、`agent.py`、`repair.py` | **重写**为第 2 节的五段闭环，不再有门控/计划审查/自测家族 |
| `waveform_trace.py`（今天写的） | 保留 VCD 解析与依赖锥，作为移植版的底座 |

### 移植（从 VerilogCoder）

| 来源 | 内容 | 处理 |
|---|---|---|
| `task_planner.py:215-256` `make_plans` | 子任务链 + 实体抽取的两段调用 | 移植逻辑与提示词，换我们的 LLM client |
| `OS_prompt_templates.py`、`prompt_templates.py` | 规划/完成/调试提示词 | 直接移植，改占位符 |
| `ICL_examples.py` | 少样本示例 | 移植 3-5 个通用的 |
| `knowledge_circuit_graph.py`（388 行） | TCRG：建图 + `networkx_bfs_knowledge_graph_query` | 移植（networkx 3.6.1 已在云端） |
| `vcd_waveform_analyzer.py:244` `parse_mismatch`、`:264` `get_tabular`、`:288` `WaveformTabular` | 失配解析 + 表格化波形 | 移植算法，VCD 读取换成我们自己的 parser（云端没有 vcdvcd） |
| `debug_graph_analyzer.py:19` `get_k_control_signals` | k 层控制信号回溯 + 行号区间 | 移植算法 |
| `verilog_tools_class.py:416` `waveform_trace_tool` | 波形追踪的提示词拼装 | 移植提示词结构 |

### 不移植

- `pyverilog`（21 000 行）：只解析 Verilog-2001，我们的输出是 SystemVerilog。改用手上已有的 pyslang 建依赖图，`get_k_control_signals` 的遍历逻辑照搬。
- `autogen/`（18 000 行）：VerilogCoder 用 AutoGen group chat 串五个 agent，一轮要十几次往返，900 秒预算放不下。改成单 client + 自己编排，每段一个预算。

---

## 4. 四个硬约束

| 约束 | 影响 | 应对 |
|---|---|---|
| **没有 ref** | VerilogCoder 的波形表有 `_ref` 列，因为官方 tb 自带参考模块。我们没有 | tb 由模型自写并自带期望值；波形表只显示 dut 与 tb 输入，失配信号与期望从 tb 输出里取 |
| **900s** | 五段闭环多轮往返 | 每段独立预算：规划 ≤180s、生成 ≤300s、调试每轮 ≤150s，超时交当前最优 |
| **SystemVerilog** | pyverilog 不支持 | 依赖图用 pyslang，算法照搬 |
| **云端无 vcdvcd** | 波形表库不可用 | 用 `waveform_trace.parse_vcd`，表格渲染按 VerilogCoder 的列布局自己拼 |

---

## 5. 分期

### P1 删干净 + 打通最小闭环

- 删除第 3 节列出的模块（合计约 19.5k 行），`agent/` 从 39.7k 降到 20k，随重写继续压到 6k 以内
- 新闭环：spec → LLM 出模块 → 模型自写自检 tb → xsim → 失败就把失配日志给模型改，最多 2 轮
- 没有规划、没有 TCRG、没有波形追踪
- **验收**：145 题能跑完不崩，得分 ≥ 0.70

### P2 波形追踪

- 移植 `parse_mismatch` + 表格化波形 + pyslang 依赖图 k 层回溯
- 调试提示从"整段日志"换成"波形表 + 相关代码行"
- **验收**：变异 100 不低于 P1，145 不回退

### P3 规划与检索

- 移植 task_planner + TCRG + ICL 示例，子任务顺序生成
- **验收**：145 整体分高于历史最好（0.8841），变异 100 高于基线

### P4 预算与停止条件

- 按剩余时间分配各段预算，收益递减时提前停
- **验收**：145 与变异 100 均不回退，单题 P95 耗时 ≤ 600s

---

## 6. 风险

| 风险 | 说明 |
|---|---|
| 短期分数下滑 | 现有 0.85 里有一部分是规则层挣的，删掉后 P1 阶段大概率掉到 0.7 附近，这是预期内的 |
| 模型自写 tb 不可靠 | 自检 tb 错会把好设计改坏（0059 就是这么掉的）。对策仍在：修复前记录通过的检查集合，修复后必须仍通过；波形定位提供输入值供模型自检 |
| 工作量 | 这是重写不是增量。P1 就能把 16k 行删掉，但新闭环的参数（提示词、预算、停止条件）要反复调 |
| 与比赛时间冲突 | 若比赛临近，P1 之后必须先跑全量确认不退步再继续 P2 |

---

## 7. 立即要做的事

1. 建 `agent/verilogcoder/` 新包，先放 P1 的三个文件：`planner.py`（暂时只做"直接出模块"）、`simulate.py`（xvlog/xsim 包装）、`loop.py`（生成→仿真→调试）
2. 分支上单独开 `refactor/verilogcoder`，删减与新增都在这个分支做，`main` 不动
3. 先跑 P1 的 145 全量，拿到无规则层的基线分，再决定 P2 的优先级

---

## 8. 可行性分析（一口气做到 P3）

### 8.1 实测数据

| 项 | 数值 | 来源 |
|---|---|---|
| 模型吞吐 | 21 tok/s（中位） | `runs/agent_145` 的 668 次调用 |
| 单次调用 | 输入 1931 tok、输出 306 tok、20.3s（p90 52.5s） | 同上 |
| 现在每题的调用数 | 中位 3 次 | 同上 |
| VerilogCoder 子任务数 | 中位 4、最多 16（160 份计划） | `verilog-eval-v2/plans` |
| 提示词体积 | 规划 732 tok、完成 710 tok、ICL 示例 652 tok | `OS_prompt_templates.py` / `ICL_examples.py` |
| 模型上下文 | 24576 tok，单次输出上限 4096 | `env.sh` / manifest |

### 8.2 按项判定

| 项 | 判定 | 依据 |
|---|---|---|
| 规划/实体/完成/调试的提示词 | **可直接搬** | 单块 360–950 tok，加上 ICL 示例仍在上下文预算内 |
| TCRG（`knowledge_circuit_graph.py`） | **可直接搬** | 388 行，只依赖 networkx 3.6.1（云端已有） |
| 子任务链编排顺序 | **可直接搬** | 链式 `parent_tasks`，中位 4 个子任务 |
| 波形表渲染（列布局/hex/未知值/offset 窗口） | **可直接搬** | 纯文本处理 |
| 依赖图（`create_graph_from_ast`） | **必须重写** | pyverilog 只吃 Verilog-2001，我们出 SystemVerilog；改用 pyslang 建"信号→信号 + 条件→信号"的边，只实现连续赋值、always_ff/always_comb 的 if/case 条件 |
| VCD 读取 | **必须重写** | 云端没有 vcdvcd 且 pip 不通；用现有的 `waveform_trace.parse_vcd` |
| AutoGen 编排 | **必须重写** | 18k 行 group chat，一轮十几次往返，900s 放不下；改单 client + 自编排 |
| 波形表 `_ref` 列 | **让步** | 官方 tb 自带参考模块才有 ref；我们靠模型自写 tb 的期望值 |
| 判级 | **让步** | agent 内部只跑 xsim；最终 L1/L2/L3 由外部 judge 给 |

### 8.3 预算推算（每题）

```
规划 1 次 × 500 tok × 21/s      ≈ 25s
实体 1 次 × 400 tok             ≈ 20s
检索 1 批（4 个子任务合并）      ≈ 30s
逐子任务生成 4 次 × 400 tok      ≈ 80s
语法 + 仿真 1 次                 ≈ 30s
调试 2 轮（每轮 1 次重生成 + 仿真）≈ 140s
────────────────────────────────
合计约 325s，900s 预算有余量
```

尾部风险：子任务 16 个、或调试超过 2 轮会超 900s。**必须设硬上限**：子任务 ≤6、检索合并成 1 次调用、调试 ≤2 轮、单题总预算 850s。

### 8.4 最大未知

提示词是为 GPT-4 / Llama3 调的，我们跑的是 `gpt-oss-20b` MXFP4、`reasoning_effort=low`。计划 JSON 的格式遵循与子任务切分质量没验证过。缓解：保留模板里的 JSON 示例、加一次格式重试、不追求细粒度切分。

### 8.5 结论

**可行**，前提三条：图用 pyslang 重写、子任务与调试轮次设硬上限、验收只看 145 与变异 100 的整体分。

一口气做完 P3 的代价是出问题时无法定位是哪一段拖后腿。缓解：全量跑分前先用 5 道题冒烟（只看能否跑通、不看分），数据出来再按段二分。

工作量：新增约 2.5–3k 行（`agent/verilogcoder/`），删除约 19.5k 行。分支 `refactor/verilogcoder`，`main` 不动，随时可回退。
