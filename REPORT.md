# FPGA RTL Agent —— 工程报告

## 1. 概述

本方案是一个面向 FPGA RTL 设计题的**本地离线 agent**：读取题面，产出可综合的 SystemVerilog，
并用官方工具链（Vivado 2026.1）自证。判定器件 `xczu3eg-sbva484-1-e`，单题上限 900 s，单实例单卡 32 GB。

| 层 | 实现 |
|---|---|
| 推理 | llama.cpp（ROCm gfx110x）+ Qwen3.8-27B GGUF Q6_K，`127.0.0.1:8000`，22.22 GB 权重 |
| 前端 | `fpga_agent/rtl_frontend.py`（pyslang 优先，正则兜底）解析题面与端口契约 |
| 控制 | `agent.py` 多轮循环：理解 → 规划 → 生成 → 编译/elaborate/仿真 → 定向修复 |
| 工具 | `xvlog / xelab / xsim / synth_design` 四个阶段，失败诊断映射到知识库条目 |
| 服务 | `serve/start.sh` 拉起推理服务与 `official_api`（`:7860`），基线走 `run_baseline.sh` |

**核心取舍**：不做端到端大模型直出，而是把 EDA 的真实报错作为反馈信号闭环；
所有阶段（含基线）由 `manifest.json.generation` 统一覆盖推理参数，保证方案与基线同源可复核。

## 2. 关键设计决策

1. **端口契约先行**。`rtl_checks.extract_port_contract` 从题面抽取端口名/方向/位宽，
   生成后强制比对；这是最高频的失败模式（`VRFC 10-3180 cannot find port`）。
   关键词黑名单只保留 Verilog 语法关键字，不再把 `state / signal / clock / reset`
   当作非端口词——历史上这四个词导致同名端口被丢弃，进而把正确代码"修坏"。
2. **失败分层，修复定向**。`xvlog`（语法）→ `xelab`（结构/端口）→ `xsim`（功能）→ `synth`（可综合性）
   四层各自映射到不同的修复提示，避免用同一条泛化提示反复试。
3. **预算守恒**。整题 900 s，控制器总预算 600 s，客户端单次 700 s，且单次调用有 60 s 下限。
   单条调用不允许把剩余预算压缩到"必超时"的量级。
4. **同源评测**。基线（`run_baseline.sh`，单次直出）与方案（`run.sh`，多轮 agent）
   共用同一推理服务与同一 `generation` 配置，差异只来自控制流本身。

## 3. 实测结果

### 3.1 单题墙钟与吞吐（Qwen3.8-27B Q6_K，单卡 W7900）

| 指标 | 值 |
|---|---|
| 解码速度 | p50 **25.8 tok/s**（19.2 GB/s 权重带宽折算 ≈ 66 % 显存带宽上限） |
| 预填充 | 764 tok/s（5504 tok prompt 实测） |
| 纯基线单题 | p50 **11.4 s**（91 题） |
| agent 单题 | **159.6 s**（关思考）/ **227.2 s**（low），为 900 s 上限的 18~25 % |
| 墙钟去向 | LLM **98.6 %**，EDA 1.4 % —— 本方案是 LLM-bound，不是 EDA-bound |
| 显存占用 | **24.6 GB** 实测（权重 22.22 + KV ≈ 1.4 + 运行时 ≈ 1.0，< 32 GB） |

### 3.2 三套基准（最近一次完整运行）

| 集合 | 规模 | 基线 | 方案 | 题集系数 | 备注 |
|---|---|---|---|---|---|
| 母题 | 145 | 未测 | L0 33 / L1 9 / L3 103 | 0.7228 | 明细在端口黑名单修复**之前**，需重测 |
| RTLLM | 50 | 0（测量故障） | L3 15 / L1 5 / L0 30 | 0.32 | 见 3.3，**该数字作废** |
| CVDP | 50 | L3 23 / L1 19 / L0 8 | L3 29 / L1 19 / L0 2 | 0.656 vs 0.536 | `g=0.2586`，唯一可信的增益 |

CVDP 的结构性结论：L0 从 8 降到 2（端口/语法类问题基本消除），**L1 19 道一动不动**——
剩余失分全部是"能编译、能仿真、波形不对"，这是下一阶段的主攻方向。

### 3.3 已定位并修正的评测侧缺陷

| 缺陷 | 证据 | 修正 |
|---|---|---|
| 3 workers 抢 1 个服务槽位 | RTLLM 25 题耗时聚在 182.18~182.41 s | `-np 2` + 评测 `max_workers=2` |
| 控制器预算 180 s < 客户端超时对齐 | 同上；复跑 `accu` / `multi_16bit` 在 600 s 下均为 **L3** | `total_timeout_seconds=600`、客户端 700 |
| `DeadlineClient` 把超时收缩到剩余预算 | 18 %/31 % 调用以 `GenerationTimeoutError` 结束 | 增加 60 s 单次下限 |
| 基线从未真实采集 | `baseline_level=0`、`baseline_time_s=0.0`（50/50） | 同批次重跑 |
| 三套脚本 import 三份 agent 副本 | CVDP 指向旧主分支，RTLLM 指向 gptoss 分支 | 统一到 gptoss 分支 |

## 4. 复现

```bash
# 1) 起服务（幂等：健康则直接返回）
bash serve/start.sh

# 2) 三套基准
python3 scripts/bench.py --mode baseline --all --grade --workers 2   # 母题基线
python3 scripts/bench.py --mode agent    --all --grade --workers 2   # 母题方案
python3 run_rtllm_v3_full_50.py                                      # RTLLM
python3 run_cvdp_50_benchmark.py                                     # CVDP

# 3) 声明一致性自检
python3 scripts/verify_declaration.py
```

## 5. 已知限制

1. **母题与 RTLLM 的最新数字尚未产生**。上表 3.2 中这两行的明细早于本轮修正，
   仅用于定位问题，不作为成绩申报。重测后才可作为增益依据。
2. **`AGENT_SYNTHESIS=0`**。agent 内部不做完整综合，综合只在最终评分阶段执行。
   这省时间，但也意味着 agent 无法在内部发现"仿真过、不可综合"的题。
3. **无自动 testbench 生成**。L1（功能错）缺少自验证手段，只能靠题面语义与知识库规则。
4. **单卡共享**。物理卡可能与其他租户共享，显存读数须以 `/proc/<pid>/fd` 的 render 节点为准，
   不能只看 `mem_info_vram_used`。
5. **结果不可复现**。同一配置两次运行，约 9/10 的 `solution.v` 逐字节不同（低精度量化 + greedy
   在近并列处翻转）。任何 A/B 结论至少需要 2~3 次重复或更大样本。

## 6. 目录

```
agent/            推理与 EDA 闭环（fpga_agent/、understand/）
serve/            start.sh / serve_llamacpp.sh / serve_vllm_qwen.sh / vllm.sh
scripts/          bench.py（母题）、grade_solutions.py、verify_declaration.py
model/            MODEL.md（模型声明）、runtime_profiles.json（运行时档位）
manifest.json     提交契约（模型、上下文、预算、评分口径）
Dockerfile        提交镜像（BASE_IMAGE 由赛方基础镜像提供）
```
