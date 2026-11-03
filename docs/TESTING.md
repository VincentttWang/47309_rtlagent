# 评测：口径、数据集与复现

## 1. 官方的计分口径（本仓库全部换算都按这个）

```
题目系数：L0=0.0  L1=0.2  L2=0.7  L3=1.0
题集得分 = Σ(题目系数) / 题数
能力分   = 30 × 题集得分
g        = (方案题集得分 − 基线题集得分) / (1 − 基线题集得分)
增益分   = 40 × min(g / 0.6, 1)
```

注意：判级器的 `pass_at_1_mean` 是**单次采样的题集系数均值**，不是严格 L3 率。严格 L3 率要单独数 L3（例如 128/145 = 88.3%），两者不能混用。历史上汇总脚本曾把严格 L3 率当作题集得分，导致自我低估约 3.6 分，已于 2026-10-27 修正。

## 2. 三套自测集

| 基准 | 题数 | 题源 | 参考解 | 判分 |
|---|---|---|---|---|
| VerilogEval v2 | 145（`tasks_veval/`，共 156 目录取 145 有效） | 公开数据集 | 官方 testbench | Vivado 三级 |
| RTLLM v2.1 | 50 | `datasets/RTL-BenchMT-*/datasets/rtllm_v2.1.json` | 官方 testbench（脚本自带） | Vivado 三级 |
| CVDP 50 | 50 | 官方 CVDP `cid002`/`cid003` 改写而来 | **自写 `ref.sv` + 自写 `tb.sv`** | Vivado 差分比对 |

> CVDP 的 L2 是"DUT 与自写 ref.sv 逐拍一致"，不是官方 cocotb harness；`ref.sv` 错了判分就会错。

## 3. 结果（截至 2026-11-01）

| 基准 | 基线 | 方案 | g | 能力/30 | 增益/40 |
|---|---|---|---|---|---|
| VerilogEval 145（主表） | 0.5338 | 0.9007 | 0.787 | 27.02 | 40.00（封顶） |
| RTLLM 50 | 0.5800 | 0.7000 | 0.2857 | 21.00 | 19.05 |
| CVDP 50 | 0.5640 | 0.7040 | 0.3211 | 21.12 | 21.41 |

145 现共五轮同配置 low：逐轮 0.9007 / 0.9062 / 0.9007 / 0.9117 / 0.9062，均值 0.9051，基线五轮均为 0.5338；pass@5（五轮取每题最高系数）0.9338，二值口径 133/145。thinking=off 对照为 0.5697 / 0.8676 / 0.6923。五轮的逐题 JSON 都在 `grading/`，文件名按 `round1`–`round5` 标轮次。

## 4. 已知偏差（读结果前必看）

1. **基线漂移**：RTLLM 同一脚本两轮基线为 0.580 / 0.620，差 0.040，足以让增益分波动 ±6 分；145 的低思考两轮基线完全相同（0.5338），关掉思考后升到 0.5697。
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
