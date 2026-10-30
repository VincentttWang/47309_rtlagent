#!/usr/bin/env bash
# Start resident processes in independent sessions; return once ready.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# 唯一配置源：env.sh。此前本脚本自行复制了一份 MODEL_NAME 默认值，
# 导致声明与启动参数长期漂移（gpt-oss-20b vs qwen3.8-27b）。
# 实例级环境（含 FPGACHINA_TOKEN），持久盘上，不进仓库
if [ -f /workspace/env.sh ]; then . /workspace/env.sh >/dev/null 2>&1 || true; fi
if [ -f "$ROOT/env.sh" ]; then
    # shellcheck disable=SC1091
    source "$ROOT/env.sh" >/dev/null 2>&1 || true
fi
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
export MODEL_PROFILE="${MODEL_PROFILE:-gptoss}"
if [ "$MODEL_PROFILE" = awq ]; then
    export MODEL_NAME="${MODEL_NAME:-qwen3-14b-awq}"
else
    export MODEL_NAME="${MODEL_NAME:-qwen3.8-27b}"
fi
# 推理后端：llamacpp（GGUF，默认，比赛使用）/ vllm
export SERVE_BACKEND="${SERVE_BACKEND:-llamacpp}"
export LLM_BASE_URL="${LLM_BASE_URL:-http://127.0.0.1:8000/v1}"
export EDA_TMP="${EDA_TMP:-/var/tmp/eda}"
export AGENT_TMP="${AGENT_TMP:-/var/tmp}"
export SELFTEST_TMP="${SELFTEST_TMP:-/var/tmp}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-16}"
export XILINXD_LICENSE_FILE="${XILINXD_LICENSE_FILE:-2100@vivado-lic.fpgachina.svc.cluster.local}"
export FLEXLM_TIMEOUT="${FLEXLM_TIMEOUT:-300000000}"
LOG_DIR="${SERVE_LOG_DIR:-/tmp/fpga-agent-serve}"
mkdir -p "$LOG_DIR" "$EDA_TMP"
# Serialize startup, but do not leave the lock descriptor with residents.
exec 9>"$LOG_DIR/start.lock"
flock -w 30 9
wait_ready() {
    local pid="$1" name="$2" waited=0
    shift 2
    until "$@"; do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "$name exited; inspect $LOG_DIR/$name.log" >&2
            return 1
        fi
        if [ "$waited" -ge "${START_TIMEOUT_S:-900}" ]; then
            echo "$name readiness timed out; inspect $LOG_DIR/$name.log" >&2
            return 1
        fi
        sleep 2
        waited=$((waited + 2))
    done
}
model_ready() {
    python3 -m fpga_agent.service_health model >/dev/null 2>&1
}
api_ready() {
    python3 -m fpga_agent.service_health api >/dev/null 2>&1
}
if [ "$SERVE_BACKEND" = vllm ]; then
    SERVE_SCRIPT="$ROOT/serve/vllm.sh"
else
    SERVE_SCRIPT="$ROOT/serve/serve_llamacpp.sh"
fi
if ! model_ready; then
    # A live endpoint serving another model must not be silently reused.
    if curl -fsS --max-time 3 "$LLM_BASE_URL/models" >/dev/null 2>&1; then
        echo "Inference endpoint is up but its model/context is incompatible; check MODEL_NAME and MAX_MODEL_LEN before restarting it." >&2
        exit 1
    fi
    setsid bash "$SERVE_SCRIPT" >"$LOG_DIR/model.log" 2>&1 </dev/null 9>&- &
    wait_ready "$!" "$SERVE_BACKEND" model_ready
fi
if [ -n "${FPGACHINA_TOKEN:-}" ]; then
    if ! api_ready; then
# 通知要求用 serve/run_api.sh 托管投题服务；那种部署方式下本脚本只起推理服务。
if [ "${START_API:-1}" = "1" ]; then
    setsid python3 -m fpga_agent.official_api >"$LOG_DIR/api.log" 2>&1 </dev/null 9>&- &
    wait_ready "$!" api api_ready
fi
    fi
else
    echo "Model ready; FPGACHINA_TOKEN is unset, HTTP endpoint not requested." >&2
fi
echo "Resident services ready. Logs: $LOG_DIR" >&2
