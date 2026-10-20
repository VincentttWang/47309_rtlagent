# 规则特化审计：有没有"对着答案写过程"

审计时间：2026-10-20
数据：官方 156 题（`tasks_veval`）、各题 `ref.sv`
方法：静态检索 + 在 156 题上逐规则命中统计 + 参考解误报检验

## 一、结论

1. **没有**按题号分派、**没有**内置 RTL 成品、**没有**按题目主题词直接吐代码。
2. **有**"一句题面一个模板"的措辞级规则。`understand/prose_direct.py` 共 30 条锚点，
   其中 19 条在 156 题里只对应 1 道题。
3. 这些规则**当前不进入生成提示词**：散文直译产出 `source=prose_direct`，`verified=False`，
   而准入白名单只有 `table / minimize / truth_conditions / fsm_contract`。
   清理后覆盖 24 题（清理前 41 题）。
4. `fpga_agent/public_*.py` 里有 6 个解析器各只对应 1 道题，**在链路里生效**，
   产出的是自测台（不是 DUT），参数全部从题面解析，条件不全就放弃。
5. 本次提交新增的位宽溢出、复位未使用两条检查，在 156 份参考解上 **0 误报**，属于通用规则。

## 二、已排除的三种形式

| 形式 | 检索方式 | 结果 |
|---|---|---|
| 题号 → 代码分支 | 全仓 `grep "Prob\d{3}"`，去除注释后看逻辑 | 逻辑里没有题号字面量，只有注释、文档、eval 配置 |
| 内置 RTL 模板 | `grep "always @\|always_ff\|assign"` 于 understand/ 与 fpga_agent/ | 只命中 `understand/selftest.py` 的测试用例 |
| 题目主题词直出 | `grep -i "lemming"` | 只在 `eval/seed_checkpoints.py` 的说明文字里 |
| 运行时读参考解 | `understand/__init__.py` 明令禁止；查 open 调用 | 流水线不读 `_ref.sv`，只有评分器读 |

## 三、嫌疑清单

### A. 逐字句匹配 + 把表达式写死在规则里（最高）

位置 `agent/understand/prose_direct.py`。

| 行 | 锚点 | 命中题 | 写死的内容 | 与 ref 的关系 |
|---|---|---|---|---|
| 374-381 | `turn the heater on when it is too cold (too_cold = 1)` | Prob072 | `heater=(mode==1)&&(too_cold==1)`、`aircon=(mode==0)&&(too_hot==1)`、`fan=heater\|\|aircon\|\|fan_on` | 与 `ref.sv` 三条 assign 等价 |
| 384-401 | `If the phone is in vibrate mode (input vibrate_mode = 1), turn on the motor. Otherwise, turn on the ringer.` | Prob036 | `ringer=ring&&!vibrate_mode`、`motor=ring&&vibrate_mode` | 与 `ref.sv` 等价 |
| 463-486 | `If the 8-bit input is 8'h.., the 4-bit output will be set to ..` | Prob114 | 10 条码值映射；门槛 `len(codes)==len(keys)==10` 写死 | 码值来自题面解析，10 是魔数 |
| 443-460 | `priority encoder` + `least significant` | Prob071/112/137/146 | 端口名必须叫 `in`/`pos`，位序策略固定为 LSB | 策略来自题面，端口名是硬耦合 |

以上四条是"换成同义表述就失效"的类型。恒温器与铃声两条，规则里出现的逻辑只能由该题题面产生，
等价于把这道题的答案固化成一个分支，入口条件从题号换成了句子。

### B. 逐字句锚点，但参数从题面解析（中）

同样在 `prose_direct.py`。这些模板写死的是"句子结构"，具体位宽、下标、名字都从题面取。
仍是一模板一题，但脱离该题句式就放弃。

`_SPLIT`(Prob015)、`_SPLIT_BIT`(Prob032)、`_MUX2`(Prob017/022)、`_MUX2_COND`(Prob039)、
`_EQ`(Prob020)、`_WIRE_CONN`(Prob059)、`_CONCAT_SPLIT`+`_CONCAT_LSB_ONES`(Prob064)、
`_CASE_MUX`(Prob076)、`_CHIP_7458`(Prob081)、`_CHIP_NAND`(Prob065)、
`_BUBBLE_AND`(Prob019)、`_GATE_CHAIN`(Prob029)、`_TWO_LAYER`(Prob077)、
`_PARITY_EVEN`(Prob025)、`_NBIT_ADDER`(Prob016)。

另有按类别词命中的（可复用性较高，不算嫌疑）：
`_GATE`(13 题)、`_CONST`(3)、`_POPCOUNT`(2)、`_REVERSE_BIT`(2)、`_WIRE`(2)、`_FULL_ADDER`(2)、
`_HALF_ADDER`(1)、`_SIGN_EXT`(1)、`_REVERSE_BYTE`(1)。

### C. 生效中的单题解析器（中）

| 位置 | 命中题 | 判定 |
|---|---|---|
| `fpga_agent/public_rotation_tests.py` `explicit_rotation_testbench` | Prob105 | 逐字匹配 `Loads ... with X[..] instead of rotating`；模式表从题面解析，必须覆盖全部选择器值，否则放弃 |
| `fpga_agent/public_storage_tests.py` `sticky_bit_event_testbench` | Prob066 | 逐字匹配 `from 1 in one clock cycle to 0 the next`；before/after 从题面取 |
| 同上 `independently_enabled_slices_testbench` | Prob073 | 逐字匹配 `<ctl>[k] controls ... byte <data>[hi:lo]`；映射覆盖不全就放弃 |
| `fpga_agent/public_vector_contracts.py` `extract_galois_contract` | Prob082 | 抽抽头参数 |
| 同上 `extract_cell_contract` | Prob108 | 8 行真值表从题面解析；左右方向不对称就放弃，不猜 |
| 同上 `public_priority_direction` | Prob071/112 | 从题面优先级措辞或判别性例子推方向，矛盾则放弃 |

这 6 个产出的是自测台或参数，不是 DUT 实现。判定：措辞锚点过窄（等价于只服务一道题），
但解析过程本身是"从题面取数 + 不满足就弃权"，不是抄答案。

### D. 本次提交引入的启发式（低，但要盯）

| 位置 | 规则 | 风险 |
|---|---|---|
| `understand/table_contract.py` `_normalize_bit_selects` | 同一向量最大下标等于位宽时整体减一（1 起下标） | 真越界的表会被"修正"成合法，等于替题面做决定 |
| `understand/bridge.py` "题面未写明的复位" | 接口有复位端口、题面没写复位动作时，按"回到初始状态"补一条 | 这是推断出来的行为，不是题面事实 |
| `fpga_agent/literal_checks.py` `reset_port_findings` | 声明复位端口却没用 → error | 156 份参考解 0 误报 |
| 同上 `literal_width_findings` | `8'd256` 这类溢出 → error | 156 份参考解 0 误报 |
| 同上 `case_coverage_findings` | case 无 default 且分支不足 → warning | 156 份参考解 1 条误报（Prob097） |

### E. 只在文档里知道答案（可忽略）

`understand/toolchain.py:534` 的 `PENDING_TOOLS` 说明里写了
"Prob148 题面状态图本身有错（`A --r0=0,r1=0,r2=0--> D` 应为 r2=1）"。
只出现在说明文字里，不参与任何判断，但它说明存在人工核对答案的痕迹。

## 四、量化数据

- 156 题契约来源（清理后）：`fsm_contract` 17、`minimize` 11、`table` 2、`truth_conditions` 1、
  `prose_direct` 24、无契约 100、`bool_expr` 1。
- 会被注入生成提示词的：31 题（`verified=True` 且来源在四种形式化来源内）。
- 散文直译 24 题全部 `verified=False`，当前不注入。

## 五、引入时间线

仓库只有 37 个提交，历史是"整体搬入"式的，`e2f49e0` 是根提交（无父提交，85 文件 / 18623 行）。

| 提交 | 日期 | 作者 | 引入的规则 |
|---|---|---|---|
| `e2f49e0` 根提交 | 2026-09-26 | VincentttWang | `understand/` 整套 27 个文件，含 `prose_direct.py`（594 行 / 23 家族 / 38 个正则）、`fsm_contract.py`、`table_contract.py` |
| `e1a5060` wyh 整合 | 2026-10-15 | VincentttWang | `fpga_agent/` 整套，含 `public_boundaries`、`public_rotation_tests`、`public_storage_tests`、`public_vector_contracts`、`fsm_table` |
| `0740efa` 优化自测方式 | 2026-10-17 | WANG-YH-05 | 新增 `public_binary_matrix.py` |
| `c43b175` 针对退化题目的优化 | 2026-10-17 | WANG-YH-05 | 改 30+ 文件，新增 `rtl_edits.py`；diff 内无题号字面量 |
| `ee95fef` 接入确定性契约 | 2026-10-19 | mizuku | 把 `build_spec` 接回 `fpga_agent/agent.py`，同时加 `formal_source + verified + table_kinds` 三道准入 |
| `ace8aec` 抽出统一入口 | 2026-10-20 | mizuku | 准入逻辑搬到 `deterministic_context.py`，白名单未变 |

要点：

- `prose_direct.py` 自根提交起**一次都没改过**，改动次数 1（即创建）。与
  `AMD2026/agent/archive_v1/understand/prose_direct.py` 逐字节相同（diff 0 行）。
  所以第三节 A、B 两组规则不是近期改出来的。
- 根提交那版的主链路是 `agent/agent/pipeline.py`，它把 `bridge.spec_text` 直接写成
  `spec.md` 喂给写码步，**不看 `verified`**。也就是说 `prose_direct` 在 09-26 那一版里
  是生效的，41 题的模板契约会进提示词。
- `e1a5060` 换成 `fpga_agent` 后，`agent.py` 没有确定性读题入口，`understand/` 在
  10-15 到 10-19 之间没有被主链路调用。
- `ee95fef` 把入口接回来时才上的白名单，`prose_direct` 从此被挡在生成之外。
  所以"现在不生效"是 10-19 才成立的，不是一直如此。
- 第三节 C 组的单题解析器随 `e1a5060` 进入，之后未改，一直在 `self_test` / `design_contract`
  链路里生效。

## 六、清理记录（2026-10-20）

### 已删除：`understand/prose_direct.py` 的 14 个单句家族

| 删除的家族 | 原编号 | 命中题 |
|---|---|---|
| 恒温器 heater/aircon/fan | 14 | 072 |
| 振动马达 / 铃声 | 15 | 036 |
| 芯片 7458 / 7420 | 16 | 081 / 065 |
| 优先编码器（LSB） | 17 | 071/112/137/146 |
| 扫描码 case 表 | 18 | 114 |
| N 选 1 数据选择器 | 19 | 076 |
| 气泡 AND 门 | 20 | 019 |
| 双门级联 | 21 | 029 |
| 两层 AND-OR | 22 | 077 |
| 拼接再拆分 | 23 | 064 |
| 半字 / 逐位拆分 | 8 | 015 / 032 |
| 二选一条件变体 | 9 | 039 |
| 相等比较器 | 10 | 020 |
| 多路导线连接 | 13 | 059 |

删除判据：锚点是某一道题的原句，且规则里直接写了该题的行为表达式、依赖该题特有的端口命名、或带只对该题成立的魔数。

### 保留：10 个按功能类别识别的家族

常量、导线、单个门、按输出名门组、偶校验、人口计数、位序/字节序反转、
二选一、半加器/全加器/N 位加法器、符号扩展。

判据：锚点是功能名词（`NOR gate` / `full adder` / `population count` / `sign-extend`），
换成别的句子仍然成立；代码里不出现具体端口名与具体数值。

剩余 5 个家族仍只命中 1 题（半加器 024、N 位加法器 016、字节序反转 004、
偶校验 025、符号扩展 042），但都是功能类别词，不属于"一句题面一个模板"。

### 效果

- 散文直译覆盖从 41 题降到 24 题，17 题回到模型读题。
- `understand/selftest.py` 的三条正向用例（气泡门、优先编码器、导线连接表）
  改为"必须拒绝"，`check_prose_direct` 7 条全过。
- `pytest tests` 427 passed / 12 skipped，与清理前一致。

### 已删除：`fpga_agent/public_*.py` 的 5 个单题解析器（2026-10-20 晚）

删除对象与覆盖题号：

| 删除项 | 题 |
|---|---|
| `public_rotation_tests.py`（整个文件） | 105 |
| `public_storage_tests.py`（整个文件） | 066、073 |
| `public_vector_contracts.extract_galois_contract` / `GaloisContract` | 082 |
| `public_vector_contracts.extract_cell_contract` / `CellContract` / `_clock_step_clause` | 108 |

连带改动：

- `self_test.py`：删 `_galois_lfsr_testbench`、`_cellular_testbench`，`builders` 去掉 5 项。
- `plan_consistency.py`：删 galois 计划方程一致性检查（含 `_word_expression` 与 `ast`/`operator` 导入）。
- `public_boundaries.py`：删 “PUBLIC PARAMETER NORMALIZATION” 那一段义务（会把 tap 序号制直接写进提示词）。
- `behavior_coverage.py`：删 5 条失效的 `CHECK_CAPABILITIES` 条目。
- 保留 `public_priority_direction`（071/112）与 `public_binary_matrix`（050/057/113/122）——同属窄解析器，但本次未在删除范围内。
- 删除本轮用于取证的 6 个 `tools/probe_public_*.py`；`tools/audit_specialization.py` 同步去掉失效项。

验证：`pytest tests` 427 passed / 12 skipped（与删除前一致）；156 题上 `_deterministic_public_tests` 无异常，066/073/082/105/108 不再生成确定性测试台。

## 七、五个单题自测台的实测情况

### 7.1 命中面（156 题全量跑）

| 解析器 | 题 | 实测命中 |
|---|---|---|
| `explicit_rotation_testbench` | 105 | 1 |
| `sticky_bit_event_testbench` | 066 | 1 |
| `independently_enabled_slices_testbench` | 073 | 1 |
| `extract_galois_contract` | 082 | 1 |
| `extract_cell_contract` | 108 | 1 |
| `public_priority_direction`（`_priority_encoder_testbench`） | 071/112 | 2 |
| `explicit_binary_matrix`（`_karnaugh_map_testbench`） | 050/057/113/122 | 4 |

### 7.2 每个解析器从题面取什么

| 题 | 锚点（原文关键句） | 解析出的量 | 产出 |
|---|---|---|---|
| 066 | `each bit`、`capture`、`remain 1 until … reset`、`from 1 in one clock cycle to 0 the next` | 捕获方向、位宽、复位极性 | 54 行定向台，逐位打 1→0 |
| 073 | `byteena[1] controls the upper byte d[15:8]` 形式的映射句 | 使能位→字节区间对应表 | 37 行，按映射建期望模型 |
| 082 | `tap … is XORed with the LSB … (q[0])`、`taps at bit positions …` | 方向、抽头位置、序号制、复位值 | 36 行，`TAP_MASK=32'h80200003` |
| 105 | `: Loads … with data[99:0] instead of rotating`、`(a) 2'b01 rotates right by one bit` | 选择码→方向/距离全表 | 38 行，按全表逐模式枚举 |
| 108 | 8 行真值表 + `boundaries (q[-1] and q[512]) are both zero` | 8 项真值表、边界为 0 | 44 行，`table=8'h5a` |

### 7.3 正确性与辨识力

- 五个自测台在对应 `ref.sv` 上全部 `SELFTEST_PASS`。
- 每个各造一个单点错误（066 捕获方向反、073 高低字节对调、082 抽头挪一位、
  105 左旋写成右旋、108 漏掉一个邻居），五个全部被 `SELFTEST_FAIL` 抓到。
- 扰动题面：066 把 1→0 改成 0→1 且输入改名 `din`，期望式变 `~previous & value`；
  073 对调高低字节，期望模型跟着对调；105 对调左右并改名，模式表跟着对调；
  108 全表取反，`table` 从 `8'h5a` 变 `8'ha5`；而破坏左右对称的那一行直接导致弃权。
  说明产出由题面驱动，不是抄参考解。

### 7.4 弃权边界

- 073 把两个使能映射成同一个字节区间 → 覆盖不全，弃权。
- 082 把抽头改成 `8, 4, 3, 2`（不含位宽 32）→ 判不出序号制，弃权；写 `(zero-based)` 也弃权。
- 108 任何左右不对称的规则表 → 弃权（打包方向无法从题面确定）。
- 066 出现 `enable/mask/toggle/clear/asynchronous/latency` 等词 → 弃权。

弃权是安全的一侧，代价是这些题退回模型自写测试台。

### 7.5 真正的风险：自测台源码会进入修复提示词

这些台的 `repair_eligible=True`，`confidence=authoritative`，并且在 `self_test.generate`
里**提前返回**，模型自己的测试台根本不会生成。失败类别为 `functional_mismatch` 时，
`controller.py:753` 把整份自测台源码（上限 16000 字符）作为
`EXECUTED AGENT PUBLIC SELF-TEST CONTEXT` 塞进修复提示词。

对 082 而言，这等于把 `TAP_MASK = 32'h80200003` 和
`expected = (expected >> 1) ^ (feedback ? TAP_MASK : '0)` 直接给模型；105 是全模式表，
108 是 8 项真值表。题面本身包含这些信息，但自测台把它们整理成了可直接抄写的形态。

需要判断的是这条：**这 5 题（连同 071/112/050/057/113/122）在修复阶段拿到的是成品
参考模型，其余 145 题拿到的是自己写的、可能错的测试台。** 待遇不一致。

## 八、复现方式

```
python tools/audit_specialization.py      # 每条锚点命中哪些题
python tools/audit_prose_accept.py        # 散文直译实际采纳 41 题及依据
python tools/audit_spec_source.py         # 契约来源分布与准入
python tools/audit_ref_false_positive.py  # 新增检查在 156 份参考解上的误报
```

题库需先放到 `C:/Users/86151/AppData/Local/Temp/fpga_probe`（脚本内常量）。
