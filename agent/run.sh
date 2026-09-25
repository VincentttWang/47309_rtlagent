#!/usr/bin/env bash
# 单题入口：读题 → 产出代码（走智能体与技能包）
# 用法：
#   官方评测契约：./run.sh <input_dir> <output_dir>
#   本地自测调用：./run.sh <problem_name>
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
    exec "$PYTHON" -m agent.cli --input "$IN" --output "$OUT"
else
    PROBLEM="${1:?用法: ./run.sh <input_dir> <output_dir> 或 ./run.sh <problem_name>}"
    exec "$PYTHON" -m agent.cli --problem "$PROBLEM"
fi
