#!/usr/bin/env bash
# 一键启动/恢复所有云端服务脚本
# 每次重新进入 Jupyter 时，仅需在终端运行：
#   cd /workspace/agent && ./serve/start_all.sh

set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
cd "$ROOT"

echo "=================================================="
echo "      AMD RTL Agent 云端全服务一键拉起脚本"
echo "=================================================="

# 0. 自动激活持久化虚拟环境（如果存在）
if [ -f "/workspace/venv/bin/activate" ]; then
    echo " [*] 自动激活持久化虚拟环境 /workspace/venv"
    source /workspace/venv/bin/activate
fi

# 1. 检查并启动 vLLM (Port 8000)
if pgrep -f "vllm.entrypoints" > /dev/null; then
    echo " [1/3] vLLM 推理服务已在运行 (Port 8000)"
else
    echo " [1/3] 正在启动 vLLM 32B 推理服务 (Port 8000)..."
    chmod +x serve/vllm.sh
    nohup ./serve/vllm.sh > /workspace/vllm.log 2>&1 &
    echo "       -> 已在后台启动，日志记录于 /workspace/vllm.log"
fi

# 2. 检查并启动 serve_api.py (Port 7860)
if pgrep -f "uvicorn serve.serve_api" > /dev/null; then
    echo " [2/3] 评测服务 serve_api 已在运行 (Port 7860)"
else
    echo " [2/3] 正在启动评测服务 serve_api (Port 7860)..."
    export FPGACHINA_TOKEN="${FPGACHINA_TOKEN:-my_secret_token_123}"
    export MODEL_NAME="Qwen/Qwen2.5-Coder-32B-Instruct-AWQ"
    nohup uvicorn serve.serve_api:app --host 127.0.0.1 --port 7860 > /workspace/serve_api.log 2>&1 &
    echo "       -> 已在后台启动，日志记录于 /workspace/serve_api.log"
fi

# 3. 启动 rc-tunnel 公网穿透
echo " [3/3] 正在拉起 Radeon Cloud 穿透隧道 (暴露 7860 端口)..."
if [ -f "/var/run/secrets/frp-self-service/install" ]; then
    /var/run/secrets/frp-self-service/install
    echo "=================================================="
    echo "正在暴露 7860 端口，请查看下方输出的公网 URL："
    echo "=================================================="
    "$HOME/.local/bin/rc-tunnel" expose --port 7860
else
    echo "⚠️ 未检测到 rc-tunnel 工具，跳过公网穿透（内部测试可直接调用 127.0.0.1）"
fi
