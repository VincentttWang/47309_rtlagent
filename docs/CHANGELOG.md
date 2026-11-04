# 改动记录

## 2026-11-04（官方提交定版）

### 提交材料交付与归档
- 在 `submission/` 目录下正式发布大赛要求的六份全套交付材料：
  - `47309_report.md` / `47309_report.pdf`：13 节完整工程与实验报告，含逐题失败根因与大模型人机协作记录。
  - `47309_poster.pptx` / `47309_poster_zh.png` / `47309_poster_en.png`：4K 高清双语学术竞赛海报。
  - `47309_defence_slides.pptx`：14 页完整答辩 PPT（附逐页详细演讲文稿备注）。
  - `results/rtl_agent_results.xlsx`：涵盖 145 题自测集五轮独立跑批及消融对照的多维实验工作簿。

### 实验基准与稳定性定盘
- **VerilogEval 145 题定版锁定**：加权得分系数 **0.9007**（L3=127, L1=18, L0=0），同模型基线 0.5338，归一化增益 $g = 0.787$（越过 0.6 阈值，40 分满分封顶）；能力分达 **27.02 / 30**。
- **五轮稳定性验证**：五轮逐轮得分分别为 `0.9007 / 0.9062 / 0.9007 / 0.9117 / 0.9062`，五轮均值 **0.9051**，极差仅 0.011，`pass@5` 达 **0.9338**（二值 L3 达 91.72%）。
- **思考强度消融实验完成**：系统性完成 `reasoning_effort=low` 与 `off` 的三基准对照，证实 `low` 档在状态规划与复杂修复中的关键认知价值（关思考后 RTLLM 增益彻底归零 $g=0.000$）。

### 推理栈与工程规范
- 推理上下文锁定为 `-c 36864 -np 2`（单槽 18432 token），完全覆盖官方基线 16384 token 输出预算，消除长代码截断偏差。
- 完善并核验 `scripts/route.py` 题面结构分流与事后防脚本合成闸门，确保全量交付 RTL 100% 由模型生成（trace 中 `*_synth` 出现 0 次）。
- 修复 `Dockerfile` 构建依赖并完善整套面向开发者的中英文工程文档。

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
