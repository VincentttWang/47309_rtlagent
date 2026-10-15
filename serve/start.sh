#!/usr/bin/env bash
# serve/start.sh -- 拉起所有常驻服务并等待就绪后返回 0 (完全符合官方 API_CONTRACT 第 8 节规范)
# 
# 两个场景均适用：
#   1. 远程投题 (正式方式)：队伍执行 ./serve/start.sh 确认推理引擎就绪，然后拉起 7860 投题接收服务；
#   2. 容器重建 (退路模式)：赛事方执行一次 ./serve/start.sh，随后直接逐题调用 run.sh / run_baseline.sh。

set -eo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
LOG_DIR="${SERVE_LOG_DIR:-/tmp/serve-logs}"
LLM_PORT="${PORT:-8000}"
START_TIMEOUT_S="${START_TIMEOUT_S:-900}"

mkdir -p "$LOG_DIR"

# 加载环境定义 (如果存在)
if [ -f "$ROOT/env.sh" ]; then
    # shellcheck disable=SC1090
    source "$ROOT/env.sh"
fi

wait_ready() {
    local name="$1" url="$2" pid="$3" waited=0
    echo "start.sh: 等待 $name 就绪 ($url)..." >&2
    while ! curl -sf -o /dev/null "$url"; do
        if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
            echo "start.sh: [错误] $name 进程在启动过程中异常退出，查看日志: $LOG_DIR/$name.log" >&2
            tail -n 25 "$LOG_DIR/$name.log" >&2 || true
            return 1
        fi
        if [ "$waited" -ge "$START_TIMEOUT_S" ]; then
            echo "start.sh: [超时] $name 超过 ${START_TIMEOUT_S}s 仍未就绪，查看日志: $LOG_DIR/$name.log" >&2
            return 1
        fi
        sleep 5
        waited=$((waited + 5))
    done
    echo "start.sh: $name 已就绪 ($url)" >&2
}

# --- 1. /tmp/eda 本地盘自动清理循环 ---------------------------------------
EDA_TMP="${EDA_TMP:-/tmp/eda}"
mkdir -p "$EDA_TMP"
setsid flock -n "$EDA_TMP/.cleanup.lock" bash -c '
    while :; do
        for d in "$1"/*/; do
            [ -d "$d" ] || continue
            [ -n "$(find "$d" -mmin -120 -print -quit 2>/dev/null)" ] && continue
            rm -rf "$d"
        done
        sleep 600
    done' cleanup "$EDA_TMP" >/dev/null 2>&1 </dev/null &

# --- 2. 内部推理服务 (8000 端口，绑定 127.0.0.1，不暴露公网) ----------------
LLM_URL="http://127.0.0.1:$LLM_PORT/v1/models"
if curl -sf -o /dev/null "$LLM_URL"; then
    echo "start.sh: 推理服务已经在 $LLM_PORT 运行，无需重复启动" >&2
else
    # 优先检测镜像内置的预编译 Llamacpp server 或 vLLM
    if [ -f "$HERE/serve_llamacpp.sh" ] && [ -n "$(which llama-server 2>/dev/null || true)" ] && [ -f "${MODEL_GGUF:-/workspace/models/Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf}" ]; then
        echo "start.sh: 检测到 GGUF 格式与预编译 llama-server，使用 llamacpp 启动..." >&2
        setsid "$HERE/serve_llamacpp.sh" >"$LOG_DIR/llm.log" 2>&1 </dev/null &
        wait_ready llamacpp "$LLM_URL" "$!"
    elif [ -f "$HERE/serve_vllm_qwen.sh" ]; then
        echo "start.sh: 使用 vLLM 启动推理服务..." >&2
        setsid "$HERE/serve_vllm_qwen.sh" >"$LOG_DIR/llm.log" 2>&1 </dev/null &
        wait_ready vllm "$LLM_URL" "$!"
    elif [ -f "$HERE/vllm.sh" ]; then
        setsid "$HERE/vllm.sh" >"$LOG_DIR/llm.log" 2>&1 </dev/null &
        wait_ready vllm "$LLM_URL" "$!"
    else
        echo "start.sh: 未找到适用的启动脚本，请检查 serve/ 目录" >&2
        exit 1
    fi
fi

echo "start.sh: 全部常驻服务已启动就绪 (Return 0)" >&2
exit 0
