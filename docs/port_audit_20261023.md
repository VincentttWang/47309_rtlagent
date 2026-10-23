# main 分支资产盘点与移植结果

- 日期：2026-10-23
- 范围：`main`（f7eff8f）、`WYH`（afe4d9d）两个旧分支
- 目的：在 VerilogCoder 五段闭环上，判断旧代码还有什么值得拿回来

---

## 1. 结论

值得拿的只有一类东西：**题面里已经写死的确定性信息**。

1. 题面里的真值表 / 卡诺图 → 直接当 oracle，替掉模型自写的 tb。
2. 题面里的端口列表 → 锁死接口，保证至少 L1。
3. 解析这两样的代码（`understand/tables.py`、`rtl_checks.extract_port_contract`）→ 已移植并重写。

不值得拿的是当时占 4 万行的那部分：家族测试台、正则读题、契约 DSL。它们识别的是**写法**，不是行为；上一轮回归已经证明它们在变异题上归零。

## 2. 逐项评估

| 资产 | main 位置 | 规模 | 依赖 | 结论 |
| --- | --- | --- | --- | --- |
| 表格解析（真值表/卡诺图/波形/状态表） | `understand/tables.py` | 437 行 | 一个正则 | **已移植**，精简到真值表/卡诺图 218 行 |
| 布尔最小化（Quine-McCluskey + 精确覆盖） | `understand/boolmin.py` | 282 行 | 无 | **暂不移植**，理由见第 5 节 |
| 表 → 全枚举契约 / 最简契约 | `understand/table_contract.py`、`minimize.py` | 约 900 行 | 契约 DSL（`contract.py`、`derive.py`） | 不移植。产物是 DSL，不是可执行 oracle；要的是表本身 |
| 端口契约提取 | `fpga_agent/rtl_checks.py:182` | 约 200 行 | pyslang、若干正则 | **思路移植，代码重写**为 `interface.py` 149 行 |
| 设计契约（时钟沿/复位/行为检查） | `fpga_agent/design_contract.py` | 约 900 行 | `rtl_checks`、`public_vector_contracts` | 不移植。大部分是题型分类，属于被删掉的规则层 |
| 17 个家族测试台 | `fpga_agent/public_*.py` | 3 224 行 | 契约 DSL | 不移植。按题型硬编码期望，正是要摆脱的东西 |
| 读题（切句、散文直译、表分类） | `understand/sentences.py`、`prose_direct.py`、`classify.py` | 约 1 600 行 | 互相依赖 | 不移植 |
| 静态检查（160 处正则） | `fpga_agent/rtl_checks.py` 其余部分 | 1 590 行 | — | 不移植 |
| 旧闭环（候选比较、反驳核验、预算） | `controller.py`、`candidate*.py`、`counterexample_review.py` | 约 2 000 行 | 旧 self_test | 不移植，新闭环只有两轮修复 |
| 行为关系验证（WYH 独有） | `relation_checks.py`、`verification_evidence.py`、`verification_budget.py` | 约 460 行 | 旧 self_test 的断言模型 | 不移植。绑定的是旧执行器，搬过来等于把旧闭环带回来 |
| 迟到声明重定位 | `fpga_agent/rtl_frontend.py:relocate_late_declarations` | 约 60 行 | pyslang | 可考虑，未做。`always` 块后声明信号是常见编译错误，等真题暴露再说 |

## 3. 已实现：端口契约 + L1 兜底

代码：`agent/verilogcoder/interface.py`，接在 `loop.py` 的首尾。

为什么值得做：官方判定器把 `RefModule` 和 `TopModule` 并排例化，**按名字连接**。端口名、方向、位宽任一不符，xelab 就失败，逻辑再对也是 L0。上一轮 145 题里有 8 道 L0，这一类问题全在里面。

做了什么：

1. **读端口**：优先题干里的 `- input in (8 bits)` 条目，其次题干里引用的 `module TopModule(...)` 头。两者都没有就返回空，全部退回原路径。
2. **写进 prompt**：把端口重述成一行 `module TopModule(input logic [7:0] in, output logic [3:0] out);` 附在题面后。用 `logic` 是因为模型抄过去以后还要在 `always_comb` 里赋值，裸 net 会编译失败。
3. **交付前核对**：`final_elaborate` 单独跑一次 `xvlog` + `xelab`（不带你写的 tb）。失败则交付接口兜底模块（端口全对、输出接 0），保证 0.2 而不是 0。
4. **编译错误归因补一条**：如果编译器怪的是 `tb.sv`，但设计的端口本来就和题面不符，判设计错，修复提示里直接给出正确接口。否则会去重写一个没问题的 tb。

代价：每个未通过的题多一次 xvlog+xelab（约 5–10 秒）。开关 `VC_L1_FLOOR=0` 可关。

## 4. 已实现：表驱动 oracle

代码：`agent/verilogcoder/tables.py`（移植）+ `tablebench.py`（新写）。

这是对"没有标准 tb"的正面回答。题面给了完整真值表或卡诺图时，**表就是标准 tb**，比模型写的强，而且不花 token。

生效条件（全部满足才用，否则退回模型 tb）：

- 解析结果是 `kmap` 或 `truth`，不是波形表/状态表/查找表
- 表里没有"上一拍"这类状态反馈
- 端口里没有 clk/clock/reset/rst 之类
- 表里每一个输入位都对得上端口位（**向量位标签如 `x[3]` 暂不支持**，见第 6 节）
- 至少有一行可判定（无关项行跳过）

生成的 tb 逐行驱动输入、`#1` 后按 `!==` 比对输出，不符就打 `MISMATCH t=… signal=… expected=… actual=…`，全过打 `TEST PASSED`，与现有 `simulate.py` 的解析约定一致。

开关 `VC_TABLE_ORACLE=0` 可关。trace 里会出现 `testbench_table` 这个阶段，detail 写明表类型和行数。

## 5. 卡诺图化简为什么没搬

`boolmin.py` 本身是干净的（282 行，零依赖，QM + 精确覆盖，带自证），但**化简对"判定"没有用**：判定需要的是表，不是最简式。表已经是最完整的真值，化简只是换一种写法。

化简真正有用的地方是**修复**：现在模型只看到一个反例（某组输入错了），给它整张最简 SOP，它就没有"再猜一次"的空间。要做这件事还差一步——把表里的位标签落到真实端口上。这份题集的卡诺图用 1 基标签（`x[3]` 对应 `x` 的第 2 位），一旦映射错，喂进去的就是错函数。所以这一步留到下一步做，届时只对单比特端口 + 完整表开放。

## 6. 已知边界

1. **向量卡诺图不支持**：`x[1]x[2] / x[3]x[4]` 这类表，位标签到端口位的映射有 1 基/0 基两种可能，猜错就是假失败，所以直接退回模型 tb。
2. **表解析误判的代价**：解析错了会给出错误 oracle，把对的模块判错，然后烧两轮修复。门槛已收紧到"端口位完全对得上"，但仍需用真题校准。看 trace 里 `testbench_table` 的 detail 能确认有没有触发。
3. **`!==` 严格比对**：设计输出 X 也算错。这是有意的，官方 tb 的 XOR 比对同样不放过 X。
4. **兜底是保守的**：只有"单独 elaborate 失败"才换 stub。仿真通过的任务不跑兜底。

## 7. 验证状态

- 本地 `pytest tests/`：30 passed, 1 skipped（skip 是 pyslang 未安装）。
- **没有跑过任何真题**。本地没有 145 题集，也没有 Vivado，`xvlog/xelab/xsim` 相关路径只能在云端验证。
- 云端全量跑分需负责人批准后再启动。
- 两个机制各自有开关，下一轮可以 A/B：

```bash
VC_TABLE_ORACLE=0   # 关表驱动 oracle
VC_L1_FLOOR=0       # 关 L1 兜底
```
