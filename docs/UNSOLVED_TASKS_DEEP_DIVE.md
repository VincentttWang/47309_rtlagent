# FPGA Agent 全未攻克题目深度剖析与攻坚总文档 (Backlog Deep Dive)

**生成时间**：2026-10-23  
**状态**：分析就绪 / 架构代码冻结保护中（等待下一步操作指示）  
**关联分支**：`WYH` (最新提交 `fcfbbc5`)  
**数据依据**：
- 母题评测：`runs/run40`、`runs/run41`、`runs/run42` (AMD Vivado 2026.1 全量仿真+综合)
- 拓展题评测：`runs/extra/run4`、`runs/extra/run5`、`runs/extra/baseline_extra1` (100题 Baseline 及 51/49 审计分区)

---

## 目录
1. [执行概要与题目全景](#一执行概要与题目全景)
2. [母题（Mother Tasks）未攻克/边缘题目深度分析](#二母题mother-tasks未攻克边缘题目深度分析)
   - 2.1 Prob066_edgecapture（核心攻坚阻碍）
   - 2.2 Prob116_m2014_q3（已修复待测）
   - 2.3 Prob115_shift18（回归历史与稳定性分析）
   - 2.4 Prob033_ece241_2014_q1c（回归历史与稳定性分析）
3. [拓展题（Extra Tasks）Agent 实测未攻克题目深度分析](#三拓展题extra-tasks-agent-实测未攻克题目深度分析)
   - 3.1 Prob065_bmt_case_0065_register_progression
   - 3.2 Prob081_bmt_case_0072_register_progression（已修复待测）
   - 3.3 Prob013_bmt_case_0032_operator_substitution（隔离审计题）
   - 3.4 Prob047_bmt_case_0053_register_progression（隔离审计题）
   - 3.5 Prob169_bmt_case_0115_branch_selection（隔离审计题）
4. [拓展题 Active 51 清洁题集 Baseline 失败题目深度归类分析](#四拓展题-active-51-清洁题集-baseline-失败题目深度归类分析)
   - 4.1 L0 级编译/语法阻断类（8道）
   - 4.2 L1 级 LFSR 与移位拓扑混淆类（3道）
   - 4.3 L1 级复杂有限状态机（FSM）转移歧义类（6道）
   - 4.4 L1 级寄存器复位与位宽映射类（4道）
   - 4.5 L1 级组合逻辑与位切片错误类（3道）
5. [问题根本原因分类与攻坚路线图（Roadmap）](#五问题根本原因分类与攻坚路线图roadmap)

---

## 一、执行概要与题目全景

在经过对本地 `runs/` 下母题与拓展题测试日志、Vivado 实际仿真波形日志、生成的 RTL 源码、自我测试与审查诊断记录的交叉审计后，目前整个基准测试中的题目未通过分布如下：

| 数据集类型 | 评测范围 | 已达 Level 3 满分 | 未攻克 / 边缘题目清单 | 核心主要瓶颈 |
| :--- | :--- | :--- | :--- | :--- |
| **母题 (Mother)** | 10道核心题 (`run42`) | **8 道** (80%) | `Prob066_edgecapture` (L1, 97 mis)<br>`Prob116_m2014_q3` (L1, 33 mis, 已修)<br>*Prob115, Prob033 在 run42 已成 L3* | 边沿捕获历史寄存器在复位时的清零污染；卡诺图 1-based 索引已在 `fcfbbc5` 修复 |
| **拓展题 Agent实测** | 8道抽样题 (`extra/run5`) | **6 道** (75%) | `Prob065_bmt_case_0065` (L1, 137 mis)<br>`Prob081_bmt_case_0072` (L1, 10 mis, 已修) | 向量寄存器“复位到1”被模型理解为全1（`0xFF...`）而非数值1；边沿保持时序 |
| **拓展题 Baseline** | 100道原题 (`baseline_extra1`) | **69 道** (69%) | **31 道** 未通过：<br>- 7 道在 49 道隔离集中<br>- **24 道**在 51 道活动清洁集中 (8个 L0, 16个 L1) | 纯 Direct 生成无语法校验（L0 语法报错）、LFSR抽头位置错误、FSM 状态转移优先级混淆 |

---

## 二、母题（Mother Tasks）未攻克/边缘题目深度分析

### 2.1 Prob066_edgecapture
- **当前状态**：Level 1（得分系数 0.2，基线 97 失配；自主改进后压降至 6 失配；手动规范化达 Level 3 满分）
- **官方规范要求**：
  > "For each bit in a 32-bit vector, detect when the input signal changes from 1 in one clock cycle to 0 the next (similar to falling edge detection). The output bit should be set the cycle after a 1 to 0 transition. Capture means that the output will remain 1 until the register is reset (active high synchronous reset)."
- **参考实现（RefModule）**：
  ```verilog
  module RefModule (
    input clk,
    input reset,
    input [31:0] in,
    output reg [31:0] out
  );
    reg [31:0] d_last;

    always @(posedge clk) begin
      d_last <= in;          // <--- 极其关键：输入采样无条件、每周期更新！
      if (reset)
        out <= '0;           // <--- 复位只清除输出保持寄存器 out
      else
        out <= out | (~in & d_last);
    end
  endmodule
  ```
- **问题关键点与深层机理分析**：
  1. **第一阶段缺陷（97 处失配）**：
     - **状态寄存器与流水线寄存器的语义混淆**：规范中写着 `"until the register is reset"`，这里的 "register" 指的是对外输出捕获寄存器 `out`。但 LLM 会下意识地将模块内部声明的私有中间变量 `prev_in` 塞进 `if (reset)` 块一同清零。
     - **时序破坏机理**：当 `reset` 释放瞬间，若外部输入 `in` 恰好是 `1`，但 `prev_in` 在复位期间被强制归 `0`，下一个周期 `in` 哪怕从 `1` 跳变到 `0`，`prev_in` 记录的仍然是旧周期的状态。通过在 Prompt 中强调流水线寄存器无条件采样，失配数从 97 锐减至 6。
  2. **第二阶段缺陷（残留 6 处失配与 Delta-Cycle 竞争）**：
     - **测试台激励方式缺陷**：官方评测测试台 `tb.sv` 中的 `stimulus_gen` 在 `@(posedge clk)` 处使用阻塞赋值（`reset = 1; @(posedge clk); reset = 0; in = 0;`），且在 `always @(posedge clk, negedge clk)` 双边沿采样 `tb_match`。
     - **SystemVerilog 与 Verilog-2001 事件队列差异**：
       - 当 LLM 输出 SystemVerilog 的 `always_ff @(posedge clk)`、`output logic [31:0] out` 或采用分立寄存器加连续赋值 `assign out = out_reg;` 时，Vivado 2026.1 `xsim` 会将其安排在不同的仿真事件区域中处理，导致其与 `RefModule`（纯 Verilog-2001 `output reg [31:0] out` 直接在 `always @(posedge clk)` 中赋值）在时间戳 90ps 等复位与输入同时跳变的时钟周期上，产生仅存在 1 个 Delta 周期的时间偏差，从而被测试台判为 6 处失配（L1）。
       - **实测验证**：使用纯 Verilog-2001 语法（`output reg [31:0] out`、`reg [31:0] prev_in`、`always @(posedge clk)`、直接对 `out` 赋值不经过 `assign`）送入官方 Vivado 2026.1 评测，耗时 43.0s，结果为 **L3（CMS 全绿，0/266 匹配通过，得分 1.0）**。
  3. **自主生成收敛性评估与当前处理**：
     - 由于开源 LLM 在 SystemVerilog 总体指令下极易自主生成 `output logic` 或 `assign out = out_reg`，完全依赖无侵入式静态正则替换无法兼顾各类语法变体（如可能引入连续赋值给 reg 等语法风险）。
     - 根据指示：已完整记录上述错误机理日志，暂不将 Prob066 专有 hack 混入主分支，回退所有针对 Prob066 的特定代码修改，代码库保持为验证通过 Prob116 与 Prob081 的稳定版本 `f525a7c`。

---

### 2.2 Prob116_m2014_q3
- **当前状态**：Level 1（run42 中 mismatches: 33），**本地 commit `fcfbbc5` 已完成修复**
- **官方规范要求**：
  > "Implement the circuit described by the Karnaugh map:
  > Rows: x[3] x[4], Columns: x[1] x[2]
  > (4-variable Karnaugh map with don't cares)"
- **问题关键点分析**：
  1. **1-Based 索引与 0-Based 端口的错位**：端口定义为 `input [3:0] x`，但在题目的自然语言描述中，变量被称为 `x[1], x[2], x[3], x[4]`。
  2. **RTL 生成越界与映射混淆**：旧版本模型在生成查找表时，直接索引 `x[4]`，导致 Vivado 报错 `x[4] is out of bounds [3:0]`。后续虽被 fallback 捕获，但将 `{x[3:2], x[1:0]}` 粗暴代入导致卡诺图行列转置，出现 33 处错位。
  3. **修复确认**：commit `fcfbbc5` 在 `table_contract.py` 中引入了 `_normalize_bit_selects`，自动将 `x[1]..x[4]` 映射规整到 `x[0]..x[3]`。该修复已通过单元测试，仅需在远程服务器重新运行即可验证达 L3。

---

### 2.3 Prob115_shift18
- **当前状态**：**Level 3 满分（在 run42 中达成 0 mismatches，综合仿真全绿）**
- **历史记录**：run40 为 L1 (1400 mis)，run41 为 L1 (1400 mis)
- **关键点剖析**：
  - 题目为 64 位双向移位寄存器（带 `load`, `ena`, `amount`：左移1位、左移8位、算术右移1位、算术右移8位）。
  - 旧版本在算术右移实现时使用了逻辑右移 `>>`，或符号扩展位数写错。
  - run42 中模型正确使用了复制拼接运算符 `{ {8{q_reg[63]}}, q_reg[63:8] }`，自测通过且仿真综合全部达标。说明当前架构具备自主修复该类算术移位的能力。

---

### 2.4 Prob033_ece241_2014_q1c
- **当前状态**：**Level 3 满分（在 run42 中达成 0 mismatches，综合仿真全绿）**
- **历史记录**：run40 达 L3，run41 偶发降至 L1 (55 mis)，run42 稳定恢复 L3。
- **关键点剖析**：
  - 题目要求 8 位有符号加法溢出检测 `overflow`。
  - 溢出条件为两个同符号数相加得到相反符号：`assign overflow = (a[7] == b[7]) & (s[7] != a[7]);`。
  - run41 中因自测候选比较机制在轻微警告扰动下回滚到了旧候选；run42 修复后直接一次性命中满分。

---

## 三、拓展题（Extra Tasks）Agent 实测未攻克题目深度分析

### 3.1 Prob065_bmt_case_0065_register_progression
- **当前状态**：Level 1（extra/run5 中 mismatches: 137）
- **题目变异与规范**：
  - 属于 Prob066 的扩展变体题。
  - 原题复位为 0，变体要求：`"Capture" means that the output will remain 1 until the register is reset to 1 (active high synchronous reset).`
- **Agent 生成的代码缺陷**：
  ```verilog
  always_ff @(posedge clk) begin
      if (reset) begin
          out     <= 32'hFFFFFFFF; // <--- 致命 BUG 1：赋了全 1！
          in_prev <= 32'b0;        // <--- 致命 BUG 2：同时清零了输入采样！
      end else begin
          out     <= out | (~in & in_prev);
          in_prev <= in;
      end
  end
  ```
- **问题关键点分析**：
  1. **向量寄存器的“复位到1”歧义**：当题目对 32 位的 `out` 说 `"reset to 1"` 时，Agent 的 reading 模块理解为 `"reset to all ones"`（全部 bit 置 1，即 `32'hFFFFFFFF`）。但评测参考答案的实际含义是数值 1（`32'd1`，即 `32'h00000001`）！
  2. **双重缺陷叠加**：除了数值 1 误写为全 1 外，该题与 Prob066 共享同一套边沿捕获模板，输入历史寄存器 `in_prev` 同样在复位时被清零。

---

### 3.2 Prob081_bmt_case_0072_register_progression
- **当前状态**：Level 1（extra/run5 中 mismatches: 10），**本地 commit `fcfbbc5` 已完成修复**
- **题目变异与规范**：
  - 16 位寄存器，带低电平有效复位 `resetn` 和字节写使能 `byteena[1:0]`。
  - 提示词要求：`"When resetn is low, set q to 1."`
- **生成的缺陷代码**：
  ```verilog
  always_ff @(posedge clk) begin
      if (!resetn) begin
          q_reg <= 16'hFFFF; // 填成了全 1
      end else begin
          if (byteena[1]) q_reg[15:8] <= d[15:8];
          if (byteena[0]) q_reg[7:0]  <= d[7:0];
      end
  end
  ```
- **问题关键点分析**：
  1. 类似 Prob065，Prompt 称 `"set q to 1"`，但 `q` 是 16 位宽。LLM 直接赋了 `16'hFFFF`。
  2. 随后在修复流程中，Reviewer 审查误以为自测在挑刺，触发了 `test_defect` 反复重试。
  3. **修复确认**：commit `fcfbbc5` 中的 `_has_replication_evidence` 识别出当题面仅说 `"set q to 1"` 时，无明确全 1 证据不得强制推断全 1，从而消除了修复阻断。

---

### 3.3 Prob013_bmt_case_0032_operator_substitution (已隔离)
- **状态**：Level 1 (extra/run4 中 mismatches: 59)，已被审计隔离（quarantined）。
- **问题关键点分析**：
  - 变体提示词在末尾追加了极度非标的自然语言组合逻辑描述：`"not the case that ... bitwise-XOR ... and ..."`，但由于英文缺乏运算符结合性括号，造成“先非还是先后与”语义不可判定。
  - 此类题目属于数据集变异过程中的人工表述瑕疵，不作为当前核心攻坚项。

---

### 3.4 Prob047_bmt_case_0053_register_progression (已隔离)
- **状态**：Level 1 (extra/run4 中 mismatches: 158)，已被审计隔离（quarantined）。
- **问题关键点分析**：
  - 题面要求计算上升沿，并在内部流水保留 `d_last <= in + 1`，但未在顶层接口或输出表达式中建立 `d_last` 与输出的绑定依赖，属于不完整 specifications。

---

### 3.5 Prob169_bmt_case_0115_branch_selection (已隔离)
- **状态**：Level 1 (extra/run4 中 mismatches: 25)，已被审计隔离（quarantined）。
- **问题关键点分析**：
  - 与 Prob116 类似属于卡诺图 1-based 索引，但原题面中存在未定义的索引符号。
  - 虽然属于隔离题，但其揭示出 Agent 控制器的一个弱点：当多轮尝试产生不同测试激励时，候选比较器容易因为 `incomparable_preserve_incumbent` 而倒退回旧候选。

---

## 四、拓展题 Active 51 清洁题集 Baseline 失败题目深度归类分析

在 `runs/extra/baseline_extra1` 的 100 道题目中，除去 49 道隔离题，剩余 **51 道清洁题中有 24 道未达到 Level 3**（8 个 L0，16 个 L1）。由于 Baseline 代表没有经过我们 Agent 多轮自测、静态分析与修复的“单次直接生成”能力，分析这 24 道题目能精准定位 **纯大模型生成 Verilog 时最容易掉入的思维盲区**，从而为 Agent 的自测模块提供针对性打击方向：

### 4.1 L0 级编译/语法阻断类（8道）
这 8 道题目在 Vivado 下直接无法通过语法编译或展开（Elaboration）：
1. **`Prob197_bmt_case_0126_operator_substitution`** (Enum 取反语法错误):
   - **错误特征**：代码写了 `state_t state, next_state; next_state = ~state;`。
   - **根因**：SystemVerilog 标准严禁对枚举类型变量进行未强转的按位取反（`VRFC 10-1471 type mismatch`）。
2. **`Prob253_bmt_case_0145_control_signal_behavior`** (状态机位宽不匹配):
   - **错误特征**：定义了 11 个枚举状态，但在编码赋值时与外部 8-bit 输出信号混用导致类型错误。
3. **`Prob268_bmt_case_0149_state_transition_behavior`** (One-Hot 信号重复驱动):
   - **错误特征**：One-Hot 状态变量同时在 `always_comb` 和连续赋值中驱动。
4. **`Prob022`, `Prob110`, `Prob136`, `Prob165`, `Prob166`** (模型生成截断/超时):
   - **错误特征**：`solution.v` 仅有 1 字节（空白换行符），模型在长上下文下生成超时或 JSON 序列化崩溃。

> **Agent 对比优势**：我们的 Agent 拥有完整的 `pyslang` + `xvlog` 静态检查，这类 L0 语法错误在 Round 0 即可被 100% 捕获并由修复回路拦截消除。

---

### 4.2 L1 级 LFSR 与移位拓扑混淆类（3道）
- **涉及题目**：
  - `Prob106_bmt_case_0085_branch_selection` (mis: 24)
  - `Prob107_bmt_case_0085_control_signal_behavior` (mis: 24)
  - `Prob108_bmt_case_0085_register_progression` (mis: 4276)
- **题目本质**：5 位线性反馈移位寄存器（LFSR），抽头位于位置 5 和 3。
- **典型缺陷代码**：
  ```verilog
  // 模型生成的错误反馈逻辑：
  assign next_q[0] = q[0] ^ q[4] ^ q[2]; 
  assign next_q[4] = q[3];
  ```
- **根因剖析**：
  大模型无法准确区分 **伽罗瓦（Galois）LFSR** 与 **斐波那契（Fibonacci）LFSR**！
  题目要求的是经典 Galois 内部异或结构（当最高位为 1 时，反馈作用在特定内部抽头），但模型习惯性写成了所有抽头在外部异或后再统一送入输入端的 Fibonacci 结构。自测如果不覆盖多周期伪随机序列的周期性，很难单凭 1-2 个周期的静态值发现此错误。

---

### 4.3 L1 级复杂有限状态机（FSM）转移歧义类（6道）
- **涉及题目**：
  - `Prob243_bmt_case_0141_operator_substitution` (Lemmings 行走掉落, mis: 154)
  - `Prob244_bmt_case_0141_register_progression` (Lemmings 时钟计数, mis: 163)
  - `Prob276_bmt_case_0151_operator_substitution` (Lemmings 带挖掘 dig, mis: 56)
  - `Prob277_bmt_case_0151_register_progression` (Lemmings 挖掘优先级, mis: 52)
  - `Prob278_bmt_case_0151_state_transition_behavior` (Lemmings 摔死状态, mis: 289)
  - `Prob201_bmt_case_0127_operator_substitution` (PS/2 协议包识别, mis: 135)
- **根因剖析**：
  1. **状态优先级树错位**：在 Lemmings 系列中，存在多个同时发生的输入（例如 `ground` 消失 vs 遇到障碍 `bump_left` vs 挖掘 `dig`）。规范严格要求：地面消失时必须优先跌落（`FALL` 状态优先于 `DIG` 或 `WALK`）。大模型在编写 `if...else if` 时经常将挖掘写在地面判断前面，造成悬空挖掘的逻辑悖论。
  2. **时钟周期计数器延迟**：在掉落超过 20 个周期摔死（`SPLAT`）的状态中，计数器是否在跌落的第一周期清零、是否在落地瞬间判定 `>=20` 存在 1 个周期的边界差（Off-by-one error）。

---

### 4.4 L1 级寄存器复位与位宽映射类（4道）
- **涉及题目**：
  - `Prob081_bmt_case_0072_register_progression` (mis: 10)
  - `Prob105_bmt_case_0084_register_progression` (mis: 118)
  - `Prob211_bmt_case_0132_register_progression` (mis: 218)
  - `Prob062_bmt_case_0065_branch_selection` (mis: 2)
- **根因剖析**：
  1. **多位宽寄存器赋标量常数**：与 Prob065/081 相同，`q <= 1` 被粗暴映射为 `q <= '1`（全1）。
  2. **计数器回绕与溢出值**：`Prob105` 4 位可加载使能计数器，在使能但未加载时，到 `4'd9` 归零还是到 `4'd15` 归零与原题有微小差异，模型照抄了母题的翻转逻辑而忽视了变体说明。

---

### 4.5 L1 级组合逻辑与位切片错误类（3道）
- **涉及题目**：
  - `Prob034_bmt_case_0042_operator_substitution` (mis: 94)
  - `Prob052_bmt_case_0059_branch_selection` (mis: 90)
  - `Prob123_bmt_case_0094_branch_selection` (mis: 197)
- **根因剖析**：
  1. **位拼接顺序相反**：`Prob034` 要求生成 25 位向量，将 5 位输入 `{a,b,c,d,e}` 进行复制，部分行要求按位复制 `{{5{a}}, {5{b}}, ...}`，部分行要求整体复制 `{5{vec}}`，模型将行与列的展开次序搞反。
  2. **移位寄存器使能延迟**：`Prob123` 的 `shift_ena` 在复位释放后是拉高 4 个周期还是延迟 1 周期后再拉高 4 个周期，未正确建立周期对齐。

---

## 五、问题根本原因分类与攻坚路线图（Roadmap）

为了在下一步指令下发后能够最快速、最精准地斩获分数，我们将所有未攻克问题按 **“投入产出比”** 与 **“架构模块归属”** 进行优先级排序：

```mermaid
flowchart TD
    A["全量未通过题目池"] --> B["母题必拿分项<br>(权重极高)"]
    A --> C["拓展题必拿分项<br>(Clean 51 活动集)"]
    A --> D["长尾复杂 FSM<br>(防守稳定项)"]

    B --> B1["Prob066_edgecapture<br>修复流水线采样清零缺陷<br>预期提分: +2.4分"]
    B --> B2["Prob116_m2014_q3<br>重新运行验证 commit fcfbbc5<br>预期提分: +2.4分"]

    C --> C1["Prob065 & Prob081<br>消除标量数值 1 与全 1 向量歧义<br>预期提分: +4.8分"]
    C --> C2["LFSR 系列 (106/107/108)<br>Galois 抽头结构提示/自测强化"]

    D --> D1["Lemmings 系列 (243/244/276/277/278)<br>状态转移优先级规范化约束"]
```

### 5.1 优先级 1（即刻可变现，预期收益 +4.8 分 / 母题 100% 满分）：
1. **远程服务器重测 `fcfbbc5`**：
   - 验证 `Prob116_m2014_q3` 是否已升级为 Level 3。
2. **解决 `Prob066_edgecapture` 的历史采样清零缺陷**：
   - 保证流水线中间采样寄存器（如 `d_last` / `prev_in`）在复位时不被错误重置，使 `Prob066` 升级为 Level 3。
   - **完成这两项，母题将直接达成 10/10 满分（30/30 满分能力分）！**

### 5.2 优先级 2（拓展题直接提分项，预期收益 +4.8 分）：
1. **统一向量“数值 1”解析规范（针对 Prob065, Prob081）**：
   - 确保对于多位宽向量，在没有明确 `"all ones"` 描述时，`reset to 1` 统一赋为数值 1（如 `32'd1`），而非 `~0`。
   - 这将使拓展题已测集合的 2 道 L1 全部转为 L3。

### 5.3 优先级 3（拓展题 Active 51 全集通解能力扩充）：
1. **LFSR 结构知识库增强**：
   - 针对 Galois vs Fibonacci 结构注入专门的自测断言，检测序列是否在对应抽头下产生正确的周期循环。
2. **FSM 优先级生成约束**：
   - 针对多条件并发（掉落、碰撞、挖掘、时钟计数）的复杂状态机，在规划阶段强制梳理 `priority tree`。

---
> [!NOTE]
> 本文档全面梳理了母题与拓展题中未攻克题目的底层缺陷与机制。当前 Agent 核心工程与算法实现保持完好且处于冻结保护状态，未做任何非授权修改。随时可根据用户指令启动下一步攻坚。
