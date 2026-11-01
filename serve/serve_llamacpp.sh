#!/usr/bin/env bash
# 本地离线推理服务：llama.cpp / GGUF（Qwen3.8-27B Q6_K，单卡 W7900 32GB 预算内）
#
# 关键约束（改动前请先读）：
#   1. -c 是「所有 slot 的总上下文」，单请求可用上下文 = -c / -np；
#      因此 -c 36864 -np 2 → 每请求 18432，与 manifest.context.max_model_len 一致。
#   2. --alias 必须等于 MODEL_NAME，否则 /v1/models 返回的是权重路径，
#      fpga_agent.service_health 会判定服务不健康并触发重启。
#   3. 显存预算：权重 22.22 GB + KV/MTP 草稿状态约 3.3 GB + 运行时约 1 GB ≈ 26.6 GB（实测）< 32 GB。
#      提高 -np 或 -c 前必须重新核算，超过 32 GB 即违反赛题单卡限制。
#   4. --spec-type draft-mtp 启用模型自带的 MTP 头做投机解码（见下方注释），
#      这是把解码从 25 tok/s 提到 47~55 tok/s 的唯一手段，不要删。
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

MODEL_NAME="${MODEL_NAME:-qwen3.8-27b}"
MODEL_GGUF="${MODEL_GGUF:-/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf}"
PORT="${PORT:-8000}"
CTX_SIZE="${CTX_SIZE:-36864}"
PARALLEL="${PARALLEL:-2}"
THREADS="${THREADS:-8}"
# MTP 自投机解码。该 GGUF 带 qwen35.nextn 头（blk.64.nextn.*，约 30 MB）；
# 不显式启用时 llama.cpp 会以 "unused tensor ... ignoring" 静默丢弃，
# 解码性能直接少一半（实测 25.2 → 54.9 tok/s）。设为 none 可一键回退。
SPEC_TYPE="${SPEC_TYPE:-draft-mtp}"

export HSA_OVERRIDE_GFX_VERSION=11.0.0
export HIP_VISIBLE_DEVICES=0

LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-$(command -v llama-server || true)}"
if [ -z "$LLAMA_SERVER_BIN" ] && [ -x /opt/llamacpp/llama-server ]; then
    LLAMA_SERVER_BIN=/opt/llamacpp/llama-server
fi
if [ -z "$LLAMA_SERVER_BIN" ] || [ ! -x "$LLAMA_SERVER_BIN" ]; then
    echo "[!] 未找到可执行的 llama-server（尝试 PATH 与 /opt/llamacpp/llama-server）" >&2
    exit 2
fi

if [ ! -f "$MODEL_GGUF" ]; then
    echo "[!] 未找到 GGUF 权重: $MODEL_GGUF" >&2
    echo "    可用权重:" >&2
    find "$(dirname "$MODEL_GGUF")" -maxdepth 1 -name '*.gguf' -printf '      %p\n' 2>/dev/null >&2 || true
    exit 2
fi

echo "[*] 启动 llama-server: model=$MODEL_NAME gguf=$MODEL_GGUF port=$PORT ctx=$CTX_SIZE np=$PARALLEL spec=$SPEC_TYPE"

exec "$LLAMA_SERVER_BIN" \
    -m "$MODEL_GGUF" \
    --host 127.0.0.1 \
    --port "$PORT" \
    --alias "$MODEL_NAME" \
    -ngl 99 \
    --jinja \
    -c "$CTX_SIZE" \
    -np "$PARALLEL" \
    -t "$THREADS" \
    -tb "$THREADS" \
    -b 2048 \
    -ub 2048 \
    --flash-attn on \
    --spec-type "$SPEC_TYPE" \
    --reasoning-effort low \
    --reasoning-budget 512
