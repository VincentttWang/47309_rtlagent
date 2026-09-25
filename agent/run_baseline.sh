#!/usr/bin/env bash
# 基线入口：同一推理服务，绕过智能体与技能包
# 提示词仅含题目本身，单次生成、不重试、不调用工具。
# 用法：
#   官方评测契约：./run_baseline.sh <input_dir> <output_dir>
#   本地自测调用：./run_baseline.sh <problem_name>
set -euo pipefail
cd "$(dirname "$0")"

if [ -f "/workspace/venv/bin/python3" ]; then
    PYTHON="/workspace/venv/bin/python3"
else
    PYTHON="${PYTHON:-python3}"
fi

if [ $# -ge 2 ]; then
    IN="$1"
    OUT="$2"
    mkdir -p "$OUT"
    exec "$PYTHON" -m agent.cli --input "$IN" --output "$OUT" --baseline
else
    PROBLEM="${1:?用法: ./run_baseline.sh <input_dir> <output_dir> 或 ./run_baseline.sh <problem_name>}"
    exec "$PYTHON" -m agent.cli --problem "$PROBLEM" --baseline
fi
