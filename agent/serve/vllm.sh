#!/usr/bin/env bash
# Start the local inference service on AMD ROCm (32GB single card).
#
# Usage in AMD Jupyter Notebook terminal:
#   chmod +x serve/vllm.sh
#   ./serve/vllm.sh
#
# Environment variables matching model/MODEL.md:
#   MODEL: Path to downloaded AWQ model weights (default: /workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ)
#   PORT: 8000 (internal only, do NOT expose via rc-tunnel)
#   MAX_LEN: 16384 (16k context fits comfortably with KV cache on 32GB VRAM)
#   GPU_UTIL: 0.88 (leaves ~3.8GB margin for ROCm runtime)

set -euo pipefail

# 默认模型路径（下载自 ModelScope / 魔搭 或 HuggingFace）
MODEL="${MODEL:-/workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ}"
PORT="${PORT:-8000}"
MAX_LEN="${MAX_LEN:-16384}"
GPU_UTIL="${GPU_UTIL:-0.88}"

# 单卡运行硬约束：Radeon 平台无 XGMI 跨卡通信，严禁张量并行跨卡
export HIP_VISIBLE_DEVICES="${HIP_VISIBLE_DEVICES:-0}"

# 自动定位 AMD 官方预装的 ROCm vLLM 路径（镜像预置于 /opt/venv）
if [ -f "/opt/venv/bin/vllm" ]; then
    VLLM_BIN="/opt/venv/bin/vllm"
elif command -v vllm > /dev/null; then
    VLLM_BIN="$(which vllm)"
else
    VLLM_BIN="vllm"
fi

# 仅监听 127.0.0.1 环回口，供本机智能体调用，严禁暴露到公网
echo "=== Starting vLLM (ROCm) using $VLLM_BIN on port $PORT ==="
exec "$VLLM_BIN" serve "$MODEL" \
    --served-model-name "Qwen2.5-Coder-32B-Instruct-AWQ" \
    --quantization awq \
    --host 127.0.0.1 \
    --port "$PORT" \
    --max-model-len "$MAX_LEN" \
    --gpu-memory-utilization "$GPU_UTIL" \
    --trust-remote-code \
    --disable-log-requests
