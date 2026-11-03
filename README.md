# RTL 智能体（队伍 47309）

面向 **AMD RTL 智能体赛道**的 FPGA RTL 自动设计智能体：在断网沙箱、单卡 32 GB 显存的约束下，让本地部署的开源大模型从题面直接产出可综合的 Verilog。

- 模型：Qwen3.8-27B（GGUF Q6_K），llama.cpp + ROCm，单卡全量卸载
- 推理上下文：`-c 36864 -np 2`（**18432 / 槽**，容纳官方基线的 16384 输出预算）
- 工具链：Vivado 2026.1（`xvlog → xelab → xsim → synth_design`，器件 `xczu3eg-sbva484-1-e`）
- 实测显存：**26.7 GB / 32 GB**

---

## 快速开始

```bash
git clone <repo> && cd rtlagent
source env.sh                 # 模型名、Vivado 路径、token 预算、临时目录
bash serve/start.sh           # 拉起 llama-server(8000)
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start   # 托管投题服务(7860)，退出后 2 秒自动重启

./run.sh <input_dir> <output_dir>   # 官方单题入口 → solution.v + trace.jsonl
```

`<input_dir>` 只需含 `prompt.txt`（可选 `interface.txt`）。`<output_dir>` 产出：
`solution.v`（必须含 `TopModule`）与 `trace.jsonl`（逐次模型/工具调用可追溯）。

本地自测用 `scripts/bench.py`，三套基准的跑法见 [docs/TESTING.md](docs/TESTING.md)。

---

## 架构

```
run.sh
  ├─ scripts/route.py            4 条正文正则，只看题面文本，不看题名
  │    ├─ 命中 → agent/cxd_pipeline
  │    │         ├─ 读结构      K-map / 状态转移表 / 波形图
  │    │         ├─ 推逻辑      化简布尔式 / 算次态与输出
  │    │         ├─ 写 RTL      按推出的式子写模块
  │    │         ├─ 建测试台    由表生成激励与期望，再仿真、失配可修 ≤2 轮
  │    │         └─ trace 里出现脚本合成记录时，丢弃产物并回退 fpga_agent
  │    └─ 其他 → agent/fpga_agent
  └─ agent/fpga_agent（单题入口）
       ├─ 读题    契约/语义抽取 + 模型读题（显式状态表可跳过）
       ├─ 规划    条件触发；否则 direct，不调模型
       ├─ 生成    LLM → check_candidate 静态检查（端口/位宽/驱动）
       ├─ 自测    确定性公共测试；模型自写测试台默认关闭
       ├─ 验证    xvlog → xelab（有公共测试台才 xsim；synth 由判级器执行）
       ├─ 复核    行为未验证时：语义复核 + ≤2 次测试恢复
       ├─ 修复    只修可复现且可定位的失败，≤4 轮
       └─ 交付    完整 TopModule + 编译精化通过才直出；否则接口空壳保底 L1
```

### 三个关键取舍

1. **证据优先的修复门控**：失败必须能被复现、且能指出"哪个信号、期望什么值"才进入修复轮。不可定位的失败不烧预算——本机 low 轮 17 道 L1 里有 5 道失配率低于 20%，修 4 轮仍不收敛，这部分没有收益。
2. **检查器先验证再上岗**：任何新增确定性检查必须先在参考实现上跑出零误报，否则不接入正式流程（见 [docs/CHECK_VALIDATION.md](docs/CHECK_VALIDATION.md)）。
3. **合规优先于分数**：能由脚本直接产出 RTL 的确定性转写器（边表/真值表 → SOP）**默认关闭**（`VC_DET_PATHS=0`）。规则要求设计由模型生成，这条线不越。

### 抗 L0 的三道防线

| 机制 | 触发 | 效果 |
|---|---|---|
| L1 兜底 | 模型未给出完整模块，或候选未通过 `xvlog` | 写端口空壳，**0 分 → 0.2 分** |
| 死线看门狗 | 死线前 45 秒仍无产物 | 抢在进程被 kill 前落盘 |
| 期限客户端 | 剩余 <2 秒 | 抛 `TimeoutError`，不悬挂 |

145 题实测 **L0 = 0**。

---

## 目录结构

| 路径 | 内容 |
|---|---|
| `agent/fpga_agent/` | 主 agent：控制流、生成、校验、修复、投题 API |
| `agent/cxd_pipeline/` | 结构题的专用程序：按表分流 → 读表写 RTL → 仿真/修复 |
| `scripts/route.py` | 题面结构分类器（只按结构，不按题名） |
| `scripts/bench.py` | 自测跑批与判分入口 |
| `serve/` | 推理服务与投题服务的启动脚本 |
| `skill/` | 4 个技能包（`SKILL.md` + references） |
| `knowledge/vivado_errors.json` | Vivado 错误码 → 根因 → 修法 |
| `model/MODEL.md` | 模型声明：来源、revision、量化、显存与上下文 |
| `eval/` | RTLLM / CVDP / 245 三套评测入口 |
| `docs/` | 文档，索引见 [docs/README.md](docs/README.md) |
| `REPORT.md` | 工程报告（官方 13 节模板，含失败分析与大模型协作记录） |

---

## 成绩（自测集，非官方题集）

官方口径：`能力 = 30 × Σ系数 / 题数`（L0=0 / L1=0.2 / L2=0.7 / L3=1.0）；
`增益 = 40 × min(g/0.6, 1)`，`g = (方案 − 基线) / (1 − 基线)`。

| 基准 | 题数 | 基线 | 方案 | g | 能力/30 | 增益/40 | 批次 |
|---|---|---|---|---|---|---|---|
| **VerilogEval v2** | 145 | **0.5338** | **0.9007** | **0.787** | 27.02 | 40.00 | 11-01（主表） |
| RTLLM v2.1 | 50 | 0.5800 | 0.7000 | 0.286 | 21.00 | 19.05 | 10-31 23:42 |
| CVDP 50（自建） | 50 | 0.5640 | 0.7040 | 0.321 | 21.12 | 21.41 | 11-01 00:38 |

- 三套均为 thinking=low。145 主表为 0.5338 / 0.9007；同配置复跑一轮为 0.5338 / 0.9062（g 0.799），两轮逐题只差 1 道，见报告 §6.6。
- thinking=off 的对照：145 方案 0.8676、RTLLM 0.6200、CVDP 0.6600。
- 三套均为**自测集**，不等价于官方评测题。145 的 low 已跑满五轮，pass@5 见报告 §6.3；RTLLM / CVDP 仍是单轮。

口径与可信度说明见 [docs/TESTING.md](docs/TESTING.md)。

---

## 已知限制

1. **官方题集不公开**：上表只证明"能跑通、有增益"，不能外推成官方分数。
2. **18 道题仍为 L1**（主表那轮；例：`Prob133/137/139`、`Prob127/155`、`Prob131/145/147`、`Prob123`）：集中在散文 FSM、lemmings 多状态交互、波形图与改错。复跑轮为 17 道，两轮只差 `Prob086_lfsr5`，见报告 §6.6。
3. **路由题 trace 形态不同**：`cxd_pipeline` 的逐次请求/响应写在 `diagnostics/llm/*.txt` 并另写 `result.json`，`fpga_agent` 写在 `trace.jsonl`，两者都保留但字段不统一。
4. **CVDP 自测**用自写 `ref.sv` 逐拍比对，不是官方 cocotb harness。
5. **Dockerfile 已固定基础镜像 digest**：重建依赖赛事方基础镜像 `fpgachina-rtlhls@sha256:a7cf627e…` 可拉取；替换须显式传 `--build-arg BASE_IMAGE`。
6. **pass@5 尚未采**：这批每题只生成 1 次，报告只报 pass@1。

---

## 文档

按阅读顺序组织，索引见 **[docs/README.md](docs/README.md)**：

| 想了解 | 读 |
|---|---|
| 做了什么、结果如何 | [REPORT.md](REPORT.md) |
| 为什么这样设计 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 怎么重新部署 | [docs/RUNBOOK.md](docs/RUNBOOK.md) |
| 怎么验证改动 | [docs/CHECK_VALIDATION.md](docs/CHECK_VALIDATION.md) |
| 怎么复现成绩 | [docs/TESTING.md](docs/TESTING.md) |
| 模型声明 | [model/MODEL.md](model/MODEL.md) |
