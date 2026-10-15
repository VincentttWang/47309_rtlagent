#!/usr/bin/env bash
# 一键批量运行官方全量有效题集 (145 题) 的 Baseline 生成
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 加载全局环境
if [ -f env.sh ]; then
    source env.sh
fi

# 检查推理服务是否可用
if ! curl -fsS --max-time 3 "${LLM_BASE_URL:-http://127.0.0.1:8000/v1}/models" >/dev/null 2>&1; then
    echo "[!] 推理服务未就绪 (http://127.0.0.1:8000/v1)，正在尝试启动..."
    ./serve/start.sh
fi

# 执行全量 145 题批量运行
python3 scripts/run_batch_baseline.py "$@"
