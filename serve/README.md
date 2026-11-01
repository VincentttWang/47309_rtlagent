# Local model serving for the RTL Agent

`serve_llamacpp.sh` is the selected path: llama.cpp (ROCm) serving Qwen3.8-27B (GGUF Q6_K). `vllm.sh` is kept only as an alternative backend and is not used by `start.sh`. It is a configurable
launcher, not a validated ROCm deployment. It deliberately requires a local
model directory and measured context/VRAM settings; it neither downloads model
weights nor installs packages at startup.

Required variables: `MODEL_DIR` (pre-downloaded Hugging Face-format weights),
`MAX_MODEL_LEN`, and `GPU_MEMORY_UTILIZATION`. Optional variables:
`MODEL_NAME` (default `qwen3.8-27b`), `PORT` (default `8000`), and
`HIP_VISIBLE_DEVICES` (default `0`). The model service listens on
`127.0.0.1`; do not publish port 8000 directly. Set the Agent's
`LLM_BASE_URL=http://127.0.0.1:8000/v1` and `MODEL_NAME` to the same name
used by this launcher. Both the Agent and the unchanged official baseline use
that one service.

During current development, the AMD cloud may run only this model service.
A Windows SSH local-port forward can present it to the local Agent while the
local Vivado installation performs compile, simulation, synthesis, and repair
feedback. The tunnel is not part of the final offline submission. Final
deployment must also include the Agent, Vivado from the official base image,
the local weights, and the official HTTP entry within the competition setup.

Before using this script on W7900/R9700, verify that the supplied ROCm/vLLM
build loads the chosen GPT-OSS 20B revision, returns the intended model ID at
`/v1/models`, supports the Agent's request parameters, and remains below the
single-card 32 GB cap under realistic context and concurrency. The launcher's
`GPU_MEMORY_UTILIZATION` value alone is not proof of compliance. Record the
measured values in `model/MODEL.md`, `manifest.json`, and `REPORT.md`.
