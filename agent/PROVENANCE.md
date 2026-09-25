# PROVENANCE —— 移植代码来源记录

本仓库从队友实现 `examples/YH_Wang`（FPGA-Agent，Apache-2.0）移植了以下模块。
移植均为**适配性拷贝**：文件头注明来源，接口按本仓库约定适配
（LLM 调用仍走 `agent/agent/llm.py` 唯一出口，不引入其 Ollama 直连）。

| 日期 | 本仓库文件 | 来源文件 | 改动 |
|---|---|---|---|
| 2026-09-22 | `agent/agent/rtl_checks.py` | `src/fpga_agent/rtl_checks.py` | 仅加溯源头；11 类静态检查逻辑原样保留 |
| 2026-09-22 | `agent/agent/vivado_verify.py` | `src/fpga_agent/vivado.py` | 重写适配：输入改为 (test, ref, dut) 三文件；结果结构对齐本仓库 `VerifyResult`；诊断提取内联简化 |
| 2026-09-22 | `agent/agent/deterministic_repair.py` | `src/fpga_agent/deterministic_repair.py` | 仅加溯源头；变换逻辑原样保留 |
| 2026-09-22 | `agent/agent/knowledge.py` | `src/fpga_agent/knowledge.py` | 加默认知识库路径与 `retrieve_guidance` 便捷入口 |
| 2026-09-22 | `agent/knowledge/vivado_errors.json` | `knowledge/vivado_errors.json` | 原样复制（11 条错误模式） |

| 2026-09-23 | `agent/agent/always_checks.py` | `examples/FPGA-Agent`（fuxingxin/FPGA-Agent，MIT）`src/fpga_debug_agent/agents/rtl_parser.py` + `parsers/verilog.py` | **只取规则思路，代码自写**：它的解析器要求 `always ... @(...) begin` 形态，`always_comb` / `always_ff` 匹配不到（实测在 `always_comb` 产物上解析出 0 个 always 块）。本仓库重写解析以支持 SV 语法，并新增它没有的「产物复位风格 vs 契约」校验 |

## 未移植部分及原因

| 来源模块 | 原因 |
|---|---|
| `design_contract.py` / `semantic_contract.py` / `semantic_review.py` | 模型提取式读题，与本仓库的规则化读题（`understand/`）职责冲突——读题只有一条路径 |
| `llm.py` / `models.py` / `config.py` | 本仓库已有等效实现（OpenAI 兼容协议统一出口） |
| `benchmark.py` 的批量循环 | 本仓库 `runner.py` + `cli.py --all` 已覆盖；其"代表题集"思路后续按需吸收 |
| `hlsagent2026/`（官方 HLS 赛道参考） | 不同赛道，仅参考其 REPORT_TEMPLATE / SCORING / PROVENANCE 的工程组织方式 |
| `FPGA-Agent` 的 `parsers/timing_report.py` / `parsers/xdc.py` / `runners/vivado.py` | 面向时序收敛与 CDC，本赛题判定是 编译 → 仿真 → 综合，不评时序；且本仓库 `vivado_verify.py` 已覆盖四级判定与 Tcl 生成 |
| `FPGA-Agent` 的 `agents/*`（planner / executor / repair_agent / reports） | 多智能体编排与报告生成，与本仓库 pipeline 的单链路结构重复；其 LLM 调用点是直连 openai，需改接 `llm.py`，收益不抵改造成本 |

## 接入位置

- 静态检查：`pipeline.single_solve` 写码落盘后、校验前（`meta.static_issues` 留痕）
- 时序纪律检查（`always_checks`）：与静态检查同一步执行，issue 合并进 `meta.static_issues`；
  其中 error 级（复位风格不符 / 复位缺失）会进入修复轮提示。比对依据是读题契约里的
  复位声明（`SolveResult.contract_resets`，从 `bridge.context.contract` 抽取）
- 确定性修复：静态 error 之后尝试，修完重跑静态检查，清零才采用（`meta.deterministic_fixes` 留痕）
- 知识库：修复轮提示拼入命中的 guidance
- Vivado 后端：`verify(backend="vivado")`，由 `--verify-backend` / `VERIFY_BACKEND` 选择
