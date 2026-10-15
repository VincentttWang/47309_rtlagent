#!/usr/bin/env bash
# 在 AMD 单张 32GB 显卡上启动 vLLM 推理服务 (适用于 Qwen2.5-Coder / Qwen3 AWQ 模型)
set -eo pipefail

MODEL_DIR="${MODEL_DIR:-/workspace/models/Qwen2.5-Coder-14B-Instruct-AWQ}"
MODEL_NAME="${MODEL_NAME:-qwen-14b-awq}"
PORT="${PORT:-8000}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-8192}"
GPU_UTIL="${GPU_MEMORY_UTILIZATION:-0.85}"

export HSA_OVERRIDE_GFX_VERSION=11.0.0
export HIP_VISIBLE_DEVICES=0

if [ ! -d "$MODEL_DIR" ]; then
    echo "[!] 错误: 未在永久卷找到模型目录: $MODEL_DIR" >&2
    echo "    请确认模型已下载至 /workspace/models/" >&2
    exit 2
fi

echo "[*] 启动 vLLM 服务: 模型=$MODEL_NAME, 权重路径=$MODEL_DIR, 端口=$PORT, 最大长度=$MAX_MODEL_LEN, 显存利用率=$GPU_UTIL"

exec vllm serve "$MODEL_DIR" \
    --served-model-name "$MODEL_NAME" \
    --host 127.0.0.1 \
    --port "$PORT" \
    --max-model-len "$MAX_MODEL_LEN" \
    --gpu-memory-utilization "$GPU_UTIL" \
    --enforce-eager \
    --trust-remote-code \
    --disable-log-requests
