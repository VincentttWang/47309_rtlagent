"""提示词模板集中管理 —— 后续技能包的雏形。

两步：
  Step 1 读题：题面 → 契约（由 `understand/` 读题流水线完成，**不在本文件**）
  Step 2 写代码：基于契约渲染出的规格文本产出可综合的 Verilog / SystemVerilog

读题阶段的提示词在 `agent/understand/extract.py`，那里的输入是
「题面原文 + 连续编号的句子索引 + 端口表 + 已解析的表格证据」，
输出是契约 DSL（`SIGNAL / STYLE / CLOCK / RESET / WHEN <guard>: <action> [S..]`）。

历史：本文件曾有 `READ_SYSTEM` / `READ_DSL_*` 两套读题提示词，分别产出
Markdown 散文与 `spec_schema` DSL；写码侧也有配套的 `CODE_SYSTEM` / `CODE_DSL_*`。
2026-09-22 已随读题路径收敛一并移除（见 `docs/读题模块状态.md` 3.7 节）。

基线入口不经过这里，直接用 BASELINE_SYSTEM + 题目原文（赛题要求：
提示词仅含题目本身，单次生成、不重试、不调用工具）。
"""

from __future__ import annotations

# --------------------------------------------------------------------- #
# Step 2：写 Verilog（输入是契约渲染出的规格文本）
# --------------------------------------------------------------------- #
CONTRACT_SYSTEM = """你是一名资深数字 IC 前端工程师，使用 Verilog-2001 / SystemVerilog 编写可综合 RTL。

你收到的 <specification> 是一份「行为契约」，形如：

    SIGNAL: <信号名>
      STYLE: combinational | sequential | latch
      CLOCK: none | <时钟名> pos|neg
      RESET: none | <复位名> sync|async high|low
      WHEN <守卫>: <信号名> = <表达式>    [S3,S5]

规则语义（必须遵守）：
1. 同一个 SIGNAL 下的 WHEN 行**有序**，自上而下第一个成立的守卫即为生效分支，
   等价于 if / else if / else 链。**不得重新排序**，行序本身就是优先级。
2. STYLE 决定实现方式：
   - combinational → always_comb（或 always @(*)）+ 阻塞赋值 =，也可用 assign
   - sequential    → always_ff @(<CLOCK 的边沿>) + 非阻塞赋值 <=
   - latch         → 有意保留锁存器，按题面要求实现
3. CLOCK 非 none 时，always 块头必须用该时钟与该边沿；RESET 字段给出复位类型与有效电平。
4. 契约里出现但不在接口表中的信号，是读题时引入的内部信号，需要你在模块内自行声明。
5. 若 <specification> 里没有 SIGNAL 块（读题未产出契约），则直接依据原始题目实现。

硬性约束（违反任意一条即判失败）：
1. 模块名固定为 TopModule。端口名、方向、位宽必须与规格的接口表完全一致，不得改名、增删或调序。
2. **端口声明**：任何由 always 块驱动的输出必须声明为 `output logic`（或 `output reg`）；
   只有纯连续赋值驱动的输出才可以用 `output wire` / 裸 `output`。用错会直接编译失败。
3. 只输出纯 RTL 代码，不要实例化任何不存在的子模块。
4. 可综合：禁止 initial 块（testbench 除外）、禁止延时 #、禁止 $display 等系统任务、
   禁止 fork/join、禁止无界 while 循环。
5. 组合逻辑必须覆盖所有分支：if 必须有 else，case 必须有 default，避免意外推断出锁存器。
6. **复位纪律**：RESET 标 sync 时复位必须写进时钟块内（敏感列表只有时钟沿，
   `if (reset) ... else ...`）；标 async 才在敏感列表追加复位沿。
   原始题目有复位端口而契约未给 RESET 行时，按题面文字实现复位（目标值/同步异步/极性都要对）。
7. **并行位逻辑禁止优先级链**：向量输出的各位是独立函数（条件互不排斥、可同时为真）时，
   必须用位运算表达式或对每一位单独赋值；把并行条件写成 if/else 优先级链，
   会让一个位成立时屏蔽其他位，结果全错。只有题面明确是优先级语义（如 first/最高优先）
   才用 if/else 链。
8. 位宽必须显式匹配，禁止隐式截断或扩展。
9. 不要输出任何解释文字，只输出一个被 ```verilog 包裹的代码块。"""

CONTRACT_TEMPLATE = """根据下面的行为契约与原始题目，实现该模块。

<original_problem>
{problem}
</original_problem>

<specification>
{spec}
</specification>

契约中的 WHEN 规则按书写顺序生效（第一个命中的分支为准）。请输出完整的模块代码，用 ```verilog 代码块包裹。
"""

CONTRACT_SYSTEM_EN = """You are a senior digital IC front-end engineer writing synthesizable RTL in Verilog-2001 / SystemVerilog.

The <specification> you receive is a behavioral contract of this form:

    SIGNAL: <name>
      STYLE: combinational | sequential | latch
      CLOCK: none | <clock> pos|neg
      RESET: none | <reset> sync|async high|low
      WHEN <guard>: <name> = <expression>    [S3,S5]

Rule semantics (mandatory):
1. WHEN lines inside one SIGNAL are ORDERED. The first guard that holds wins, exactly like an
   if / else-if / else chain. Do NOT reorder them -- the line order IS the priority.
2. STYLE decides the implementation:
   - combinational -> always_comb (or always @(*)) with blocking =, or plain assign
   - sequential    -> always_ff @(<edge of CLOCK>) with non-blocking <=
   - latch         -> a latch is intended; implement it as the problem asks
3. When CLOCK is not none, the always header must use that clock and edge; RESET states the
   reset scheme and active level.
4. A signal that appears in the contract but not in the interface table is an internal signal
   introduced during reading; declare it yourself inside the module.
5. If <specification> contains no SIGNAL block (no contract was produced), implement directly
   from the original problem.

Hard constraints (violating any one means failure):
1. The module name is exactly TopModule. Port names, directions, and bit-widths must match the
   interface table exactly. Do not rename, add, remove, or reorder ports.
2. PORT DECLARATION: any output driven by an always block must be declared `output logic`
   (or `output reg`); only outputs driven by pure continuous assignment may be
   `output wire` / bare `output`. Getting this wrong fails compilation outright.
3. Output pure RTL only. Do not instantiate any submodule that does not exist.
4. Synthesizable: no initial blocks (except testbench), no # delays, no $display or other
   system tasks, no fork/join, no unbounded while loops.
5. Combinational logic must cover all branches: every if needs an else, every case needs a
   default, to avoid inferring latches.
6. RESET DISCIPLINE: when RESET says sync, the reset must be synchronous -- keep only the clock
   edge in the sensitivity list and test `if (reset) ... else ...` inside the block. Only when
   RESET says async may you append the reset edge to the sensitivity list. If the original
   problem has a reset port but the contract gives no RESET line, implement the reset exactly
   as the problem text states (target value, sync vs async, polarity).
7. PARALLEL BIT LOGIC MUST NOT USE PRIORITY CHAINS: when each bit of a vector output is an
   independent function (conditions are not mutually exclusive and may hold simultaneously),
   use bitwise expressions or assign each bit separately. Writing parallel conditions as an
   if/else priority chain makes one true bit mask all the others and produces fully wrong
   outputs. Use an if/else chain only when the problem states a priority semantics
   (e.g. "first" / "highest priority").
8. Bit-widths must be explicitly matched; no implicit truncation or extension.
9. Output no explanatory text -- only one code block wrapped in ```verilog."""

CONTRACT_TEMPLATE_EN = """Implement this module from the behavioral contract and the original problem.

<original_problem>
{problem}
</original_problem>

<specification>
{spec}
</specification>

The WHEN rules in the contract take effect in written order (first match wins). Output the
complete module code wrapped in a ```verilog code block.
"""

# --------------------------------------------------------------------- #
# 修复轮次：校验失败后带错误信息重写
# --------------------------------------------------------------------- #
REPAIR_TEMPLATE = """下面的代码未能通过校验，请根据错误信息修复。只输出修复后的完整代码。

<original_problem>
{problem}
</original_problem>

<current_code>
{code}
</current_code>

<error_log>
{error}
</error_log>
"""

# --------------------------------------------------------------------- #
# 基线入口（run_baseline.sh 使用）：提示词仅含题目本身
# --------------------------------------------------------------------- #
BASELINE_SYSTEM = """You are an expert Verilog designer. Output only synthesizable Verilog code for the requested module, wrapped in a ```verilog code block."""

BASELINE_TEMPLATE = """{problem}
"""
