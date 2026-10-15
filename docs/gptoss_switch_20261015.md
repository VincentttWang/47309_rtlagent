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
