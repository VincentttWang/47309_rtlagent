#!/usr/bin/env bash
# Official RTL task entry: run.sh <input_dir> <output_dir>.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 自动加载全局环境变量（包含 MODEL_NAME, LLM_BASE_URL, Vivado 路径, EDA_TMP 等）
if [ -f "$ROOT/env.sh" ]; then
    source "$ROOT/env.sh" >/dev/null 2>&1 || true
fi

export MODEL_NAME="${MODEL_NAME:-qwen3.8-27b}"
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
export FPGA_TASK_PROCESS_GROUP=1

# 题型路由（默认关闭；VC_ROUTE=1 且对方包存在时才生效）。
# 判据是题面结构特征（K-map / 真值表 / one-hot 边表），不是题名；
# 任何异常都回落到 fpga_agent，因此最坏情况与未启用时完全一致。
if [ "${VC_ROUTE:-0}" = "1" ] && [ -d "$ROOT/agent/verilogcoder" ]; then
    _branch=$(python3 "$ROOT/scripts/route.py" "$1/prompt.txt" 2>/dev/null || echo fpga_agent)
    if [ "$_branch" = "verilogcoder" ]; then
        echo "[route] verilogcoder" >&2
        exec python3 -m verilogcoder.entry "$1" "$2"
    fi
    echo "[route] fpga_agent" >&2
fi

exec python3 -m fpga_agent.official_entry "$1" "$2"

