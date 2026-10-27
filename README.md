# FPGA RTL Agent · WYH 分支

> 面向 2026 全国大学生嵌入式芯片与系统设计竞赛（AMD FPGA 赛道 · RTL Track）的**本地离线 RTL 生成智能体**。
> 读 `prompt.txt`，产出可综合的 SystemVerilog，并用官方工具链自证；官方口径 `run.sh <input_dir> <output_dir>`。

| 项 | 值 |
|---|---|
| 模型 | `qwen3.8-27b`（GGUF Q6_K，22.22 GiB，sha256 `539041d2…69a9db3`） |
| 推理后端 | llama.cpp ROCm 构建（`/opt/llamacpp`），`127.0.0.1:8000`，MTP 投机解码，实测 26.6 GB 显存 |
| EDA | Vivado 2026.1，判定器件 `xczu3eg-sbva484-1-e` @ 5 ns |
| 单题预算 | 900 s（硬上限），agent 内部预算 = 900 − 5 s |
| 判定链路 | `xvlog` → `xelab` → `xsim`（与参考逐拍一致）→ `synth_design` |

---

## 快速开始

```bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
source env.sh                  # 模型名、Vivado 路径、token 预算、临时目录
bash serve/start.sh            # 后台拉起 llama-server(8000) 与 official_api(7860)
./run.sh <input_dir> <output_dir>     # 官方单题入口，产出 solution.v + trace.jsonl
```

判分（本地自测）用 `scripts/bench.py`，三套基准的跑法见 [docs/RUNBOOK.md](docs/RUNBOOK.md)。

---

## 架构

```
run.sh
  └─ official_entry.solve()                         ← 只读 <input_dir>/prompt.txt
       ├─ 读题     understand/ + deterministic_context（规则）+ LLM 结构化抽取
       ├─ 规划     compact_plan / planning（low effort）
       ├─ 生成     rtl_frontend（pyslang 优先，正则兜底）+ LLM
       ├─ 验证     xvlog → xelab → xsim → synth（vivado.py / rtl_checks.py）
       └─ 修复     controller 最多 4 轮；失败诊断 → knowledge/vivado_errors.json → 定向重写
       └─ 交付     solution.v（必须含 TopModule）+ trace.jsonl（每次 LLM/工具调用可追溯）
```

失败时**写空文件而不报错**——这是官方协议要求；所有异常都进 `trace.jsonl` 的 `agent_error` 事件。

关键设计取舍：
- **不做端到端直出**：把 Vivado 的真实报错当作反馈信号闭环。
- **方案与基线同源**：`manifest.json.generation` 统一覆盖推理参数，基线与 agent 用同一套 temperature/top_p/max_tokens。
- **确定性检查与生成分离**：`rtl_checks.py` / `public_*.py` 只做校验，不改写设计本身。

---

## 目录结构

| 路径 | 内容 |
|---|---|
| `agent/fpga_agent/` | 主 agent 包（77 模块）：控制流、生成、校验、修复 |
| `agent/understand/` | 题面理解工具链（27 模块，主要作为独立 CLI 使用，见 MODULE_MAP） |
| `scripts/bench.py` | 145 题自测跑批与判分入口 |
| `scripts/package_official.py` | 生成提交包 |
| `serve/` | 推理服务与 API 的启动脚本 |
| `skill/` | 4 个技能包（SKILL.md） |
| `knowledge/vivado_errors.json` | Vivado 报错 → 诊断建议的映射表 |
| `tools/official_selftest/` | 官方自测脚本（judge / score） |
| `model/MODEL.md` | 模型声明（与 manifest.json、serve 脚本逐项一致） |
| `docs/` | 全部文档，索引见 [docs/README.md](docs/README.md) |
| `REPORT.md` | 工程报告（评审用） |

---

## 当前成绩（自测集，非官方题集）

官方口径：`能力 = 30 × Σ(题目系数)/题数`，系数 L0=0 / L1=0.2 / L2=0.7 / L3=1.0；
`增益 = 40 × min(g/0.6, 1)`，`g = (方案 − 基线)/(1 − 基线)`。

| 基准 | 题数 | 基线 | 方案 | g | 能力/30 | 增益/40 | 数据时间 |
|---|---|---|---|---|---|---|---|
| VerilogEval v2 | 145 | 0.5269 | 0.8731 | 0.7318 | 26.19 | 40.00 | 10-26 22:34 |
| RTLLM v2.1 | 50 | 0.5480 | 0.7000 | 0.3363 | 21.00 | 22.42 | 10-27 02:36 |
| CVDP 50（自建） | 50 | 0.5120 | 0.6560 | 0.2951 | 19.68 | 19.67 | 10-27 03:59 |

> 三套均为**自测集**，不等价于官方评测题；145 上仍有 23 题卡在 L1（能编译、仿真不一致）。
> 详细口径与可信度说明见 [docs/TESTING.md](docs/TESTING.md)。

---

## 已知限制

1. 官方评测题不公开，上表只能证明"能跑通、有增益"，不能外推成官方分数。
2. CVDP 自测的 L2 判定是"DUT 与自写 `ref.sv` 逐拍一致"，不是官方 cocotb harness。
3. RTLLM 基线在两轮之间出现 0.592 → 0.548 的漂移，增益分有 ±6 分量级的不确定性。
4. 代码中仍有 47 处 `/workspace/...` 绝对路径，换机器需要改（清单见 docs/RUNBOOK.md）。

---

## 文档索引

- [docs/README.md](docs/README.md) —— 文档地图
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) —— 数据流、阶段、时间预算
- [docs/RUNBOOK.md](docs/RUNBOOK.md) —— 部署、启动、跑批、排障
- [docs/MODULE_MAP.md](docs/MODULE_MAP.md) —— 105 个模块的职责与存活状态
- [docs/TESTING.md](docs/TESTING.md) —— 三套基准的口径与复现
- [docs/CHANGELOG.md](docs/CHANGELOG.md) —— 改动记录
- [docs/BACKLOG_OPTIMIZATION.md](docs/BACKLOG_OPTIMIZATION.md) —— 待提升项
