# refactor/verilogcoder 分支交接

- 日期：2026-10-23
- 对象：第一次接手本项目的开发者
- 分支：`refactor/verilogcoder`，HEAD = `4775c02`

---

## 1. 现状

重构主干已按 VerilogCoder 五段闭环写完（P1-P3 一次性做完，不是增量演进）。最近一次 145 题全量得分 0.7352，低于 main 分支的 0.8676。差距的根因已经定位并修好，就在本次交接的提交 `8671433` 里，但**这个修复没有经过全量跑分验证**。接手后第一件事是验证它，再跑全量。

## 2. 交接版本

| 项 | 状态 |
| --- | --- |
| 分支 | `refactor/verilogcoder`（本地） |
| HEAD | `4775c02` feat(verilogcoder): 端口契约、表驱动 oracle、L1 兜底 |
| 工作区 | 干净，只剩一个未跟踪文件 `tools/amd_cloud_autolaunch/amd_blank_notebook_autolaunch.user.js`（AMD 云端抢 GPU 的浏览器脚本，与 agent 代码无关） |
| 云端 worktree | `/workspace/vc`（SSH 别名 `amd-fpga-cloud`） |
| 对照分支 | `main`（f7eff8f，旧规则层架构，0.8676）；`WYH`（另一条旧分支，有独立交接文档但架构已废弃） |

`git checkout refactor/verilogcoder && git log -1` 应显示 `8671433`。

## 3. 项目是什么

读一道 Verilog 题面（自然语言 + 接口），生成一个 `TopModule`，官方用 Vivado 2026.1 按 L0-L3 判分。本地开发，云端跑分。

- 题库：145 题，目录形如 `tasks_veval/Prob0001_xxx/`（每題一个 `task.json` + `prompt.txt`）。
- **验收只看 145 题分数，pass@1。变异 100 题已废弃，不要再跑、不要再分析、不要再提。**
- 单题入口契约（官方规定，不能改）：`./run.sh <input_dir> <output_dir>`，读 `prompt.txt`（可选 `interface.txt`），写 `solution.v` 和 `trace.jsonl`，中间产物在 `output_dir/diagnostics/`。

评分标准见 `docs/rtlagent2026_official/SCORING.md`（L0 能编译、L1 能 elaborat、L2 能仿真、L3 功能正确）。

## 4. 现在的架构

```
题面 ─► 1 Plan（子任务链，LLM 出 JSON）
        2 Entities（信号/状态转移/示例，LLM 出 JSON）
        3 TCRG（plan+实体建图，BFS 把相关上下文贴回每个子任务）
        4 Completion（按子任务顺序生成，带 ICL 示例，拼成模块）
        5 Testbench（模型自写 tb，这是唯一的裁判）
        ─► Simulate（xvlog → xelab → xsim，注入 $dumpvars）
              ├─ passed ─► 交付
              ├─ compile_error ─► 按 blame 分流：tb 的错重写 tb；设计的错进 Debug
              ├─ mismatch ─► Debug（VCD 波形 + pyslang 依赖图回溯 → 模型改）最多 2 轮
              └─ sim_error/timeout ─► 判 tb 不可信，直接交付最好模块
```

代码全部在 `agent/verilogcoder/`（约 1200 行，逐个文件都很小）：

| 文件 | 职责 |
| --- | --- |
| `loop.py` | 五段闭环编排、预算切片、`better()` 选最优模块 |
| `entry.py` | 官方入口契约、trace 落盘、异常兜底 |
| `task.py` | `extract_module`（只认 TopModule 块）、`extract_fences`、`Budget`/`TaskState` |
| `client.py` | 带预算检查的 LLM 客户端（OpenAI 兼容协议） |
| `prompts.py` | 全部 prompt 模板（PLAN/ENTITIES/COMPLETE/TESTBENCH/DEBUG/TESTBENCH_RETRY） |
| `planner.py` | `make_plan` / `write_module` / `write_testbench` / `rewrite_testbench` |
| `entities.py` / `retrieval.py` / `icl.py` | 实体抽取、TCRG 建图检索、ICL 示例（移植自 VerilogCoder，Apache-2.0） |
| `graph.py` / `waveform.py` | pyslang 信号依赖图（k 跳回溯）、VCD 解析生成修复证据 |
| `simulate.py` | xvlog/xelab/xsim 编排、`blame()` 编译错误归因、`elaborate()` 单跑设计、sim.log 落盘 |
| `interface.py` | 从题面读端口契约、把接口写进 prompt、交付前核对、生成 L1 兜底模块 |
| `tables.py` | 题干里的真值表/卡诺图解析（自 main 移植，只留组合表） |
| `tablebench.py` | 用题面的表生成逐行比对的 tb，替掉模型自写 tb |

已删除的东西（在 `6eb47ea` 的父提交里能翻到，但**不要去找、不要恢复**）：`agent/understand/`、`agent/agent/`、`agent/fpga_agent/` 大部分、50 个旧测试，合计约 48k 行规则层（正则读题、17 个家族测试台、契约注入）。新架构里题面只进 LLM，反馈只从 EDA 和波形来。

VerilogCoder 原码在 `D:\work_office\code\fpga_project\AMD2026\examples\VerilogCoder`，允许直接移植。

## 5. 怎么跑

### 本地

```bash
# 单元测试（不需要 Vivado、不需要 LLM）
python -m pytest tests/        # 当前 14 passed, 1 skipped
```

skipped 的那个是 pyslang 前端测试，装 `agent/frontend-requirements.txt`（pyslang==12.0.0）后跑。

本地 Windows 开发机能跑测试、读代码，但**跑不了真题目**：145 题集不在本地仓库（被 gitignore），Vivado 也不在 PATH 上（`env.sh` 里的 `/tools/Xilinx` 是云端路径）。`tasks/` 目录里只有 3 道样例。

### 关键环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_BASE_URL` | `http://127.0.0.1:8000/v1` | OpenAI 兼容端点 |
| `MODEL_NAME` | `gpt-oss-20b` | |
| `FPGA_DEADLINE_S` | 900 | 单题总预算，所有阶段从这里切片 |
| `VC_MAX_DEBUG` | 2 | 最多几轮修复 |
| `VC_MAX_SUBTASKS` | 6 | 规划子任务上限 |
| `VC_REASONING_EFFORT` | low | |
| `EDA_TMP` | 系统临时目录 | 仿真scratch 根目录 |

### 云端

1. SSH 别名 `amd-fpga-cloud`；本分支代码在 `/workspace/vc`，题库在 `/workspace/tasks_veval`。
2. 部署：本地 PowerShell 跑 `scripts/upload_cloud_test.ps1 -Tasks all`。它只打包源码快照，**远端有跑分在跑时会拒绝覆盖**，不会杀进程。
3. 跑分：云端 `/workspace/vc` 下 `python3 scripts/bench.py --mode agent --all --grade --stream --workers 3`（判分用 Vivado，流式判分边生成边判）。
4. 抢 GPU 机器：浏览器油猴脚本 `tools/amd_cloud_autolaunch/amd_blank_notebook_autolaunch.user.js`（未跟踪文件，需要自己决定是否入库）。

## 6. 跑分现状与回归根因

| 运行 | 分数 | 明细 |
| --- | --- | --- |
| main（f7eff8f，旧规则层） | 0.8676 | L3 121 / L1 24 |
| refactor/verilogcoder 上次全量 | 0.7352 | L3 99 / L1 38 / L0 8 |
| baseline（无 agent） | 0.7669 | 145 题同题集 |

注意：0.7352 这次跑分**启动时间很早**，不包含之后的全部修复（`bc84a9a` tb 不当模块、`3cbd02e` 静默 tb、`92c2ac5` 实体+TCRG+ICL、`8671433` 编译错误归因、`4775c02` 端口契约+表 oracle+L1 兜底）。这个分数只说明"五段闭环裸主干"的水平，是旧数。

逐题 trace 分析的结论：

- 67/99 道 L3 题内部判 failed、外部实际正确——设计是对的，模型自写的 tb 是错的。
- 145 题里 62 题首轮编译错误，其中一批错误在 `tb.sv` 而不是 `candidate.sv`，但旧代码把所有编译错误都算到设计头上，拿预算去改一个没被观测过的设计，38 题最后以 `repair_declined` 收场（改不出来或拒绝改）。

`8671433` 的修法：

1. `simulate.blame()` 从 xvlog 报错行里取文件名，区分 tb 和 design；分不清时保守算 design。
2. tb 的编译错误 → `planner.rewrite_testbench()` 要一个更简单的 tb（≤40 行、一个 initial 块），只重试一次；再失败就交付现有最好模块，不再烧预算。
3. `better()` 按 penalty（mismatch 条数，编译错误记 1e6）保留历史上最不难看的模块，不再无脑交付最后一版。
4. 每次仿真的完整日志落盘到 `sim_N/sim.log`，复现问题能查。

## 7. 已知问题与下一步

1. `8671433`、`92c2ac5`、`4775c02` 都没经过全量验证。下一步：先本地 `pytest`，再云端跑全量对比 0.8676。**跑全量前先向项目负责人确认**（见第 8 节）。
2. 新增的两个机制都有开关，可按需 A/B：`VC_TABLE_ORACLE=0` 关表驱动 oracle，`VC_L1_FLOOR=0` 关 L1 兜底。
3. `blame()` 分不清文件时算 design，会误伤一小部分；误伤时 trace 里 `simulate_N` 的 detail 是 `compile_error/design`，可以查 `sim_N/sim.log` 核对。
4. tb 只重写一次。二次编译失败即交付，对应 reason `testbench_compile_error`。
5. `sim_error`/`timeout`（tb 跑完既没 MISMATCH 也没 PASSED）直接判 tb 不可信交付，reason `testbench_inconclusive`——这类题没有任何反馈，通过率纯靠第一版设计。
6. 向量卡诺图（`x[1]x[2]` 这类位标签）暂不支持表驱动判定，会退回模型 tb，因为 1 基/0 基映射无法确定。
7. `manifest.json` 仍是 `development_not_ready`，交付前要复核 pending_evidence 列表。
8. 本地没有题库和 Vivado，所有真实验证只能上云。
9. 卡诺图最小化（`main:agent/understand/boolmin.py`）还没搬，用途是给修复提示整函数而不是一个反例，见 `docs/port_audit_20261023.md` 第 5 节。
10. **推理模型的输出上限是硬约束**：gpt-oss-20b 每个请求先产推理 token，`max_tokens=1024` 时 48 秒全花在推理上、`finish=length`、正文为空。上一轮 3 道空输出和大量 L0/L1 都是这个原因。现在是 plan 2048 / complete 4096 / testbench 3072 / repair 4096，4096 是 `manifest.json` 声明的输出上限，不要再往小改。`diagnostics/llm/*.txt` 第一行有 `finish` 和 `tokens_out`，先看它。

## 8. 项目规则（负责人定的，必须遵守）

- 验收只看 145 题分数。变异 100 题废弃，任何场合不要再跑不要再分析。
- 那 6 道一次跑分里回落过的题（0054/0059/0079/0131/0146/0147）只是现象，不是锚点，不许为它们写特例、做特殊照顾。
- **没有负责人明确许可，不启动云端全量跑分。**
- 每有阶段性进展，本地 git commit。
- 参照 VerilogCoder 做，它的代码可以直接移植；不要再往回捡规则层的东西。

## 9. 文档索引

| 文档 | 状态 |
| --- | --- |
| `docs/branch_merge_audit_20261026.md` | **有效，先读这份**。用云端 runs 的逐题证据审计了 main/WYH 的机制，逐条给了命中率；多数"可移植"的旧设想实测为 0，不要再重做一遍 |
| `docs/refactor_verilogcoder_port_20261022.md` | 有效。架构方案原文。注意其中 P0/P1/P2 分期已被"一口气做到 P3"的决定取代 |
| `docs/rtlagent2026_official/SCORING.md` | 有效。官方判分标准 |
| `docs/04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md`、`Q&A.md` | 有效。端到端链路和常见问题 |
| `docs/WYH_HANDOFF_20261022.md` | 过期。描述已删除的规则层架构，只适合当交接文档写法参考 |
| `docs/refactor_plan_20261022.md`、`refactor_completion_20261022.md`、`regression_review_20261020.md`、`specialization_audit_20261020.md` | 过期。全部关于已删除的规则层 |
| 根目录 `README.md`、`REPORT.md` | 过期。旧架构旧跑分 |

## 10. 2026-10-26 追加：几处旧结论已被实测推翻

详见 `docs/branch_merge_audit_20261026.md`。要点：

1. **`port_audit_20261023.md` 第 2 节把"迟到声明重定位"列为"可考虑"是错的**。
   用真实 xvlog 验证过，`always` 块里"先语句后 `integer i;`"本来就能编译，
   main 那 60 行 pyslang 修的是一个不存在的错误，不要再移植。
2. **不要按"题面没有时钟端口"来禁止时序 RTL**（WYH `5b59355` 的做法）。
   它会把 `always_comb` + `logic` 中间变量误判成时序电路，在 vc145 上 4 例里误伤 3 例。
3. **画图路径（`logicast`）有三个位宽/渲染缺陷已修**，commit `ef4e329`。
   如果看到归约算子输出退化成 `in[0]`，或者表达式里出现 `a xor b`、`~(a xno b)`，
   那是修复前的行为，不要当新问题查。
