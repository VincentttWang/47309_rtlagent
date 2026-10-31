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

# 题型路由：表类题（K-map / 真值表 / one-hot 边表）交给 cxd_pipeline，
# 其余一律走本仓库的 fpga_agent。判据是题面结构特征，不是题名。
#
# 合规闸门：cxd_pipeline 保留着 *_synth 回退路径，那条路径由 Python 直接拼出
# RTL，规则要求设计由模型生成。这里在跑完后检查 trace，只要出现 *_synth 就
# 丢弃它的产物，用我们自己的智能体重做——宁可慢，不能违规。
if [ "${VC_ROUTE:-1}" = "1" ] && [ -d "$ROOT/agent/cxd_pipeline" ]; then
    _branch=$(python3 "$ROOT/scripts/route.py" "$1/prompt.txt" 2>/dev/null || echo fpga_agent)
    if [ "$_branch" = "cxd_pipeline" ]; then
        echo "[route] cxd_pipeline" >&2
        _route_t0=$(date +%s)
        if ! python3 -m cxd_pipeline.entry "$1" "$2" || [ ! -s "$2/solution.v" ]; then
            echo "[route] cxd_pipeline produced nothing usable, falling back" >&2
            _left=$(( ${FPGA_DEADLINE_S:-876} - ($(date +%s) - ${_route_t0:-$(date +%s)}) - 25 ))
            [ "$_left" -lt 60 ] && _left=60
            export FPGA_DEADLINE_S="$_left"
            export FPGA_TRACE_APPEND=1
            rm -f "$2/solution.v"
            exec python3 -m fpga_agent.official_entry "$1" "$2"
        fi
        # 事件在两个地方写：task.record 写 "stage"，_write_trace 写 "event"/"name"。
# 只匹配 "name" 会漏掉实时写入的全部 synth 记录，闸门等于没装。
if grep -qE '"(name|stage|event|tool)"[[:space:]]*:[[:space:]]*"[a-z_]*_synth"' "$2/trace.jsonl" 2>/dev/null; then
            echo "[route] synth path detected, discarding and redoing with fpga_agent" >&2
            _left=$(( ${FPGA_DEADLINE_S:-876} - ($(date +%s) - ${_route_t0:-$(date +%s)}) - 25 ))
            [ "$_left" -lt 60 ] && _left=60
            export FPGA_DEADLINE_S="$_left"
            export FPGA_TRACE_APPEND=1
            rm -f "$2/solution.v"
            exec python3 -m fpga_agent.official_entry "$1" "$2"
        fi
        exit 0
    fi
fi

exec python3 -m fpga_agent.official_entry "$1" "$2"

