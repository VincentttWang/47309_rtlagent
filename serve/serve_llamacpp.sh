#!/usr/bin/env bash
# 使用官方镜像自带的预编译 Llamacpp server (ROCm gfx110x 架构优化版)
set -eo pipefail

MODEL_GGUF="${MODEL_GGUF:-/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf}"
MODEL_NAME="${MODEL_NAME:-qwen3.8-27b}"
PORT="${PORT:-8000}"
CTX_SIZE="${CTX_SIZE:-24576}"
# One slot: the agent and the baseline share this endpoint, so requests queue
# instead of splitting a fixed-speed card and missing their deadlines.
SLOTS="${SLOTS:-1}"

export HSA_OVERRIDE_GFX_VERSION=11.0.0
export HIP_VISIBLE_DEVICES=0

LLAMA_SERVER_BIN="$(which llama-server 2>/dev/null || which /usr/local/bin/llama-server 2>/dev/null || echo '')"
if [ -z "$LLAMA_SERVER_BIN" ] || [ ! -x "$LLAMA_SERVER_BIN" ]; then
    echo "[!] 未找到可执行的 llama-server，请检查镜像环境预编译路径" >&2
    exit 2
fi

if [ ! -f "$MODEL_GGUF" ]; then
    echo "[!] 错误: 未在永久卷找到 GGUF 模型文件: $MODEL_GGUF" >&2
    echo "    请确认模型已存入 /workspace/models/" >&2
    exit 2
fi

echo "[*] 启动 Llamacpp server: 模型=$MODEL_NAME, 路径=$MODEL_GGUF, 端口=$PORT, 上下文=$CTX_SIZE"

exec "$LLAMA_SERVER_BIN" \
    -m "$MODEL_GGUF" \
    --host 127.0.0.1 \
    --port "$PORT" \
    --alias "$MODEL_NAME" \
    -c "$CTX_SIZE" \
    -np "$SLOTS" \
    -ngl 99 \
    --threads 8
