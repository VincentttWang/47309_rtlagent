# GPT-OSS 20B default, 2026-10-15

## Selected configuration

- Source: https://huggingface.co/openai/gpt-oss-20b
- Selected revision: `6cee5e81ee83917806bbde320786a8fb61efebee`.
  The repository API confirmed this revision and its MXFP4 quantization metadata.
  This pins the intended download, not proof that a running instance loaded it.
- Served name: `gpt-oss-20b`; default local weights:
  `/workspace/models/gpt-oss-20b`; context 16384; max concurrent sequences 1.
- Inference: local vLLM, dtype auto, MXFP4, `openai_gptoss` parser, eager mode;
  retain the 30 GiB allocation budget. Actual peak VRAM remains unmeasured.
- Official baseline is unchanged. It sends no model-specific effort override;
  the same inference service handles Agent and baseline.

## Effort and budgets

Agent legacy `none` requests map directly to GPT-OSS **low** before HTTP, without
a failed 400 probe. Explicit low/medium/high are preserved; unspecified effort
remains unspecified. Qwen's binary thinking switch and native R1 handling remain
separate. Trace request policy records requested and sent values.

Reading/routine review, RTL generation and local compiler fixes use low. Existing
adaptive initial planning chooses medium for ordinary interpretation and high
for protocol/history/storage complexity. Semantic repair planning now uses that
same selector; it uses configured token headroom rather than a 1024-token cap.
At most 60% of the repair request time goes to the planning proposal, preserving
time for RTL. Plan revision uses low with configured token headroom. A truncated
proposal remains unaccepted. None of these choices guarantees completion.

The development wrapper keeps six rounds, 3600 seconds and 8192-token limits.
Sampling is temperature 0 and top_p 0.01, matching prior GPT development settings.
The official historical budget profile remains separate and request deadlines
still take precedence. No new task-ID-specific branch is introduced.

## Offline vocabulary assets

The two public Harmony tables are bundled under `serve/tiktoken/` with source URLs
and SHA-256 hashes. They total about 5 MiB and are copied into exported packages
and images. Default startup selects these tables, validates their hashes, and
sets both vocabulary environment variables. Explicit table paths are supported
but must contain the same verified files. Startup sets Hugging Face offline mode
and never downloads. Weights remain separate and must be prepared before startup.

## Commands

Local Windows preparation (uses the current SSH alias; does not start a model):

```powershell
cd E:\FPGA-Agent
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\prepare_amd_cloud_gpt_oss.ps1
```

The preparation script now requests the selected revision and will not silently
accept an unknown/different cached revision. Keep the full code checkout or
exported package on the cloud before calling its Linux startup:

```bash
export MODEL_PROFILE=gptoss
export MODEL_NAME=gpt-oss-20b
export MODEL_DIR=/workspace/models/gpt-oss-20b
# Remove stale custom paths to use the bundled, validated vocabularies.
unset TIKTOKEN_ENCODINGS_BASE TIKTOKEN_RS_CACHE_DIR GPU_MEMORY_UTILIZATION
bash serve/start.sh
```

Stop the old model first when using the same GPU/port. Resident startup refuses
to reuse a live endpoint that serves a different model. This document does not
claim the remote service was switched by editing the local checkout.

Local Windows Agent invocation after the service and SSH tunnel are ready:

```powershell
cd E:\FPGA-Agent
& .\scripts\run_gpt_oss_agent.ps1 -TaskIds @("Prob127_lemmings1")
```

This development command does not replace the paired official Linux harness.
Use the same new official baseline and same run/service for scored comparisons.

## Retained AWQ option

`MODEL_PROFILE=awq MODEL_NAME=qwen3-14b-awq MODEL_DIR=/workspace/models/qwen3-14b-awq`
selects the retained AWQ service configuration. The existing AWQ PowerShell Agent
wrapper keeps its model and sampling settings. Historic outputs are unchanged;
new GPT development outputs go under `runs/gptoss/`. Existing Git ignore rules
keep those outputs out of the submitted source package.

## Teammate checkout: internal synthesis disabled (2026-10-16)

The local teammate checkout now defaults `AGENT_SYNTHESIS=0`. Agent candidates
still undergo the existing interface/static checks, compilation, elaboration,
public self-tests and repair. Full internal synthesis is not required before
returning a candidate; records explicitly show `not_run` and
`disabled_by_configuration`, not a synthesis pass or an official L3 result.

Independent final grading is unchanged and still runs full synthesis. For
diagnostics only, explicitly set `AGENT_SYNTHESIS=1` before invoking `run.sh`,
or use `--agent-synthesis` with the Python development CLI. This opt-in performs
synthesis only at the delivery gate, supports bounded repair on a synthesis
design error, and never turns a license/environment failure into an RTL defect.

This is a local source change only: no cloud pull, service restart, push or
model-weight change was performed. Existing planning/review budgets and the
teammate grading concurrency are unchanged. Assess further speed changes
separately; do not use independent private grading feedback to repair Agent RTL.

## Complete-scope local scoring (2026-10-16)

Batch grading and the unified `scripts/bench.py` entry share
`scripts/grading_report.py`. After generation stops, every selected task is
represented exactly once: missing/empty output is L0, not a dropped denominator.
Nonempty but ungraded output and tool/environment errors remain explicitly
ungraded. Reports with such gaps have a null complete score and expose the
graded-subset average only as a diagnostic; investigate/regrade instead of
silently declaring a complete high score. Known dataset exclusions still occur
before selecting the task scope, unchanged from the official 11-task list.

Reports record expected task IDs, empty-output IDs and ungraded IDs. Gain
comparison refuses old or incomplete reports and mismatched task sets, and
handles a perfect baseline according to the official boundary rule. These are
single-sample development reports, not proof of five independent official runs.
Historical cloud reports are not automatically rewritten or rescored; run a
new local grading pass after syncing code, preferably with a new output folder.

## Unified benchmark merge (2026-10-16)

The captain's `scripts/bench.py` replaces the deleted legacy batch, watcher and
auto-pipeline entries. Use `--mode agent --all --grade --stream --workers 8` for
sequential generation with concurrent independent grading. Completed grades are
printed while generation continues; the final scope-complete report is saved to
`<output_dir>/grading/grade_report.json`, including missing outputs as L0.

Each newly executed solve records `solve_return.json` beside `solution.v` and
prints its Beijing return timestamp and elapsed solve time. This measures local
subprocess return, not the official HTTP observer's done time; independent
grading is excluded. Cached solutions do not acquire a fabricated new timestamp.
The upload helper prints the unified entry with output at
`/workspace/FPGA_SocChina_2026/runs/WYH_agent`, refusing an existing output directory.
Already uploaded snapshots and running cloud jobs are not modified by this merge.
