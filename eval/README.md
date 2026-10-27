# 评测脚本

三个脚本都不在 `scripts/bench.py` 的覆盖范围内：`bench.py` 只管 VerilogEval（145 题）自测，
这里放的是另外两套基准和四阶段流水线。此前它们散落在工作树之外，导致从仓库拉下来无法复现评测。

## 目录

| 文件 | 用途 | 典型用法 |
|---|---|---|
| `run_rtllm_v3_full_50.py` | RTLLM 50 题，含真实基线采集 | `RTLLM_OUTPUT_DIR=/root/run/rtllm_50 python3 -u eval/run_rtllm_v3_full_50.py` |
| `run_cvdp_50_benchmark.py` | CVDP 50 题（自建题集），含真实基线 | `CVDP_OUTPUT_DIR=/root/run/cvdp_50 python3 -u eval/run_cvdp_50_benchmark.py` |
| `run_full_245.sh` | 四阶段串行：145 baseline → 145 agent → RTLLM → CVDP → 汇总 | `FULL245_OUT=/root/full245 bash eval/run_full_245.sh` |

## 共同约定

- **基线同批采集**：两个单基准脚本都在同一进程内先跑基线再跑 agent，`trace`/报告里同时落两者，
  满足"方案与基线必须同一次运行"的要求。
- **失败现场保留**（2026-10-27 起）：agent 未达 L3 的题保留
  `artifacts/<task>/agent_run/`（每轮候选 + trace）与 `eda_agent/`（`dut.sv` + 各阶段
  `*.stdout.txt` / `*.stderr.txt`）。基线异常时额外保留 `eda_baseline/`。
  开关：`KEEP_FAILED_DIRS=0` 关闭，`KEEP_ALL_DIRS=1` 全留。
- **并发数等于推理槽位数**：`EVAL_WORKERS` 默认 2，对应 `serve_llamacpp.sh` 的 `-np 2`。
- **产物写本地盘**：默认写到 `/root`，不要写到 `/workspace`（25 GB NFS，模型占 23 GB）。

## 与 `scripts/bench.py` 的关系

`run_full_245.sh` 的 Phase 1/2 直接调用 `scripts/bench.py`（VerilogEval 145 题），
Phase 3/4 调用本目录的两个脚本。汇总阶段读三份报告，按官方口径计算：

```
题集得分 = Σ(题目系数)/题数     L0=0 / L1=0.2 / L2=0.7 / L3=1.0
能力 = 30 × 题集得分
g = (方案 − 基线)/(1 − 基线)
增益 = 40 × min(g / 0.6, 1)
```

注意：**不要用 pass@1（只数 L3）当题集得分**，会把 L1/L2 的分整段丢掉（历史 bug，
已于 2026-10-27 修正）。

## 已知限制

- RTLLM 的基线在不同轮次间会漂移（实测 0.548 / 0.592 / 0.596），根因是 `temperature=0`
  在 MTP + 双槽下不保证逐字节复现。比较跨轮结果时至少要看 3 次采样。
- CVDP 的 L2 判定是"DUT 与自写 `ref.sv` 逐拍一致"，不是官方 cocotb harness；
  `ref.sv` 有误则判分随之偏移。
