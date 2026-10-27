# 评测：口径、数据集与复现

## 1. 官方的计分口径（本仓库全部换算都按这个）

```
题目系数：L0=0.0  L1=0.2  L2=0.7  L3=1.0
题集得分 = Σ(题目系数) / 题数
能力分   = 30 × 题集得分
g        = (方案题集得分 − 基线题集得分) / (1 − 基线题集得分)
增益分   = 40 × min(g / 0.6, 1)
```

注意：`pass@1`（只数 L3）**不是**题集得分，两者不能混用。历史上汇总脚本曾用 pass@1 导致自我低估约 3.6 分，已于 2026-10-27 修正。

## 2. 三套自测集

| 基准 | 题数 | 题源 | 参考解 | 判分 |
|---|---|---|---|---|
| VerilogEval v2 | 145（`tasks_veval/`，共 156 目录取 145 有效） | 公开数据集 | 官方 testbench | Vivado 三级 |
| RTLLM v2.1 | 50 | `datasets/RTL-BenchMT-*/datasets/rtllm_v2.1.json` | 官方 testbench（脚本自带） | Vivado 三级 |
| CVDP 50 | 50 | 官方 CVDP `cid002`/`cid003` 改写而来 | **自写 `ref.sv` + 自写 `tb.sv`** | Vivado 差分比对 |

> CVDP 的 L2 是"DUT 与自写 ref.sv 逐拍一致"，不是官方 cocotb harness；`ref.sv` 错了判分就会错。

## 3. 当前结果（截至 2026-10-27 04:00 UTC）

| 基准 | 基线 | 方案 | g | 能力/30 | 增益/40 |
|---|---|---|---|---|---|
| VerilogEval 145 | 0.5269 | 0.8731 | 0.7318 | 26.19 | 40.00（封顶） |
| RTLLM 50 | 0.5480 | 0.7000 | 0.3363 | 21.00 | 22.42 |
| CVDP 50 | 0.5120 | 0.6560 | 0.2951 | 19.68 | 19.67 |

产物位置：`/root/full245_run1`（旧）、`/root/rtllm_afterA`、`/root/run_1027_cvdp145`（新）。

## 4. 已知偏差（读结果前必看）

1. **基线漂移**：RTLLM 同一脚本两轮基线为 0.592 / 0.548，差 0.044，足以让增益分波动 ±6 分。
2. **CVDP 基线曾大面积超时**：WJN 机器上 32/50 次基线是 180 s HTTP 超时（不是真实失败），那台机器的增益数字不可用。
3. **自测集不等于官方题集**：官方明确说评测题另行准备。145 上的 0.87 不能外推。
4. **白盒程度不同**：145 有 12 段按题面关键词触发的提示词补丁（命中约 19 题），CVDP 无题级特判。见 `BACKLOG_OPTIMIZATION.md`。

## 5. 官方 held-out 集（推荐用于诚实评估）

`/root/cvdp_heldout/`：从 171 道官方 CVDP 中剔除"与自测 50 题同设计族"的题后剩下 **84 题 / 78 族**，
每题含官方原文 prompt、官方 harness（cocotb）与端口清单。判分不依赖 Vivado：

```bash
apt-get install -y iverilog && pip install cocotb pytest
cd tasks/<id>/harness
SIM=icarus TOPLEVEL=<toplevel> MODULE=test_<name> \
  VERILOG_SOURCES=/path/candidate.sv pytest -q src/test_runner.py
```

它比自测集难（官方 prompt 不写端口名），这是刻意的。

## 6. 复现一次完整三套

```bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
source env.sh
FULL245_OUT=/root/full245_$(date +%m%d_%H%M) bash run_full_245.sh
# 产物：baseline_145/ agent_145/ rtllm_50/ cvdp_50/ SUMMARY.md pipeline.log
```

约 5.5–6 小时（145 baseline 25 min + 145 agent 3.5 h + RTLLM 1 h + CVDP 50 min）。
