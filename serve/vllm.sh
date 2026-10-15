#!/usr/bin/env bash
# Serve pre-downloaded GPT-OSS 20B weights on one AMD GPU.
# This script performs no download or package installation.
set -euo pipefail

: "${MODEL_DIR:?Set MODEL_DIR to the local Hugging Face model directory}"
: "${MAX_MODEL_LEN:?Set MAX_MODEL_LEN after validating context and VRAM on the target GPU}"
: "${GPU_MEMORY_UTILIZATION:?Set GPU_MEMORY_UTILIZATION after measuring total VRAM usage}"
: "${TIKTOKEN_ENCODINGS_BASE:?Set TIKTOKEN_ENCODINGS_BASE to the directory containing the GPT-OSS Harmony vocabularies}"

MODEL_NAME="${MODEL_NAME:-gpt-oss-20b}"
PORT="${PORT:-8000}"
export HIP_VISIBLE_DEVICES="${HIP_VISIBLE_DEVICES:-0}"

if [[ ! -f "$MODEL_DIR/config.json" ]]; then
    echo "Model config.json not found in MODEL_DIR: $MODEL_DIR" >&2
    exit 2
fi
if ! command -v vllm >/dev/null 2>&1; then
    echo "vllm is not installed in the selected environment" >&2
    exit 2
fi
for vocab in o200k_base.tiktoken cl100k_base.tiktoken; do
    if [[ ! -s "$TIKTOKEN_ENCODINGS_BASE/$vocab" ]]; then
        echo "Harmony vocabulary is missing: $TIKTOKEN_ENCODINGS_BASE/$vocab" >&2
        exit 2
    fi
done
export TIKTOKEN_RS_CACHE_DIR="${TIKTOKEN_RS_CACHE_DIR:-$TIKTOKEN_ENCODINGS_BASE}"

exec vllm serve "$MODEL_DIR" \
    --served-model-name "$MODEL_NAME" \
    --host 127.0.0.1 \
    --port "$PORT" \
    --max-model-len "$MAX_MODEL_LEN" \
    --gpu-memory-utilization "$GPU_MEMORY_UTILIZATION" \
    --reasoning-parser openai_gptoss \
    --disable-log-requests
