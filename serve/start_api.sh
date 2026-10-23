#!/usr/bin/env bash
# serve/start_api.sh -- 启动 7860 投题接收服务 (对接外部赛事方远程投题)
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/env.sh"

echo "[*] 启动官方投题服务 (守 127.0.0.1:7860)..."
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m fpga_agent.official_api
