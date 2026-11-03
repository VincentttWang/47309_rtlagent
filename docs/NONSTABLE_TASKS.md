# 非稳定通过题目（18 道）

> **来源**：题干与译文中英文取自 `AMD2026/standard_data/verilog-eval/PROBLEMS_CN.md`，等级数据取自本仓库 `grading/` 第 1、2 轮的逐题判级 JSON。
> **范围**：VerilogEval 145 题自测集里，low 两轮**没能都判 L3** 的 18 道。其余 127 道两轮都是 L3。

**关于「跑过几次」**：这 18 道在封存代码上一共跑过 3 次——low 两轮加 off 一轮。2026-10 中旬那次「23 题 × 5 次」的稳定性实验没有记录题号，115 次的逐次等级也没留存，无法并入本表，所以每题下面只有这 3 次的结果。

| 代号 | 日期 | 目录 | 配置 |
|---|---|---|---|
| low 主表 | 2026-11-01 | `low2_145agent` | thinking=low，封存版 `run.sh` |
| low 复跑 | 2026-10-31 | `cxd_145agent` | thinking=low，前一版 `run.sh` |
| off | 2026-10-31 | `off_145agent` | thinking=off，封存版 `run.sh` |

等级含义：`L3` = 编译、仿真、综合全通过；`L1` = 编译与精化通过但行为不对（或行为未验证）；`L0` = 编译就失败。本表 18 道无 L0。括号内是仿真失配数 / 采样向量数。

## 汇总

| # | 题号 | 名称 | 难度 | low 主表 | low 复跑 | off | L3 次数 |
|---|---|---|---|---|---|---|---|
| 063 | [Prob063_review2015_shiftcount](#prob063_review2015_shiftcount) | 4位带减法功能的移位寄存器 | ⭐⭐⭐ 提高 | L1 | L1 | L1 | 0/3 |
| 089 | [Prob089_ece241_2014_q5a](#prob089_ece241_2014_q5a) | 单输入单输出串行补码转换器（Moore机） | ⭐⭐⭐ 提高 | L1 | L1 | L1 | 0/3 |
| 115 | [Prob115_shift18](#prob115_shift18) | 64位带符号算术移位寄存器 | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 123 | [Prob123_bugs_addsubz](#prob123_bugs_addsubz) | 代码Bug修复：带零标志的加减法器 | ⭐⭐⭐ 提高 | L1 | L1 | L1 | 0/3 |
| 133 | [Prob133_2014_q3fsm](#prob133_2014_q3fsm) | 周期窗口统计控制状态机 | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 137 | [Prob137_fsm_serial](#prob137_fsm_serial) | 标准串口接收器状态机（UART Receiver） | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 139 | [Prob139_2013_q2bfsm](#prob139_2013_q2bfsm) | 多阶段复杂控制有限状态机 | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 145 | [Prob145_circuit8](#prob145_circuit8) | 波形反推时序电路（电路8） | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 147 | [Prob147_circuit10](#prob147_circuit10) | 波形反推单比特记忆时序电路（电路10） | ⭐⭐⭐⭐ 进阶 | L1 | L1 | L1 | 0/3 |
| 155 | [Prob155_lemmings4](#prob155_lemmings4) | 旅鼠游戏终极版：高空坠落致死（Splatter判定） | ⭐⭐⭐⭐⭐ 综合挑战 | L1 | L1 | L1 | 0/3 |
| 064 | [Prob064_vector3](#prob064_vector3) | 多向量拼接与格式重组 | ⭐⭐ 基础 | L1 | L1 | L3 | 1/3 |
| 070 | [Prob070_ece241_2013_q2](#prob070_ece241_2013_q2) | SOP最小与或式与POS最小或与式化简 | ⭐⭐⭐ 提高 | L1 | L1 | L3 | 1/3 |
| 084 | [Prob084_ece241_2013_q12](#prob084_ece241_2013_q12) | 8x1 存储单元电路（LUT/ROM） | ⭐⭐⭐ 提高 | L1 | L1 | L3 | 1/3 |
| 086 | [Prob086_lfsr5](#prob086_lfsr5) | 5位线性反馈移位寄存器（LFSR5） | ⭐⭐⭐ 提高 | L1 | L3 | L1 | 1/3 |
| 127 | [Prob127_lemmings1](#prob127_lemmings1) | 旅鼠游戏状态机 1：行走与碰撞转向 | ⭐⭐⭐ 提高 | L1 | L1 | L3 | 1/3 |
| 129 | [Prob129_ece241_2013_q8](#prob129_ece241_2013_q8) | Mealy型序列检测状态机 | ⭐⭐⭐ 提高 | L1 | L1 | L3 | 1/3 |
| 131 | [Prob131_mt2015_q4](#prob131_mt2015_q4) | 子模块互联复合电路 | ⭐⭐ 基础 | L1 | L1 | L3 | 1/3 |
| 134 | [Prob134_2014_q3c](#prob134_2014_q3c) | 指定编码状态转移次态逻辑 | ⭐⭐⭐ 提高 | L1 | L1 | L3 | 1/3 |

十道三轮全不是 L3，八道只在 `thinking=off` 那轮过。

## 失败点分组

按逐题代码与参考实现的比对结果归类，一道题只归一类：

| 失败点 | 题数 | 题号 |
|---|---|---|
| 状态划分 / 次态逻辑错 | 7 | `Prob089/127/129/133/134/137/139` |
| 移位方向写反 | 2 | `Prob063/084` |
| 波形判读错（边沿极性、寄存器位置） | 2 | `Prob145/147` |
| 布尔化简算错 | 1 | `Prob070` |
| 位拼接分界算错 | 1 | `Prob064` |
| 复合电路写成了单个门 | 1 | `Prob131` |
| 改错题没改到 bug 上 | 1 | `Prob123` |
| 没写出候选，落接口空壳 | 1 | `Prob115` |
| 抽头位置多算一处，偶发 | 1 | `Prob086` |
| 大型多状态交互 | 1 | `Prob155` |

## 修复轮没有覆盖到这 18 道

全量 145 题里只有 9 道跑过修复轮，136 道是 0 轮。这 18 道的终止原因分三类：

| 终止原因 | 题数 | 含义 |
|---|---|---|
| `behavior_unverified` | 14 | 通用路径题面里抽不出可执行的测试台，判成"行为未验证"，不满足"可复现且可定位"的修复前提，一次生成就定型 |
| `invalid_edit_retries_exhausted` | 1 | `Prob115`，编辑重试耗尽，写接口空壳 |
| 未标记，修复 1–2 轮 | 3 | `Prob131/145/147`，走结构分支，有测试台，修过仍不过 |

所以这 18 道是两类问题：14 道**没有机会改**，3 道**改了没用**。前者是流程覆盖不到，后者才是能力边界。

## 一、三轮都不是 L3（10 道）

<a id="prob063_review2015_shiftcount"></a>

### 063. Prob063_review2015_shiftcount - 4位带减法功能的移位寄存器

> **三轮结果**：low 主表（11-01）`L1` 1886/2071　·　low 复跑（10-31）`L1` 1886/2071　·　off（10-31）`L1` 1886/2071

#### 失败原因

**移位方向写反**。题面写 "shifted in most-significant-bit first"，模型读成"数据送进 MSB 位"，写成右移；参考是左移、数据从 LSB 进。

```verilog
参考  q <= { q[2:0], data };      模型  q <= { data, q[3:1] };
```

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：移位寄存器与计数器

#### 英文原文

```text
Build a four-bit shift register that also acts as a down counter. Data is
shifted in most-significant-bit first when shift_ena is 1. The number
currently in the shift register is decremented when count_ena is 1. Since
the full system doesn't ever use shift_ena and count_ena together, it
does not matter what your circuit does if both control inputs are 1 (This
mainly means that it doesn't matter which case gets higher priority).
```

#### 中文翻译

构建一个同时兼作递减计数器的 4 位移位寄存器。当 shift_ena 为 1 时，数据以最高有效位（MSB）优先的方式移入。当 count_ena 为 1 时，当前移位寄存器中的数值递减。由于完整系统绝不会同时使用 shift_ena 和 count_ena，因此如果两个控制输入均为 1，你的电路执行何种操作无关紧要（这主要意味着哪种情况具有更高优先级并不重要）。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input shift_ena,
  input count_ena,
  input data,
  output reg [3:0] q
);
```

---

<a id="prob089_ece241_2014_q5a"></a>

### 089. Prob089_ece241_2014_q5a - 单输入单输出串行补码转换器（Moore机）

> **三轮结果**：low 主表（11-01）`L1` 211/436　·　low 复跑（10-31）`L1` 210/436　·　off（10-31）`L1` 210/436

#### 失败原因

**状态数不够**。参考是 3 态 Moore 机（A/B/C），模型压成 1 位 `carry`，输出写成 `~x ^ carry`。序列的两级前缀被合并成一级，后半段的输出时序随之错。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
You are to design a one-input one-output serial 2's complementer Moore
state machine. The input (x) is a series of bits (one per clock cycle)
beginning with the least-significant bit of the number, and the output
(Z) is the 2's complement of the input. The machine will accept input
numbers of arbitrary length. The circuit requires a positive edge
triggered asynchronous reset. The conversion begins when Reset is
released and stops when Reset is asserted.
```

#### 中文翻译

你将要设计一个单输入单输出的串行 2 的补码求取 Moore 状态机。输入（x）是一串比特流（每个时钟周期 1 位），从数值的最低有效位开始输入，输出（Z）是输入的 2 的补码。该状态机接收任意长度的输入数值。电路需要一个上升沿触发的异步复位。转换在 Reset 释放时开始，在 Reset 置有效时停止。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input areset,
  input x,
  output z
);
```

---

<a id="prob115_shift18"></a>

### 115. Prob115_shift18 - 64位带符号算术移位寄存器

> **三轮结果**：low 主表（11-01）`L1` 4036/4041　·　low 复跑（10-31）`L1` 4036/4041　·　off（10-31）`L1` 3036/4041

#### 失败原因

**没写出候选，落成接口空壳**。`solution.v` 只有 9 行端口声明、0 条逻辑语句。终止原因是 `invalid_edit_retries_exhausted`——模型连续给出无法应用的编辑，重试耗尽后走了保底路径，不是逻辑算错。

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：移位寄存器

#### 英文原文

```text
Build a 64-bit arithmetic shift register, with synchronous load. The
shifter can shift both left and right, and by 1 or 8 bit positions,
selected by "amount." Assume the right shit is an arithmetic right shift.

Signals are defined as below:

  (1) load: Loads shift register with data[63:0] instead of shifting.
       Active high.
  (2) ena: Chooses whether to shift. Active high.
  (3) amount: Chooses which direction and how much to shift.
      (a) 2'b00: shift left by 1 bit.
      (b) 2'b01: shift left by 8 bits.
      (c) 2'b10: shift right by 1 bit.
      (d) 2'b11: shift right by 8 bits.
  (4) q: The contents of the shifter.
```

#### 中文翻译

构建一个 64 位算术移位寄存器，带有同步加载。该移位器可以向左和向右移位，并由 "amount" 选择移位 1 位或 8 位位置。假定右移为算术右移。

信号定义如下：
(1) load：将 data[63:0] 加载到移位寄存器中，而不是移位。高电平有效。
(2) ena：选择是否进行移位。高电平有效。
(3) amount：选择移位方向和移位量：
- (a) 2'b00：左移 1 位；
- (b) 2'b01：左移 8 位；
- (c) 2'b10：右移 1 位；
- (d) 2'b11：右移 8 位。
(4) q：移位器的内容。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input load,
  input ena,
  input [1:0] amount,
  input [63:0] data,
  output reg [63:0] q
);
```

---

<a id="prob123_bugs_addsubz"></a>

### 123. Prob123_bugs_addsubz - 代码Bug修复：带零标志的加减法器

> **三轮结果**：low 主表（11-01）`L1` 109/118　·　low 复跑（10-31）`L1` 109/118　·　off（10-31）`L1` 109/118

#### 失败原因

**修错了地方**。原 bug 是 `if (~out)`：8 位按位取反，只有 `out == 8'hFF` 时为真，应改成 `out == 0`。模型只补了 `else` 分支，判断条件原样留着。

```verilog
参考  result_is_zero = (out == 0);
模型  if (~out) result_is_zero = 1; else result_is_zero = 0;
```

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：代码调试与排错

#### 英文原文

```text
The following adder-subtractor with zero flag doesn't work. Fix the
bug(s).

  synthesis verilog_input_version verilog_2001
  module top_module (
      input do_sub,
      input [7:0] a,
      input [7:0] b,
      output reg [7:0] out,
      output reg result_is_zero
  );

      always @(*) begin
          case (do_sub)
            0: out = a+b;
            1: out = a-b;
          endcase

          if (~out)
              result_is_zero = 1;
      end

  endmodule
```

#### 中文翻译

以下带有零标志位的加减法器无法正常工作。请修复其中的 bug。

#### 模块接口

```systemverilog
module TopModule(
  input do_sub,
  input [7:0] a,
  input [7:0] b,
  output reg [7:0] out,
  output reg result_is_zero
);
```

---

<a id="prob133_2014_q3fsm"></a>

### 133. Prob133_2014_q3fsm - 周期窗口统计控制状态机

> **三轮结果**：low 主表（11-01）`L1` 246/1414　·　low 复跑（10-31）`L1` 246/1414　·　off（10-31）`L1` 230/1414

#### 失败原因

**用计数器近似替代状态枚举**。参考把 4 拍窗口展开成 8 个状态（B/C 加 S10/S11/S20/S21/S22）；模型用 5 个状态加 2 位计数器累加，窗口起止与 `z` 的输出时刻对不齐。

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
Consider a finite state machine with inputs s and w. Assume that the FSM
begins in a reset state called A, as depicted below. The FSM remains in
state A as long as s = 0, and it moves to state B when s = 1. Once in
state B the FSM examines the value of the input w in the next three clock
cycles. If w = 1 in exactly two of these clock cycles, then the FSM has
to set an output z to 1 in the following clock cycle. Otherwise z has to
be 0. The FSM continues checking w for the next three clock cycles, and
so on. Use as few states as possible. Note that the s input is used only
in state A, so you need to consider just the w input. Assume reset is
active high synchronous.
```

#### 中文翻译

考虑一个具有输入 s 和 w 的有限状态机。假定状态机从名为 A 的复位状态开始，如下所示。只要 s = 0，状态机就保持在状态 A；当 s = 1 时，它转移到状态 B。一旦进入状态 B，状态机将在接下来的三个时钟周期内检查输入 w 的值。如果在这三个时钟周期中恰好有两个周期满足 w = 1，则状态机必须在随后的时钟周期中将输出 z 置为 1。否则 z 必须为 0。状态机随后继续检查接下来三个时钟周期的 w，依此类推。使用尽可能少的状态。注意 s 输入仅在状态 A 中使用，因此之后你只需考虑 w 输入。假定复位为高电平有效同步复位。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input reset,
  input s,
  input w,
  output reg z
);
```

---

<a id="prob137_fsm_serial"></a>

### 137. Prob137_fsm_serial - 标准串口接收器状态机（UART Receiver）

> **三轮结果**：low 主表（11-01）`L1` 72/905　·　low 复跑（10-31）`L1` 72/905　·　off（10-31）`L1` 70/905

#### 失败原因

**采样点与起始位错开一拍**。模型排了 11 个状态（IDLE → 8 个数据位 → STOP → WAIT），起始位之后紧接着采样第一个数据位；失配 72/905（8%），集中在帧边界。

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：通信协议与状态机

#### 英文原文

```text
In many (older) serial communications protocols, each data byte is sent
along with a start bit and a stop bit, to help the receiver delimit bytes
from the stream of bits. One common scheme is to use one start bit (0), 8
data bits, and 1 stop bit (1). The line is also at logic 1 when nothing
is being transmitted (idle). Design a finite state machine that will
identify when bytes have been correctly received when given a stream of
bits. It needs to identify the start bit, wait for all 8 data bits, then
verify that the stop bit was correct. If the stop bit does not appear
when expected, the FSM must wait until it finds a stop bit before
attempting to receive the next byte. Include a active-high synchronous
reset. Note that the serial protocol sends the least significant bit
first.
```

#### 中文翻译

在许多（较早的）串行通信协议中，每个数据字节都会与一个起始位和一个停止位一起发送，以帮助接收器从比特流中界定字节。一种常见的方案是使用一个起始位（0）、8 个数据位和一个停止位（1）。当没有任何内容传输时（空闲），线路也处于逻辑 1。设计一个有限状态机，在给定比特流时识别字节何时被正确接收。它需要识别起始位，等待所有 8 个数据位，然后验证停止位是否正确。如果停止位未在预期时出现，状态机必须一直等待，直到找到一个停止位，然后才尝试接收下一个字节。包含一个高电平有效同步复位。注意该串行协议最先发送最低有效位（LSB）。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input in,
  input reset,
  output done
);
```

---

<a id="prob139_2013_q2bfsm"></a>

### 139. Prob139_2013_q2bfsm - 多阶段复杂控制有限状态机

> **三轮结果**：low 主表（11-01）`L1` 78/1002　·　low 复跑（10-31）`L1` 78/1002　·　off（10-31）`L1` 60/1002

#### 失败原因

**多阶段时序差拍**。模型 9 个状态，`f` / `g` 的置位与保持时机与规格不一致，失配 78/1002（7.8%），不是全错而是边沿对齐有偏差。

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
Consider a finite state machine that is used to control some type of
motor. The FSM has inputs x and y, which come from the motor, and
produces outputs f and g, which control the motor. There is also a clock
input called clk and a reset input (synchronous, active low) called
resetn. The FSM has to work as follows. As long as the reset input is
asserted, the FSM stays in a beginning state, called state A. When the
reset signal is de-asserted, then after the next clock edge the FSM has
to set the output f to 1 for one clock cycle. Then, the FSM has to
monitor the x input. When x has produced the values 1, 0, 1 in three
successive clock cycles, then g should be set to 1 on the following clock
cycle. While maintaining g = 1 the FSM has to monitor the y input. If y
has the value 1 within at most two clock cycles, then the FSM should
maintain g = 1 permanently (that is, until reset). But if y does not
become 1 within two clock cycles, then the FSM should set g = 0
permanently (until reset).
```

#### 中文翻译

考虑一个用于控制某种类型电机的有限状态机。该状态机具有来自电机的输入 x 和 y，并产生控制电机的输出 f 和 g。此外还有一个名为 clk 的时钟输入和一个名为 resetn 的复位输入（同步，低电平有效）。状态机的工作流程如下：只要复位输入被置有效，状态机就保持在名为状态 A 的起始状态。当复位信号去使能（释放）后，在下一个时钟边沿之后，状态机必须将输出 f 置为 1 持续一个时钟周期。然后，状态机必须监测 x 输入。当 x 在连续三个时钟周期内依次产生数值 1, 0, 1 时，g 应在随后的时钟周期被置为 1。在保持 g = 1 的同时，状态机必须监测 y 输入。如果 y 在至多两个时钟周期内出现数值 1，则状态机应永久保持 g = 1（即直至下一次复位）。但如果 y 在两个时钟周期内未变为 1，则状态机应永久将 g 置为 0（直至下一次复位）。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input resetn,
  input x,
  input y,
  output f,
  output g
);
```

---

<a id="prob145_circuit8"></a>

### 145. Prob145_circuit8 - 波形反推时序电路（电路8）

> **三轮结果**：low 主表（11-01）`L1` 144/240　·　low 复跑（10-31）`L1` 144/240　·　off（10-31）`L1` 181/240

#### 失败原因

**边沿极性和锁存行为都错**。参考在 `negedge clock` 取样，`p` 在 clock 为高时透明（锁存）、为低时保持；模型用了 `posedge`，且 `p = clock ? a : q`，clock 低时给出的是 `q` 而不是保持。

```verilog
参考  always @(negedge clock) q <= a;    always @(*) if (clock) p = a;
模型  always_ff @(posedge clock) q <= a; assign p = clock ? a : q;
```

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：代码调试与逆向分析

#### 英文原文

```text
This is a sequential circuit. Read the simulation waveforms to determine
what the circuit does, then implement it.

  time   clock  a   p   q
  0ns    0      0   x   x
  5ns    0      0   x   x
  10ns   0      0   x   x
  15ns   0      0   x   x
  20ns   0      0   x   x
  25ns   1      0   0   x
  30ns   1      0   0   x
  35ns   1      0   0   x
  40ns   1      0   0   x
  45ns   1      0   0   x
  50ns   1      0   0   x
  55ns   0      0   0   0
  60ns   0      0   0   0
  65ns   0      0   0   0
  70ns   0      1   0   0
  75ns   0      0   0   0
  80ns   0      1   0   0
  85ns   1      0   0   0
  90ns   1      1   1   0
  95ns   1      0   0   0
  100ns  1      1   1   0
  105ns  1      0   0   0
  110ns  1      1   1   0
  115ns  0      0   1   1
  120ns  0      1   1   1
  125ns  0      0   1   1
  130ns  0      1   1   1
  135ns  0      0   1   1
  140ns  0      0   1   1
  145ns  1      0   0   1
  150ns  1      0   0   1
  155ns  1      0   0   1
  160ns  1      0   0   1
  165ns  1      1   1   1
  170ns  1      0   0   1
  175ns  0      1   0   0
  180ns  0      0   0   0
  185ns  0      1   0   0
  190ns  0      0   0   0
```

#### 中文翻译

这是一个时序电路。阅读仿真波形以确定该电路的功能，然后实现它。

#### 模块接口

```systemverilog
module TopModule(
  input clock,
  input a,
  output reg p,
  output reg q
);
```

---

<a id="prob147_circuit10"></a>

### 147. Prob147_circuit10 - 波形反推单比特记忆时序电路（电路10）

> **三轮结果**：low 主表（11-01）`L1` 229/232　·　low 复跑（10-31）`L1` 229/232　·　off（10-31）`L1` 24/232

#### 失败原因

**寄存器的输入取错**。参考 `state`（即 `c`）是 `a&b | a&c | b&c` 的寄存器，`q = a^b^c`；模型把 `state` 接成了 `q`，`q` 又用 `state` 去算，形成自反馈。

```verilog
参考  c <= a&b | a&c | b&c;   q = a^b^c;   state = c;
模型  state <= q;             q = a^b^state;
```

**难度**：⭐⭐⭐⭐ 进阶 (Level 4)　　**考点**：代码调试与逆向分析

#### 英文原文

```text
This is a sequential circuit. The circuit consists of combinational logic
and one bit of memory (i.e., one flip-flop). The output of the flip-flop
has been made observable through the output state.

  Read the simulation waveforms to determine what the circuit does, then implement it.

  time            clk             a               b               state           q
  0ns             0               1               x               x               x
  5ns             1               1               x               x               x
  10ns            0               0               0               x               x
  15ns            1               0               0               0               0
  20ns            0               0               0               0               0
  25ns            1               0               0               0               0
  30ns            0               0               0               0               0
  35ns            1               0               0               0               0
  40ns            0               0               0               0               0
  45ns            1               0               1               0               1
  50ns            0               0               1               0               1
  55ns            1               1               0               0               1
  60ns            0               1               0               0               1
  65ns            1               1               1               0               0
  70ns            0               1               1               0               0
  75ns            1               0               0               1               1
  80ns            0               0               0               1               1
  85ns            1               1               1               0               0
  90ns            0               1               1               0               0
  95ns            1               1               1               1               1
  100ns           0               1               1               1               1
  105ns           1               1               1               1               1
  110ns           0               1               1               1               1
  115ns           1               1               0               1               0
  120ns           0               1               0               1               0
  125ns           1               0               1               1               0
  130ns           0               0               1               1               0
  135ns           1               0               0               1               1
  140ns           0               0               0               1               1
  145ns           1               0               0               0               0
  150ns           0               0               0               0               0
  155ns           1               0               0               0               0
  160ns           0               0               0               0               0
  165ns           1               0               0               0               0
  170ns           0               0               0               0               0
  175ns           1               0               0               0               0
  180ns           0               0               0               0               0
  185ns           1               0               0               0               0
  190ns           0               0               0               0               0
```

#### 中文翻译

这是一个时序电路。该电路包含组合逻辑和一个比特的存储单元（即一个触发器）。触发器的输出已通过输出 state 变为可观测的。

阅读仿真波形以确定该电路的功能，然后实现它。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input a,
  input b,
  output q,
  output state
);
```

---

<a id="prob155_lemmings4"></a>

### 155. Prob155_lemmings4 - 旅鼠游戏终极版：高空坠落致死（Splatter判定）

> **三轮结果**：low 主表（11-01）`L1` 202/1003　·　low 复跑（10-31）`L1` 202/1003　·　off（10-31）`L1` 76/1003

#### 失败原因

**7 状态加 5 位坠落计数，splat 判定对不上**。模型的状态集（左右行走 / 左右坠落 / 左右挖掘 / splat）是完整的，但坠落计数的阈值与规格（坠落超过 20 拍摔死）不对齐，失配 202/1003（20%）。

**难度**：⭐⭐⭐⭐⭐ 综合挑战 (Level 5)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
The game Lemmings involves critters with fairly simple brains. So simple
that we are going to model it using a finite state machine. In the
Lemmings' 2D world, Lemmings can be in one of two states: walking left
(walk_left is 1) or walking right (walk_right is 1). It will switch
directions if it hits an obstacle. In particular, if a Lemming is bumped
on the left (by receiving a 1 on bump_left), it will walk right. If it's
bumped on the right (by receiving a 1 on bump_right), it will walk left.
If it's bumped on both sides at the same time, it will still switch
directions.

In addition to walking left and right and changing direction when bumped,
when ground=0, the Lemming will fall and say ""aaah!"". When the ground
reappears (ground=1), the Lemming will resume walking in the same
direction as before the fall. Being bumped while falling does not affect
the walking direction, and being bumped in the same cycle as ground
disappears (but not yet falling), or when the ground reappears while
still falling, also does not affect the walking direction.

In addition to walking and falling, Lemmings can sometimes be told to do
useful things, like dig (it starts digging when dig=1). A Lemming can dig
if it is currently walking on ground (ground=1 and not falling), and will
continue digging until it reaches the other side (ground=0). At that
point, since there is no ground, it will fall (aaah!), then continue
walking in its original direction once it hits ground again. As with
falling, being bumped while digging has no effect, and being told to dig
when falling or when there is no ground is ignored. (In other words, a
walking Lemming can fall, dig, or switch directions. If more than one of
these conditions are satisfied, fall has higher precedence than dig,
which has higher precedence than switching directions.)

Although Lemmings can walk, fall, and dig, Lemmings aren't invulnerable.
If a Lemming falls for too long then hits the ground, it can splatter. In
particular, if a Lemming falls for more than 20 clock cycles then hits
the ground, it will splatter and cease walking, falling, or digging (all
4 outputs become 0), forever (Or until the FSM gets reset). There is no
upper limit on how far a Lemming can fall before hitting the ground.
Lemmings only splatter when hitting the ground; they do not splatter in
mid-air.

Implement a Moore state machine that models this behaviour. areset is
positive edge triggered asynchronous reseting the Lemming machine to walk
left.
```

#### 中文翻译

游戏《旅鼠》（Lemmings）涉及大脑相当简单的小生物。其简单程度足以让我们使用有限状态机对其进行建模。在旅鼠的二维世界中，旅鼠可以处于两种状态之一：向左走（walk_left 为 1）或向右走（walk_right 为 1）。如果撞到障碍物，它将改变方向。具体而言，如果旅鼠左侧被撞（bump_left 收到 1），它将向右走。如果右侧被撞（bump_right 收到 1），它将向左走。如果两侧同时被撞，它仍然会改变方向。

除了向左和向右行走以及碰撞时改变方向之外，当 ground=0 时，旅鼠将坠落并喊出 "aaah!"。当地面重新出现时（ground=1），旅鼠将恢复沿坠落前的相同方向继续行走。在坠落过程中被碰撞不会影响行走方向；在地面消失的同一时钟周期被碰撞（但尚未坠落），或在仍处于坠落状态而地面重新出现的周期被碰撞，也均不影响行走方向。

除了行走和坠落之外，有时可以命令旅鼠做一些有用的事情，例如挖掘（当 dig=1 时开始挖掘）。如果旅鼠当前正在地面上行走（ground=1 且未处于坠落状态），它就可以挖掘，并将持续挖掘直到到达另一侧（ground=0）。在那个时刻，由于没有地面，它将坠落（aaah!），一旦再次接触地面，就会沿其原始方向继续行走。与坠落一样，挖掘时被碰撞没有任何影响，而在坠落时或没有地面时被命令挖掘将被忽略。（换言之，一只行走的旅鼠可以坠落、挖掘或改变方向。如果满足其中一个以上的条件，坠落的优先级高于挖掘，挖掘的优先级高于改变方向。）

尽管旅鼠能够行走、坠落和挖掘，但旅鼠并非刀枪不入。如果旅鼠坠落时间过长随后着地，它会摔成肉泥（splatter）。具体而言，如果旅鼠坠落超过 20 个时钟周期后着地，它将摔成肉泥并不再行走、坠落或挖掘（所有 4 个输出均变为 0），永久保持该状态（直到状态机被复位）。旅鼠在着地前可以坠落多长周期没有上限。旅鼠仅在撞击地面时才会摔碎，它们不会在半空中摔碎。

实现一个模拟该行为的 Moore 状态机。areset 是上升沿触发的异步复位，将旅鼠状态机复位为向左走。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input areset,
  input bump_left,
  input bump_right,
  input ground,
  input dig,
  output walk_left,
  output walk_right,
  output aaah,
  output digging
);
```

---

## 二、只在 off 轮为 L3（8 道）

<a id="prob064_vector3"></a>

### 064. Prob064_vector3 - 多向量拼接与格式重组

> **三轮结果**：low 主表（11-01）`L1` 115/126　·　low 复跑（10-31）`L1` 115/126　·　off（10-31）`L3` 0/126

#### 失败原因

**30 位拼接的分界算错**。`w`、`x` 与参考一致，`y`、`z` 错：参考 `y = {d[3:0], e[4:1]}`（8 位），模型写 `{d[3:0], e, f[4]}`（10 位）；参考 `z = {e[0], f, 2'b11}`，模型写 `{f[3:0], 2'b11}`（6 位）。

**难度**：⭐⭐ 基础 (Level 2)　　**考点**：向量与总线操作

#### 英文原文

```text
Given several input vectors, concatenate them together then split them up
into several output vectors. There are six 5-bit input vectors: a, b, c,
d, e, and f, for a total of 30 bits of input. There are four 8-bit output
vectors: w, x, y, and z, for 32 bits of output. The output should be a
concatenation of the input vectors followed by two 1 bits (the two 1 bits
should be in the LSB positions).
```

#### 中文翻译

给定若干输入向量，将它们拼接在一起，然后再将它们拆分为若干输出向量。共有六个 5 位输入向量：a、b、c、d、e 和 f，总计 30 位输入。共有四个 8 位输出向量：w、x、y 和 z，总计 32 位输出。输出应为输入向量的拼接并在末尾紧跟两个 1 比特（这两个 1 比特应位于最低有效位 LSB 的位置）。

#### 模块接口

```systemverilog
module TopModule (
  input [4:0] a,
  input [4:0] b,
  input [4:0] c,
  input [4:0] d,
  input [4:0] e,
  input [4:0] f,
  output [7:0] w,
  output [7:0] x,
  output [7:0] y,
  output [7:0] z
);
```

---

<a id="prob070_ece241_2013_q2"></a>

### 070. Prob070_ece241_2013_q2 - SOP最小与或式与POS最小或与式化简

> **三轮结果**：low 主表（11-01）`L1` 62/107　·　low 复跑（10-31）`L1` 42/107　·　off（10-31）`L3` 0/107

#### 失败原因

**化简多了与项**。参考 `out_sop = c&d | ~a&~b&c`，模型写 `~b&c | c&d | a&b`，多出的 `a&b` 把 m13（应为 0）算成 1。代码注释里还把 15 同时当成最小项和最大项。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：卡诺图与组合逻辑化简

#### 英文原文

```text
A single-output digital system with four inputs (a,b,c,d) generates a
logic-1 when 2, 7, or 15 appears on the inputs, and a logic-0 when 0, 1,
4, 5, 6, 9, 10, 13, or 14 appears. The input conditions for the numbers
3, 8, 11, and 12 never occur in this system. For example, 7 corresponds
to a,b,c,d being set to 0,1,1,1, respectively. Determine the output
out_sop in minimum sum-of-products form, and the output out_pos in
minimum product-of-sums form.
```

#### 中文翻译

一个具有四个输入 (a,b,c,d) 的单输出数字系统，当输入出现 2、7 或 15 时产生逻辑 1；当出现 0、1、4、5、6、9、10、13 或 14 时产生逻辑 0。数字 3、8、11 和 12 的输入条件在该系统中绝不会出现。例如，7 对应于 a,b,c,d 分别设置为 0,1,1,1。确定最小与或式（sum-of-products）形式的输出 out_sop，以及最小或与式（product-of-sums）形式的输出 out_pos。

#### 模块接口

```systemverilog
module TopModule (
  input a,
  input b,
  input c,
  input d,
  output out_sop,
  output out_pos
);
```

---

<a id="prob084_ece241_2013_q12"></a>

### 084. Prob084_ece241_2013_q12 - 8x1 存储单元电路（LUT/ROM）

> **三轮结果**：low 主表（11-01）`L1` 263/530　·　low 复跑（10-31）`L1` 263/530　·　off（10-31）`L3` 0/530

#### 失败原因

**移位方向写反，与 `Prob063` 同一类**。

```verilog
参考  q  <= { q[6:0], S };        模型  Q <= { S, Q[7:1] };
```

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：综合逻辑设计与时序应用

#### 英文原文

```text
In this question, you will design a circuit for an 8x1 memory, where
writing to the memory is accomplished by shifting-in bits, and reading is
"random access", as in a typical RAM. You will then use the circuit to
realize a 3-input logic function. First, create an 8-bit shift register
with 8 D-type flip-flops. Label the flip-flop outputs from Q[0]...Q[7].
The shift register input should be called S, which feeds the input of
Q[0] (MSB is shifted in first). The enable input is synchronous active
high and controls whether to shift. Extend the circuit to have 3
additional inputs A,B,C and an output Z. The circuit's behaviour should
be as follows: when ABC is 000, Z=Q[0], when ABC is 001, Z=Q[1], and so
on. Your circuit should contain ONLY the 8-bit shift register, and
multiplexers.
```

#### 中文翻译

在本题中，你将为一个 8x1 存储器设计电路，其中向存储器写入是通过移入比特来完成的，而读取则是“随机访问”（与典型 RAM 类似）。随后你将使用该电路实现一个 3 输入逻辑函数。首先，使用 8 个 D 型触发器创建一个 8 位移位寄存器。将触发器输出标记为 Q[0]...Q[7]。移位寄存器输入应称为 S，馈入 Q[0] 的输入端（最高有效位 MSB 最先移入）。enable 输入是同步高电平有效，控制是否进行移位。扩展该电路以包含 3 个额外输入 A、B、C 和一个输出 Z。该电路的行为应如下：当 ABC 为 000 时，Z=Q[0]；当 ABC 为 001 时，Z=Q[1]，依此类推。你的电路应仅包含 8 位移位寄存器和多路选择器。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input enable,
  input S,
  input A,
  input B,
  input C,
  output reg Z
);
```

---

<a id="prob086_lfsr5"></a>

### 086. Prob086_lfsr5 - 5位线性反馈移位寄存器（LFSR5）

> **三轮结果**：low 主表（11-01）`L1` 4292/4443　·　low 复跑（10-31）`L3` 0/4443　·　off（10-31）`L1` 4282/4443

#### 失败原因

**多算了一个抽头**。参考的次态只有第 4 位和第 2 位带抽头（`q_next[4]=q[0]`、`q_next[2]^=q[0]`），模型给第 0 位也加了异或（`q[0] <= q[1] ^ q[0]`），应直接 `q[0] <= q[1]`。low 复跑那轮写对了（失配 0）。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：移位寄存器与序列生成

#### 英文原文

```text
A linear feedback shift register is a shift register usually with a few
XOR gates to produce the next state of the shift register. A Galois LFSR
is one particular arrangement that shifts right, where a bit position with
a "tap" is XORed with the LSB output bit (q[0]) to produce its next value,
while bit positions without a tap shift right unchanged. If the taps positions
are carefully chosen, the LFSR can be made to be "maximum-length". A maximum-length
LFSR of n bits cycles through 2**n-1 states before repeating (the all-zero state is
never reached). Build a 5-bit maximal-length Galois LFSR with taps at bit
positions 5 and 3. The active-high synchronous reset should reset the
LFSR output to 1.
```

#### 中文翻译

线性反馈移位寄存器通常是一种带有少量异或门的移位寄存器，用于产生移位寄存器的次态。伽罗瓦（Galois）LFSR 是一种向右移位的特定结构，其中带有“抽头”（tap）的位位置与最低有效位输出（q[0]）进行异或以产生其下一个值，而没有抽头的位位置则直接右移不变。如果精心选择抽头位置，可以使 LFSR 成为“最大长度”（maximum-length）。一个 n 位的最大长度 LFSR 在循环重复之前会遍历 2**n-1 个状态（全零状态永远不会到达）。构建一个 5 位最大长度的伽罗瓦 LFSR，抽头位于比特位置 5 和 3。高电平有效同步复位应将 LFSR 输出复位为 1。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input reset,
  output reg [4:0] q
);
```

---

<a id="prob127_lemmings1"></a>

### 127. Prob127_lemmings1 - 旅鼠游戏状态机 1：行走与碰撞转向

> **三轮结果**：low 主表（11-01）`L1` 9/229　·　low 复跑（10-31）`L1` 9/229　·　off（10-31）`L3` 0/229

#### 失败原因

**与参考几乎一致**。都是 2 个状态、转移条件相同，只在 9/229 个采样点上不同——18 道里最接近的一道，属边界情形（复位后首拍、或两路 bump 同时有效），不是主干逻辑错。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
The game Lemmings involves critters with fairly simple brains. So simple
that we are going to model it using a finite state machine. In the
Lemmings' 2D world, Lemmings can be in one of two states: walking left
(walk_left is 1) or walking right (walk_right is 1). It will switch
directions if it hits an obstacle. In particular, if a Lemming is bumped
on the left (by receiving a 1 on bump_left), it will walk right. If it's
bumped on the right (by receiving a 1 on bump_right), it will walk left.
If it's bumped on both sides at the same time, it will still switch
directions. Implement a Moore state machine with two states, two inputs,
and one output (internal to the module) that models this behaviour.
areset is positive edge triggered asynchronous reseting the Lemming
machine to walk left.
```

#### 中文翻译

游戏《旅鼠》（Lemmings）涉及大脑相当简单的小生物。其简单程度足以让我们使用有限状态机对其进行建模。在旅鼠的二维世界中，旅鼠可以处于两种状态之一：向左走（walk_left 为 1）或向右走（walk_right 为 1）。如果撞到障碍物，它将改变方向。具体而言，如果旅鼠左侧被撞（bump_left 收到 1），它将向右走。如果右侧被撞（bump_right 收到 1），它将向左走。如果两侧同时被撞，它仍然会改变方向。实现一个具有两个状态、两个输入和一个输出（模块内部）的 Moore 状态机来模拟此行为。areset 是上升沿触发的异步复位，将旅鼠状态机复位为向左走。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input areset,
  input bump_left,
  input bump_right,
  output walk_left,
  output walk_right
);
```

---

<a id="prob129_ece241_2013_q8"></a>

### 129. Prob129_ece241_2013_q8 - Mealy型序列检测状态机

> **三轮结果**：low 主表（11-01）`L1` 147/440　·　low 复跑（10-31）`L1` 147/440　·　off（10-31）`L3` 0/440

#### 失败原因

**状态数不够**。参考 3 态（S / S1 / S10），模型只有 2 态，输出写成 `(state == S1) & x`。缺了 S10，就无法区分"已经收到 10"和"只收到 1"。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
Implement a Mealy-type finite state machine that recognizes the sequence
"101" on an input signal named x. Your FSM should have an output signal,
z, that is asserted to logic-1 when the "101" sequence is detected. Your
FSM should also have a negative edge triggered asynchronous reset. You
may only have 3 states in your state machine. Your FSM should recognize
overlapping sequences.
```

#### 中文翻译

实现一个 Mealy 型有限状态机，用于在名为 x 的输入信号上识别序列 "101"。你的状态机应具有一个输出信号 z，当检测到 "101" 序列时置位为逻辑 1。你的状态机还应具有一个下降沿触发的异步复位。在你的状态机中只允许有 3 个状态。你的状态机应能识别重叠序列。

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input aresetn,
  input x,
  output reg z
);
```

---

<a id="prob131_mt2015_q4"></a>

### 131. Prob131_mt2015_q4 - 子模块互联复合电路

> **三轮结果**：low 主表（11-01）`L1` 60/200　·　low 复跑（10-31）`L1` 60/200　·　off（10-31）`L3` 0/200

#### 失败原因

**把复合电路写成了一个门**。题面描述的是两个子模块互联，参考 `z = x | ~y`，模型直接猜了一个二元运算 `z = ~(x ^ y)`（XNOR）。

**难度**：⭐⭐ 基础 (Level 2)　　**考点**：模块实例化与层次化设计

#### 英文原文

```text
Module A implements the boolean function z = (x^y) & x.

Module B can be described by the following simulation waveform:

  time  x  y  z
  0ns   0  0  1
  5ns   0  0  1
  10ns  0  0  1
  15ns  0  0  1
  20ns  0  0  1
  25ns  1  0  0
  30ns  1  0  0
  35ns  0  1  0
  40ns  0  1  0
  45ns  1  1  1
  50ns  1  1  1
  55ns  0  0  1
  60ns  0  1  0
  65ns  0  1  0
  70ns  1  1  1
  75ns  0  1  0
  80ns  0  1  0
  85ns  0  1  0
  90ns  1  0  0

Now consider a top-level that uses two A submodules and two B submodules.
The first input of all four submodules is connect to input 'x', and the
second input of all four submodules is connected to 'y'. The output of
the first A submodule is connected to a two-input OR, along with the
output of the first B submodule. The second pair of A and B submodules is
similarly connected to an AND gate. The output of the OR and the AND is
connected to an XOR, whose output is 'z'.

Implement this circuit in Verilog.
```

#### 中文翻译

模块 A 实现布尔函数 z = (x^y) & x。

模块 B 可以通过以下仿真波形来描述：

现在考虑一个使用两个 A 子模块和两个 B 子模块的顶层模块。所有四个子模块的第一个输入均连接到输入 'x'，所有四个子模块的第二个输入均连接到 'y'。第一个 A 子模块的输出与第一个 B 子模块的输出一起连接到一个两输入 OR 门。第二对 A 和 B 子模块以类似方式连接到一个 AND 门。OR 门和 AND 门的输出连接到一个 XOR 门，该 XOR 门的输出为 'z'。

在 Verilog 中实现该电路。

#### 模块接口

```systemverilog
module TopModule(
  input x,
  input y,
  output z
);
```

---

<a id="prob134_2014_q3c"></a>

### 134. Prob134_2014_q3c - 指定编码状态转移次态逻辑

> **三轮结果**：low 主表（11-01）`L1` 86/200　·　low 复跑（10-31）`L1` 86/200　·　off（10-31）`L3` 0/200

#### 失败原因

**化简式的系数错**。参考用 `case` 逐项列出（`z` 在 y=3、4 时为 1），模型写 `z = y[1] & ~y[0]`，y=3 时算出 0。

**难度**：⭐⭐⭐ 提高 (Level 3)　　**考点**：有限状态机 (FSM)

#### 英文原文

```text
Given the state-assigned table shown below, implement the logic functions
Y[0] and z.

   Present state input y[2:0] | Next state Y[2:0] when x=0, Next state Y[2:0] when x=1 | Output z
   000 | 000, 001 | 0
   001 | 001, 100 | 0
   010 | 010, 001 | 0
   011 | 001, 010 | 1
   100 | 011, 100 | 1
```

#### 中文翻译

给定下方所示的状态分配表，实现逻辑函数 Y[0] 和 z。

| 现态输入 y[2:0] | 次态 Y[2:0] (x=0), 次态 Y[2:0] (x=1) | 输出 z |
|:---:|:---:|:---:|
| 000 | 000, 001 | 0 |
| 001 | 001, 100 | 0 |
| 010 | 010, 001 | 0 |
| 011 | 001, 010 | 1 |
| 100 | 011, 100 | 1 |

#### 模块接口

```systemverilog
module TopModule(
  input clk,
  input x,
  input [2:0] y,
  output reg Y0,
  output reg z
);
```

---
