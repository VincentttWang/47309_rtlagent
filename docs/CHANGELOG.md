# 改动记录

## 2026-11-03

- 145 补齐 pass@5：在封存代码上再跑三轮 low（第 3–5 轮），连同第 1、2 轮共五轮。逐轮 0.9007 / 0.9062 / 0.9007 / 0.9117 / 0.9062，均值 0.9051，极差 0.011；基线五轮逐题相同（0.5338）。pass@5（五轮取每题最高系数）= 0.9338，二值口径（至少一次 L3）= 133/145。
- `grading/` 的判级文件统一按轮次编号，不再用「主表 / 复跑 / r4~r6」：`veval_145_low_round1~5_agent.json` 与 `..._round1~5_baseline.json`，每份 JSON 增加 `round`、`role` 字段。旧名对应关系：`veval_145_low_agent` → `round1_agent`，`..._rerun_agent` → `round2_agent`，`..._r4` → `round3`，`..._r5` → `round4`，`..._r6` → `round5`。
- `REPORT.md` §6.3 换成五轮 pass@5，§6.5 补稳定性，§6.1 / §6.2 / §10.1 / §13.2 同步；§6.6 去掉批次时间列，改用轮次标注。`results/rtl_agent_results.xlsx` 总表补三轮，145 五行改按第 1–5 轮标注。

## 2026-11-02

- 145 题成绩口径改为实例上的三轮实测：主表取 11-01 低思考轮（0.5338 / 0.9007 / g 0.787，127 L3 / 18 L1），同配置复跑 10-31 09:32 那轮（0.9062，128/17）作为重复性证据，两轮逐题只差 `Prob086_lfsr5`；thinking=off 为 0.5697 / 0.8676 / g 0.692。
- 逐题判级 JSON 同步：`grading/veval_145_low_agent.json` 改为主表那轮，新增 `grading/veval_145_low_rerun_agent.json`（这两份在 11-03 改名为 `round1_agent` / `round2_agent`）；`results/rtl_agent_results.xlsx` 总表加一行复跑，对照页同步。

## 2026-11-01

### 报告与数据
- `REPORT.md` 按官方 13 节模板重写：主表用 145 方案 0.8952 / 基线 0.5807 / g 0.750；本机同配置 low 轮（0.9062 / 0.5338 / g 0.799）与 thinking=off 对照放在 §6.6；新增 11 道剔除题说明与 pass@5 空表。
- 新增 `grading/`：145 与 RTLLM/CVDP 的逐题判级 JSON（low / off 各一套），供复核；取回 `results/rtl_agent_results.xlsx`，与报告 §6.6 的 low/off 对照一致。
- 删除报告中的队伍标识，按模板要求只保留封存 commit。

### 配置
- 推理上下文 `-c 36864 -np 2`（18432/槽），容纳官方基线 16384 输出预算；`MODEL.md`、`ARCHITECTURE.md`、`env.sh` 中的旧值 32768/16384 一并订正。
- `--spec-type draft-mtp` 启用模型自带 MTP 头，解码 25.2 → 54.9 t/s，贪心输出逐字节相同。

## 2026-10-27

### 仓库卫生（固化前）
- `agent/understand/` 下 27 个 `.py` 由 CRLF 统一转为 LF（字节差严格等于行数，内容零变化；
  转换后 `understand.cli` 在真实题面上跑通：`题数 1 失败 0`）。
- 新增 `.gitattributes`（`* text=auto eol=lf`）与 `.gitignore`，防止换行符与产物复发。
- `official_entry.preserve_diagnostics` 改为受 `EXPORT_DIAGNOSTICS` 控制，**默认关闭**：
  官方契约只要求 `solution.v` + `trace.jsonl`，实测每题诊断约 260 KB、43 个文件，属于无谓 IO 与观感负担。

### 失败现场保留（RTLLM / CVDP）
- `run_rtllm_v3_full_50.py`、`run_cvdp_50_benchmark.py` 不再用 `TemporaryDirectory` 丢弃现场。
- L3 以下保留 `artifacts/<task>/agent_run/`、`eda_agent/`（含各阶段完整 stdout/stderr）；
  基线异常时额外保留 `eda_baseline/`。
- 开关 `KEEP_FAILED_DIRS` / `KEEP_ALL_DIRS`；结果 JSON 新增 `artifact_dir` 字段。
- **动机**：此前 RTLLM 三个功能回退（`float_multi`、`right_shifter`、`ROM`）无法归因，trace 已随临时目录删除。

### Token 预算
- `LLM_MAX_TOKENS` 7680 → 8192；`READING_MAX_TOKENS`、`PLANNING_MAX_TOKENS` 4096 → 8192（后者改为可覆盖）。
- `manifest.json` 的 `context.max_output_tokens` 同步为 8192。
- 依据：145 跑批 1597 次调用中有 7 次 `finish_reason=length`，集中在 `Prob070`（生成撞 7680）、
  `Prob144`（planning 撞 4096）、`Prob154`（reading 撞 4096）。
- 保持 `-c 32768 / -np 2`（每槽 16384）不变；长 prompt 仍由 `headroom` 自动裁剪，抬高申报值无副作用。

### 汇总口径修正
- `run_full_245.sh` 的 `PHASE 5` 汇总不再优先取 `pass_at_1`，改为官方系数均值。
- 修正后同一批数据：CVDP 16.80/12.35 → 19.20/16.67，RTLLM 16.20/0.00 → 18.36/3.27，三套合计 53.27 → 56.92。

### 脚本同步
- `run_cvdp_50_benchmark.py` 从旧版（max_rounds=2 / 180 s / 4096 token，基线大面积超时）
  换为 Qwen 版（max_rounds=4 / 600 s / 6144 token，2 workers）。

### 文档
- 重写 `README.md`（旧版仍描述 gpt-oss + vLLM，与现状不符，已归档到 `docs/archive/`）。
- 新增 `docs/{ARCHITECTURE,RUNBOOK,MODULE_MAP,TESTING,BACKLOG_OPTIMIZATION,CHANGELOG}.md` 与 `.gitignore`。

## 2026-10-26

- 145 全量复跑：能力分 26.19，增益封顶。
- RTLLM `afterA` 复跑：基线 0.548 / 方案 0.700 / g 0.3363。
