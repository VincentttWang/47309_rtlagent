#!/usr/bin/env bash
# Fallback inference service using Ollama ROCm.
#
# If vLLM experiences environment or dependency conflicts on the AMD cloud instance,
# Ollama provides a zero-setup, highly robust fallback for ROCm on 32GB GPUs.
#
# Usage:
#   chmod +x serve/ollama_start.sh
#   ./serve/ollama_start.sh

set -euo pipefail

# 显卡绑定与端口
export HIP_VISIBLE_DEVICES=0
export OLLAMA_HOST=127.0.0.1:11434
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1

echo "=== Ensuring Ollama daemon is running ==="
if ! pgrep -x "ollama" > /dev/null; then
    ollama serve > /tmp/ollama.log 2>&1 &
    sleep 3
fi

# 拉取 Qwen2.5-Coder 32B 的 4-bit 量化权重（约 19GB）
MODEL_TAG="qwen2.5-coder:32b-instruct-q4_K_M"
echo "=== Pulling/Verifying $MODEL_TAG ==="
ollama pull "$MODEL_TAG"

echo "=== Ollama is ready on http://127.0.0.1:11434/v1 ==="
echo "In agent/.env set:"
echo "LLM_BASE_URL=http://127.0.0.1:11434/v1"
echo "LLM_API_KEY=ollama"
echo "LLM_MODEL=$MODEL_TAG"
