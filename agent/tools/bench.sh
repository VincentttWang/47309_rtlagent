#!/usr/bin/env bash
# 模型/配置对比工具：同一题集、同一流程下跑多个模型，结果分目录存放。
#
# 用法：
#   ./tools/bench.sh <model> <tag> [limit] [extra args...]
#
# 例：
#   ./tools/bench.sh Qwen/Qwen2.5-7B-Instruct qwen25-7b 20 --verify --repair 2
#   ./tools/bench.sh Qwen/Qwen3-Coder-30B-A3B-Instruct coder30b 20 --verify --repair 2
#
# 跑完后用 `python -m agent.report` 汇总对比。
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${1:?用法: ./tools/bench.sh <model> <tag> [limit] [extra args...]}"
TAG="${2:?缺少 tag}"
LIMIT="${3:-10}"
shift 3 || shift $#

PYTHON="${PYTHON:-python}"
echo ">>> 模型=$MODEL  标签=$TAG  题数=$LIMIT  附加参数: $*"

LLM_MODEL="$MODEL" "$PYTHON" -m agent.cli \
  --all --limit "$LIMIT" --concurrency "${CONCURRENCY:-6}" --tag "$TAG" "$@"

echo
"$PYTHON" -m agent.report
