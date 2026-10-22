# 重构剩余项补全方案（P0-1 / P1 / P2）

- 日期：2026-10-22
- 分支：`refactor/impl-p0p1` @ 6cfdf0c（方案原文见 `refactor_plan_20261022.md`）
- 已完成：修复证据门控、overrides 抽取 + 注入
- 未完成：见第 1 节依赖图

---

## 0. 起点数据

| 项 | 数值 |
|---|---|
| 145 题 agent（main f7eff8f） | 0.8676（L3 121 / L1 24） |
| 145 题 baseline | 0.8299（134 题旧账）/ 0.7669（145 题同题集） |
| 变异 100 baseline | 0.580 与 0.608（两次） |
| 变异 100 agent（无分支改动） | 0.592 |
| 分支定点 6 题（`runs/fixgate_6`） | 4/6，0059/0079 不再被改坏 |

0059/0079 已解，剩下的失败形态是两类：生成阶段套模板/外推（0054、0131、0146），自测覆盖不足（0147）。补全方案的目标就是这两类。

---

## 1. 依赖图

```
S1 IR 节点化（spec_ir 扩展 + 接线）
      ├──→ S2 覆盖三值（P0-1）
      ├──→ S3 计划硬约束（P1-2）──→ 解 0054 / 0131
      └──→ S4 V2/V3 证据（P2 前半）──→ S5 V4 波形追踪（P2 后半）
```

S1 是唯一的前置。没有 IR 节点，S2 的 covered/uncovered 没有标注对象，S3 的谓词没有校验对象，S4 的覆盖标签没有行号可挂。

---

## S1 IR 节点化（P1-1 剩余 4/5）

**目标**：IR 里出现节点，每条能回答"来自题面哪一行、谁能验证它"。

**动哪里**

1. `agent/fpga_agent/spec_ir.py`
   - 新增 `PortFact` / `TableFact` / `FsmFact` / `ExprFact` 四个 dataclass，字段比现有 `Override` 多一个 `source`（`table` / `fsm` / `contract` / `regex` / `model`）和 `grade`。
   - `SpecIR` 增 `ports/tables/fsm/exprs` 四个字段，`to_dict()` 一并输出。
   - `build_spec_ir(prompt, *, contract=None, tool_context=None)`：默认参数保持现有调用兼容。
   - `render_overrides(ir)` 改名 `render(ir)`，按 OVERRIDES → TABLES（逐行）→ FSM（转移列表）→ STATEMENTS 输出；`render_overrides` 保留为别名，不动现有测试。
2. `agent/fpga_agent/deterministic_context.py:77`
   - `build_contract_context` 现在返回 `(suffix, metadata)`，内部的 `spec.context`（`ToolContext`，含 `tables: list[TableParse]` 与 `artifacts['fsm']`）被丢掉。改成多返回一个 `spec`，或把 IR 需要的片段塞进 `metadata["ir_source"]`。
   - 影响面很小：生产调用点只有 `agent.py:573`，其余是 `tests/test_deterministic_contract_gate.py` 里 13 处解包。
3. `agent/fpga_agent/agent.py:573-607`
   - 接住上面第三返回值，传给 `build_spec_ir`；`spec_ir.json` 已有落盘，加 sections 即可。

**数据来源（都在，不写新解析器）**

| IR 段 | 来源 | 等级 |
|---|---|---|
| `ports` | `DesignContract`（`design_contract.py`，已校验端口/时钟/复位） | machine-verified |
| `tables` | `understand.tables.TableParse`（`tables.py:52`：`kind/columns/rows/mapping/cells`） | machine-verified（**仅当** `spec.verified` 且 `source in FORMAL_SOURCES`） |
| `fsm` | `ToolContext.artifacts['fsm']`（`toolchain.py:65`） | machine-verified |
| `exprs` | `extract_overrides` 抽到的算子/比较/增减 | machine-parsed |
| 散文要求 | `reading_schema` 输出 | model-extracted |

**判据**

- 变异 100 里 IR 带 tables 或 fsm 的题数要统计出来。按 156 题准入只有 30 的现状，预期偏低，这是已知限制，不是这一步的失败。
- override 召回 55/100 → 目标 ≥85/100。补不上的部分（`state_transition` 20 题）靠表行整体进 IR，不靠 override：单点变异改的就是表里一行，表行进了 IR 就不需要"意识到这是变异"。

**风险**

- `deterministic_context` 同时被打分树用（`_load_build_spec` 里有两套 `sys.path` 兜底），返回元组加长要同步 `official_*` 入口。
- 表行会把 prompt 撑大。900s 预算下只放当前题的表，不跨题拼。

---

## S2 覆盖三值（P0-1）

**目标**：`accepted` 从二值变三值，`uncovered` 非空不得返回 passed。

**动哪里**

1. `behavior_coverage.coverage_summary`（`behavior_coverage.py:96`）
   已经有 `outputs_without_identified_comparison`，直接作为 uncovered 的第一来源；S1 完成后追加 `uncovered_ir_rows`（表里没被 tb 打到的行）。
2. `self_test.py:150` `SelfTestGenerationResult`
   加 `status: "passed" | "partial" | "unknown"` 与 `coverage: dict`；`accepted` 改成属性 `self.status == "passed"`，保持现有读法不变。
3. `self_test.py:1609` 那一处 `accepted=True, reason="accepted public-only self-test"`
   改成按 `coverage` 是否为空决定 status。
4. `controller.py` 里 `unknown` 不授权修复，和门控同侧（`advisory_repair_permitted` 旁边加一个 `coverage_passed` 条件）。

**判据**

- 0147（初版 2/1054 却 `accepted`）改后为 `unknown`。
- 145 题的分数不能因为 status 变严而下降。判级是外部 judge，内部 status 只影响"修不修"，所以理论上不动分数——但门控变严会让部分题停在初版，必须实测确认没把 15 降 1 那个数拉坏。

---

## S3 计划硬约束（P1-2）

**目标**：计划校验不通过时，错规则不能进生成。

**现状的关键点**：`compact_plan.build_compact_plan` 拒满次数后直接 `return None`（`compact_plan.py:600` 附近），`agent.py:745-754` 拿到 None 后 `implementation_plan` 保持 None，生成阶段无计划直接写。0054 就是这样把 `<=` 外推到 c/d 的——不是审查没发现，是审查结论对生成没有约束力。

**动哪里**

1. `compact_plan.validate_compact_plan(text, contract, ir=None)`（`compact_plan.py:238`）
   现在是结构 + 接口 + 时钟复位的机器校验，加语义段：
   - `rules[].effect` 里的比较/位运算逐条对 IR `tables` 求值，表里找不到依据的规则标 `unsupported_rule`；
   - `states[]` 对 `fsm.trans`；
   - IR 没覆盖到的节点放行并标 `unknown`（方案风险表要求的，避免误杀）。
2. 拒满后不再返回 None：返回**裁剪版**——删掉 `unsupported_rule` 的行，其余保留，`planning_metadata.status = "compact_plan_partial"`。这样最坏情况是"少实现一部分"，不是"交错实现"。
3. 0131 走另一条路：`reading.status == "invalid"` 时在 `controller.py` 加分支换候选重生成，而不是沿用母题写法。现在 0131 的 trace 是 invalid 之后直接照母题写，没有任何重生成。

**判据**

- 0054 失配从 112/112 下降（不要求一次到 0）。
- 定点 6 题不回退。
- 变异 100 的 `branch_selection`（20 题）单独看。

---

## S4 V2/V3 证据分级（P2 前半）

**V2 确定性回放**

`combine_deterministic_tests`（`behavior_coverage.py:192`）的入参是 `(name, tb)`，name 已经能对上检查项。加一层 name → IR 行的映射，跑完把 `covered_ir_rows` 写进 coverage。这是"证据级 1"的唯一来源。

**V3 独立 oracle**

用 IR 的 tables/fsm 对一组输入序列算期望值，与 xsim 实际输出比。现在 `public_counter` / `public_temporal` / `public_state_logic` 这些模块各自在做局部同类事，需要抽一个统一的"IR → 期望值"函数，否则 V3 没有独立 oracle，只有候选互比（那是 `candidate.py:139` `prefer_candidate` 已有的 witness 比较，够用，不改）。

**判据**

- 变异 100 里 IR 有覆盖的题，V2 能判出的失配占比。
- 145 题不出现新 L0（V3 误杀会直接掉级，这是这步最大的风险）。

---

## S5 V4 波形追踪（P2 后半）

**动哪里**

1. `verilog_eval.py:73-81` 现在主动删 `$dumpvars`/`$dumpfile`。反过来：保留或由我们往 tb 里注入 dump 块。
2. `pyslang` 建 AST，取"信号 ← 表达式 ← 信号"依赖边（已在环境里，`rtl_frontend.py` 已用）。
3. VCD 解析按拍取被比对输出及其前驱，限 2–3 层。
4. 输出 `{signal, cycle, expected, actual, statement, lineno}` 给修复，替代整段失配日志。

只在 V2 失配时启动，不常开。

**验收对照**：0059 那类"期望值本身错"，定位要能指到 `out` 接的是 `sr[3]`、复位成 `0001` 时 `out` 就是 0。指不到就说明 V4 没解决问题。

---

## 不做

- K 候选池（用户要求先不做），连带"同题 3 次极差 ≤3 点"这条验收也不做。

---

## 验收清单

云端 `/workspace/impl_p0p1`，每次改完先跑定点 6 题：

```bash
cd /workspace/impl_p0p1 && source ./env.sh
export PATH=/opt/python/bin:$PATH
python3 scripts/bench.py --mode agent --tasks 0054 0059 0079 0131 0146 0147 \
  --grade --stream --workers 3 \
  --tasks-dir /workspace/WYH_FPGA_SocChina/datasets/benchmt_extra100_v1 \
  --output-dir runs/gate_check
```

全量两轮（S1+S2+S3 之后各一次）：

```bash
# 变异 100
python3 scripts/bench.py --mode agent --all --grade --stream --workers 3 \
  --tasks-dir /workspace/WYH_FPGA_SocChina/datasets/benchmt_extra100_v1 \
  --output-dir runs/agent_bmt

# 145 题
python3 scripts/bench.py --mode agent --all --grade --stream --workers 3 \
  --output-dir runs/agent_145
```

门槛：变异 100 agent ≥ 0.61（baseline 0.58~0.608）；145 题不低于 0.8676。

---

## 改动量估算

| 步 | 主要文件 | 规模 |
|---|---|---|
| S1 | `spec_ir.py`、`deterministic_context.py`、`agent.py` | ~400 行改动 |
| S2 | `self_test.py`、`behavior_coverage.py`、`controller.py` | ~120 行 |
| S3 | `compact_plan.py`、`controller.py` | ~250 行 |
| S4 | `behavior_coverage.py`、新增 IR 求值模块 | ~400 行 |
| S5 | `verilog_eval.py`、新增 VCD/AST 追踪模块 | ~500 行 |
