#!/usr/bin/env bash
# Sequential full agent rounds. Each round = all tasks in tasks_veval, generated
# by run.sh (verilogcoder.entry) with stream grading, written to runs/vc<N>.
# Batch numbers increment by 1 per round so runs stay distinguishable.
#
# Env overrides:
#   VC_LOOP_START   first batch number        (default 157)
#   VC_LOOP_MAX     rounds before exit; 0 = unlimited (default 0)
#   VC_LOOP_WORKERS grading workers          (default 3)
#
# Stop everything:  pkill -f vc_loop.sh; pkill -f 'bench.py --mode agent'
set -u
cd /workspace/vc
source env.sh >/dev/null 2>&1 || true

START=${VC_LOOP_START:-157}
MAX_ROUNDS=${VC_LOOP_MAX:-0}
WORKERS=${VC_LOOP_WORKERS:-3}
LOG=runs/vc_loop.log

N=$START
DONE=0
while :; do
    # A round against a dead backend is 145 zero-byte solutions. Wait instead.
    until curl -s -m 10 http://127.0.0.1:8000/v1/models 2>/dev/null | grep -q gpt-oss-20b; do
        echo "[$(date '+%F %T')] vLLM unreachable, waiting 60s" >> "$LOG"
        sleep 60
    done
    echo "[$(date '+%F %T')] round vc$N start" >> "$LOG"
    python3 scripts/bench.py --mode agent --all --grade --stream --workers "$WORKERS" --output-dir "runs/vc$N" > "runs/vc$N.log" 2>&1
    RC=$?
    echo "[$(date '+%F %T')] round vc$N finished rc=$RC" >> "$LOG"
    N=$((N + 1))
    DONE=$((DONE + 1))
    if [ "$MAX_ROUNDS" -gt 0 ] && [ "$DONE" -ge "$MAX_ROUNDS" ]; then
        echo "[$(date '+%F %T')] reached VC_LOOP_MAX=$MAX_ROUNDS, loop exits" >> "$LOG"
        break
    fi
    sleep 5
done
