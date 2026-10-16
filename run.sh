#!/usr/bin/env bash
# Official RTL task entry: run.sh <input_dir> <output_dir>.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 自动加载全局环境变量（包含 MODEL_NAME, LLM_BASE_URL, Vivado 路径, EDA_TMP 等）
if [ -f "$ROOT/env.sh" ]; then
    source "$ROOT/env.sh" >/dev/null 2>&1 || true
fi

export MODEL_NAME="${MODEL_NAME:-gpt-oss-20b}"
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
export FPGA_TASK_PROCESS_GROUP=1

exec python3 -m fpga_agent.official_entry "$1" "$2"

