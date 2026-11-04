# 模块地图

## 判定方法

用 AST 解析 `agent/` 下全部 `.py` 的 import 关系，从 15 个入口出发做可达性分析：

- 库入口：`fpga_agent.official_entry`、`agent`、`cli`、`official_api`
- `-m` 入口：`service_health`、`serve_model`、`official_baseline`、`vivado_preflight`
- `understand` 包以独立 CLI 方式被调用：`understand.cli`、`run_extract`、`toolchain`、`sample`、`evaluate`、`table_contract`、`selftest`

结果：103 个模块中 **100 个可达，3 个未被引用**（见文末）。

## 分组导读

| 层 | 模块 | 说明 |
|---|---|---|
| 入口 | `official_entry`、`official_api`、`cli`、`serve_model`、`service_health` | 进程级入口，被 shell 调用 |
| 控制 | `controller`、`agent`、`evaluation`、`verification_budget`、`plan_*`、`compact_plan` | 主循环、轮次预算、终止判定 |
| 生成 | `generation`、`rtl_frontend`、`repair`、`rtl_edits`、`reasoning`、`read_router` | 题面 → RTL 文本 |
| 契约 | `design_contract`、`semantic_*`、`spec_interface`、`state_relations`、`*_relations` | 接口与时序契约抽取/校验 |
| 验证 | `vivado`、`vivado_lint`、`self_test`、`test_scenarios`、`rtl_checks`、`public_*`、`counterexample_review` | L1/L2/L3 与确定性检查 |
| 记录 | `trace`、`provenance`、`knowledge`、`diagnostics` | 可追溯性与知识库 |
| 理解工具链 | `understand/*`（27 个） | 题面解析、真值表、K-map、FSM 抽取的独立 CLI |

依赖方向：`controller → agent → {generation, verification} → {rtl_checks, vivado}`。
`public_*` 与 `*_relations` 只被验证层调用，不反向依赖生成层；`trace` 是全局单例，任何层都可以写。

## 全量清单

| 模块 | 状态 | 职责（docstring 首行） |
|---|---|---|
| `fpga_agent.agent` | 活 |  |
| `fpga_agent.behavior_coverage` | 活 | Public-spec coverage hints; never an answer oracle or a correctness ga |
| `fpga_agent.benchmark` | 活 |  |
| `fpga_agent.candidate` | 活 |  |
| `fpga_agent.candidate_review` | 活 | Public-only model review of actual RTL, with bounded witness validatio |
| `fpga_agent.cli` | 活 |  |
| `fpga_agent.compact_plan` | 活 | Bounded public-only planning for datapaths, control and combinational  |
| `fpga_agent.config` | 活 |  |
| `fpga_agent.controller` | 活 |  |
| `fpga_agent.counterexample_review` | 活 | Fallible independent review of an EXECUTED public-test failure, not an |
| `fpga_agent.design_contract` | 活 |  |
| `fpga_agent.deterministic_context` | **未引用** | Deterministic (model-free) prompt understanding for the generation fro |
| `fpga_agent.deterministic_repair` | 活 |  |
| `fpga_agent.diagnostics` | 活 |  |
| `fpga_agent.evaluation` | 活 |  |
| `fpga_agent.expression_relations` | 活 | Bounded current-spec expressions, evaluated independently of the DUT. |
| `fpga_agent.fsm_table` | 活 |  |
| `fpga_agent.generation` | 活 |  |
| `fpga_agent.index_relations` | 活 | Ground model-authored index relations in literal public examples. |
| `fpga_agent.knowledge` | 活 |  |
| `fpga_agent.literal_checks` | 活 | Lexical checks that need no elaboration front end. |
| `fpga_agent.llm` | 活 |  |
| `fpga_agent.models` | 活 |  |
| `fpga_agent.official_api` | 活 | Official RTL HTTP endpoint around the two competition entry scripts. |
| `fpga_agent.official_baseline` | 活 | Run the unmodified official baseline and grade it on a local Vivado ho |
| `fpga_agent.official_entry` | 活 | Official RTL single-task adapter; it never opens evaluator reference a |
| `fpga_agent.oracle_authority` | 活 | Authority of bounded public checks, independent of how they are execut |
| `fpga_agent.plan_conditions` | 活 | Typed plan predicates, not a second RTL language or a behavioral oracl |
| `fpga_agent.plan_consistency` | 活 | Conservative contradictions in public JSON plans, never DUT generation |
| `fpga_agent.plan_quality` | 活 |  |
| `fpga_agent.plan_review` | 活 | Fallible model review of a repair plan's internal contradictions, publ |
| `fpga_agent.plan_revision` | 活 |  |
| `fpga_agent.process` | 活 |  |
| `fpga_agent.provenance` | 活 | Local reproducibility evidence. Never inspect datasets, run history or |
| `fpga_agent.public_arithmetic` | 活 | Bounded arithmetic checks from an unambiguous public operation/interfa |
| `fpga_agent.public_basic_logic` | 活 | Small complete public Boolean contracts; generates tests, never DUT RT |
| `fpga_agent.public_binary_matrix` | 活 | Literal public binary matrices with explicit coordinate provenance. |
| `fpga_agent.public_boundaries` | 活 | Public-only review obligations, not inferred reference behavior. |
| `fpga_agent.public_counter` | 活 | Finite counter relations: typed behavior, no RTL synthesis or family-n |
| `fpga_agent.public_numeric_evidence` | 活 | Literal numeric evidence, not a prose classifier or replacement RTL bu |
| `fpga_agent.public_partial_graph` | 活 | Executable observations of literal, *partial* public FSM edge lists. |
| `fpga_agent.public_relations` | 活 | Bounded public behavior relations, shared by literal and reading extra |
| `fpga_agent.public_state_logic` | 活 | Public state tables/edge lists with explicit external state bindings. |
| `fpga_agent.public_storage_tests` | 活 | Public-only storage checks. These builders never generate DUT implemen |
| `fpga_agent.public_temporal` | 活 | Execute typed public temporal relations through the existing scenario  |
| `fpga_agent.public_vector_contracts` | 活 | Narrow public specification parsers shared by guidance and test genera |
| `fpga_agent.public_waveform` | 活 | Literal combinational waveform observations, never extrapolated equati |
| `fpga_agent.read_router` | 活 | Evidence-grounded model routing, not a solution or semantic correctnes |
| `fpga_agent.reading_schema` | 活 | Constrain reading representation, never choose the design's semantics. |
| `fpga_agent.reasoning` | 活 |  |
| `fpga_agent.relation_checks` | 活 | Source-bound assertion bundles: one simulation, independent oracle aut |
| `fpga_agent.relation_recovery` | 活 | Public-only, bounded recovery of executable relationship representatio |
| `fpga_agent.repair` | 活 |  |
| `fpga_agent.review_evidence` | 活 | Check a reviewer's arithmetic witness, never infer or generate DUT beh |
| `fpga_agent.rtl_checks` | 活 |  |
| `fpga_agent.rtl_edits` | 活 | Apply model-authored, source-bound edits; never infer an RTL correctio |
| `fpga_agent.rtl_frontend` | 活 | Offline slang frontend: typed interface facts, not a behavioral oracle |
| `fpga_agent.sampled_relations` | 活 | Bounded public-model relations versus simple sampled RTL assignments. |
| `fpga_agent.self_test` | 活 |  |
| `fpga_agent.semantic_contract` | 活 |  |
| `fpga_agent.semantic_ir` | 活 |  |
| `fpga_agent.semantic_review` | 活 |  |
| `fpga_agent.serve_model` | 活 | Offline GPT-OSS/default or retained AWQ service, with local asset chec |
| `fpga_agent.service_health` | 活 | Bounded startup probes. Credentials never appear in command arguments/ |
| `fpga_agent.spec_conflicts` | 活 | Public-evidence specification conflicts; never an inferred replacement |
| `fpga_agent.spec_interface` | 活 | Resolve the interface that a task specification actually declares. |
| `fpga_agent.state_relations` | 活 | Finite public state relations: one interpreter, independent of extract |
| `fpga_agent.test_scenarios` | 活 | Public model-authored stimuli/oracles, rendered by a behavior-neutral  |
| `fpga_agent.testbench_timing` | 活 | Evaluator-only watchdog accommodation for bounded, literal stimuli. |
| `fpga_agent.trace` | 活 | Per-request, append-only trace for the official single-task entry poin |
| `fpga_agent.vector_relations` | 活 | Typed vector behavior -> bounded histories, never design RTL or a pros |
| `fpga_agent.verification_budget` | 活 | Deadline-aware self-test allocations; no per-task or model-name rules. |
| `fpga_agent.verification_evidence` | 活 | Scoped, candidate-bound evidence; simulation success is not specificat |
| `fpga_agent.verilog_eval` | 活 |  |
| `fpga_agent.vivado` | 活 |  |
| `fpga_agent.vivado_lint` | 活 | Offline, advisory Vivado 2026.1 lint. No DUT edits or grading authorit |
| `fpga_agent.vivado_preflight` | 活 | Opt-in toolchain regression using public fixtures only, never an LLM. |
| `understand.attribution` | 活 | 句 → 信号归属（纯规则，不调模型）。 |
| `understand.boolmin` | 活 | 确定性布尔化简：Quine-McCluskey 求素蕴涵项 + 精确最小覆盖。 |
| `understand.bridge` | 活 | 读题流水线：题面 → 行为契约 → 可直接喂给写码步的规格文本。 |
| `understand.classify` | 活 | 题型分类：语义优先，结构兜底。 |
| `understand.cli` | 活 | 题目理解模块扫描入口（纯规则，不调模型）。 |
| `understand.contract` | 活 | 行为契约：散文 → 逐信号的有序守卫动作 + 原文引用。 |
| `understand.derive` | 活 | 按题型路由的确定性推导与校验工具（**零模型调用**）。 |
| `understand.drilldown` | 活 | 低置信下钻：只对少数信号单独再读一轮。 |
| `understand.evaluate` | 活 | 把「题目理解模块的判断」与 `golden.json`（从参考实现反推）逐题比对。 |
| `understand.evaluate_contract` | 活 | 契约比对：候选契约 vs golden 契约（表驱动产物）。 |
| `understand.export_review` | **未引用** | 导出「题面原文 + 模型契约」并排对照，供人工逐条核对。 |
| `understand.extract` | 活 | M2c：调用模型把题面抽成行为契约 DSL，用五层审计兜底。 |
| `understand.fsm_contract` | 活 | FSM 契约生成：从 fsm_structure 的转移明细生成行为契约。零 token。 |
| `understand.minimize` | 活 | 表 → **最简**契约（零 token），并逐组合自证与枚举形式等价。 |
| `understand.prose_direct` | 活 | 一句话散文题的确定性直译（fallback 再分的产物）。 |
| `understand.reaudit` | **未引用** | 用最新审计规则回扫已产出的契约，统计各层命中情况。 |
| `understand.run_extract` | 活 | M2c 真实模型驱动：调用 OpenAI 兼容服务产出契约，落盘到候选目录。 |
| `understand.sample` | 活 | 抽样导出题面摘要，辅助人工归纳 tag 体系。 |
| `understand.selftest` | 活 | 格式扰动自检：验证"分类不依赖表格结构"。 |
| `understand.sentences` | 活 | 题面句级切片与编号。 |
| `understand.simcompare` | 活 | 契约的语义比对：用真值表求值判断两份契约是否等价。 |
| `understand.table_contract` | 活 | 表驱动契约：从已解析的表格直接构造 golden 契约 DSL。 |
| `understand.tables` | 活 | ASCII 表格解析：波形时序表 / 卡诺图 / 真值表 / 状态转移表。 |
| `understand.tags` | 活 | 七维 tag 抽取与中文汇报渲染。 |
| `understand.toolchain` | 活 | 题型 → 工具链的路由与执行。 |
| `understand.truth_conditions` | 活 | 真值条件枚举 → 契约。 |

## 未被引用的模块

| 模块 | 判断 | 建议 |
|---|---|---|
| `fpga_agent.deterministic_context` | 全仓库零引用（`grep -rn deterministic_context` 只命中自身）。它自称是 `understand` 规则读题的唯一接线处，但主链路没有调用 | **待确认**：要么接线进 `agent.py`，要么删除。若保留，需在 README 说明用途 |
| `understand.export_review` | 人工核对工具，无自动化入口 | 保留，标注"手动使用" |
| `understand.reaudit` | 回扫历史契约的审计工具，同上 | 保留，标注"手动使用" |

> 用法示例（注意它吃的是**上游扁平题库**，不是 `tasks_veval/<task>/`）：
> ```bash
> cd agent && python3 -m understand.cli \
>   --dataset-dir /workspace/FPGA_SocChina_2026/verilog-eval/dataset_code-complete-iccad2023 \
>   --task-id Prob001_zero --dump
> ```

> 注：`understand/` 整个包不是主链路的运行时依赖，它是一套独立的题面理解 CLI 工具链。
> 队友读代码时**不要**从 `understand/` 入手，入口在 `fpga_agent/official_entry.py`。
