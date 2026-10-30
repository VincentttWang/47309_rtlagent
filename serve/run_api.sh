#!/usr/bin/env bash
# 投题服务守护进程：进程退出后 2 秒自动重启（docs/API_CONTRACT.md 第七节要求）。
# 用法：serve/run_api.sh {start|stop|status}
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# 实例级环境（含 FPGACHINA_TOKEN），持久盘上，不进仓库
if [ -f /workspace/env.sh ]; then . /workspace/env.sh >/dev/null 2>&1 || true; fi
if [ -f "$ROOT/env.sh" ]; then . "$ROOT/env.sh" >/dev/null 2>&1 || true; fi

LOG_DIR="${SERVE_LOG_DIR:-/tmp/fpga-agent-serve}"
LOG="$LOG_DIR/api.log"
SUP_PID_FILE="$LOG_DIR/api.supervisor.pid"
CHILD_PID_FILE="$LOG_DIR/api.child.pid"
PORT="${FPGA_API_PORT:-7860}"
mkdir -p "$LOG_DIR"

export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
command -v python3 >/dev/null 2>&1 || export PATH="/opt/python/bin:$PATH"

alive() { [ -f "$SUP_PID_FILE" ] && kill -0 "$(cat "$SUP_PID_FILE" 2>/dev/null)" 2>/dev/null; }

supervise() {
  echo $$ >"$SUP_PID_FILE"
  trap 'kill -TERM "$(cat "$CHILD_PID_FILE" 2>/dev/null)" 2>/dev/null; rm -f "$SUP_PID_FILE" "$CHILD_PID_FILE"; exit 0' TERM INT
  while :; do
    python3 -m fpga_agent.official_api >>"$LOG" 2>&1 &
    child=$!
    echo "$child" >"$CHILD_PID_FILE"
    wait "$child"
    rc=$?
    echo "[$(date -u +%H:%M:%S)] official_api exited rc=$rc; restarting in 2s" >>"$LOG"
    sleep 2
  done
}

case "${1:-start}" in
  start)
    if alive; then echo "already running (supervisor $(cat "$SUP_PID_FILE"))"; exit 0; fi
    setsid bash "$0" _supervise >/dev/null 2>&1 </dev/null &
    sleep 1
    if alive; then echo "started: supervisor $(cat "$SUP_PID_FILE"), child $(cat "$CHILD_PID_FILE" 2>/dev/null), port $PORT"
    else echo "failed to start" >&2; exit 1; fi
    ;;
  stop)
    if alive; then
      kill -TERM "$(cat "$SUP_PID_FILE")" 2>/dev/null
      sleep 1
      kill -KILL "$(cat "$SUP_PID_FILE" 2>/dev/null)" 2>/dev/null
      kill -TERM "$(cat "$CHILD_PID_FILE" 2>/dev/null)" 2>/dev/null
      rm -f "$SUP_PID_FILE" "$CHILD_PID_FILE"
      echo "stopped"
    else echo "not running"; fi
    ;;
  status)
    if alive; then
      echo "supervisor: $(cat "$SUP_PID_FILE")  child: $(cat "$CHILD_PID_FILE" 2>/dev/null)  port: $PORT"
      curl -s -o /dev/null -w "health: HTTP %{http_code}\n" --noproxy '*' -m 3 "http://127.0.0.1:$PORT/v1/health"
    else echo "not running"; fi
    ;;
  _supervise) supervise ;;
  *) echo "usage: $0 {start|stop|status}" >&2; exit 2 ;;
esac
