#!/usr/bin/env bash
set -euo pipefail
# Run on the cloud after uploading cloud_compat/*.py to this directory.
compat_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
model_dir=/workspace/models/qwen3-14b-fp8
if pgrep -f '[/]opt/venv/bin/vllm serve /workspace/models/qwen3-14b-fp8' >/dev/null; then
    echo 'An instance of this model is already running; refusing duplicate launch.' >&2
    exit 1
fi
test -f "$model_dir/model.safetensors.index.json"
export PYTHONPATH="$compat_dir${PYTHONPATH:+:$PYTHONPATH}"
export FPGA_AGENT_RDNA3_FP8_COMPAT=1
stamp=$(date -u +%Y%m%dT%H%M%SZ)
log="/workspace/vllm-qwen3-14b-fp8-$stamp.log"
nohup /opt/venv/bin/vllm serve "$model_dir" \
    --served-model-name qwen3-14b-fp8 \
    --host 127.0.0.1 --port 8000 \
    --dtype bfloat16 --quantization fp8 --reasoning-parser qwen3 \
    --max-model-len 16384 --max-num-seqs 1 \
    --max-num-batched-tokens 512 --gpu-memory-utilization 0.60 \
    --enforce-eager > "$log" 2>&1 < /dev/null &
printf 'PID=%s\nLOG=%s\n' "$!" "$log"
echo 'Launch requested, not yet ready. Check this log and an actual completion.'
