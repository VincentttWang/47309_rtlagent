#!/usr/bin/env bash
# Sequential full agent rounds. Each round = all tasks in tasks_veval, generated
# by run.sh (verilogcoder.entry) with stream grading, written to runs/vc<N>.
# Batch numbers increment by 1 per round so runs stay distinguishable.
#
# Env overrides:
#   VC_LOOP_START   first batch number        (default: next free after existing runs)
#   VC_LOOP_MAX     rounds before exit; 0 = unlimited (default 0)
#   VC_LOOP_WORKERS grading workers          (default 3)
#
# Stop everything:  pkill -f vc_loop.sh; pkill -f 'bench.py --mode agent'
set -u
cd /workspace/vc
source env.sh >/dev/null 2>&1 || true

# The backend check must not name a model. It used to grep for "gpt-oss-20b",
# which against a qwen backend never matches: every round would sit in the wait
# branch forever and look exactly like an idle queue. Ask whether the endpoint
# serves anything, and record what it found in the round header.
models() {
    curl -s -m 10 http://127.0.0.1:8000/v1/models 2>/dev/null \
        | python3 -c 'import sys,json
d=json.load(sys.stdin)
ids=[m.get("id") or m.get("name") or "" for m in (d.get("data") or d.get("models") or [])]
print(" ".join(i for i in ids if i))' 2>/dev/null
}

# Never reuse a batch number: an existing runs/vc<N> would be appended to, and
# the round would silently inherit a previous run's half-finished grading.
#
# Start above the highest number already on disk, not from 1. Scanning upward
# from 1 found `runs/vc1` free while `vc145` and `vc157` sat next to it, so a
# new round was named vc1 — lower than every round before it, and impossible to
# sort against them. Existing names are not contiguous, so the ceiling is the
# only safe starting point.
next_batch() {
    local n
    n=$(ls -d runs/vc[0-9]* 2>/dev/null \
        | grep -oE 'vc[0-9]+' | grep -oE '[0-9]+' \
        | sort -n | tail -1)
    n=$(( ${n:-0} + 1 ))
    while [ -e "runs/vc$n" ] || [ -e "runs/vc$n.log" ]; do n=$((n + 1)); done
    echo "$n"
}

START=${VC_LOOP_START:-$(next_batch)}
MAX_ROUNDS=${VC_LOOP_MAX:-0}
WORKERS=${VC_LOOP_WORKERS:-3}
EXPECT_MODEL="${MODEL_NAME:-}"
LOG=runs/vc_loop.log

N=$START
DONE=0
while :; do
    # A round against a dead backend is 145 zero-byte solutions. Wait instead.
    SERVED=$(models)
    while [ -z "$SERVED" ]; do
        echo "[$(date '+%F %T')] backend unreachable, waiting 60s" >> "$LOG"
        sleep 60
        SERVED=$(models)
    done
    if [ -n "$EXPECT_MODEL" ] && ! echo " $SERVED " | grep -q " $EXPECT_MODEL "; then
        echo "[$(date '+%F %T')] warning: MODEL_NAME=$EXPECT_MODEL but backend serves: $SERVED" >> "$LOG"
    fi
    if [ -e "runs/vc$N" ] || [ -e "runs/vc$N.log" ]; then
        echo "[$(date '+%F %T')] runs/vc$N already exists, moving to the next number" >> "$LOG"
        N=$((N + 1))
        continue
    fi
    echo "[$(date '+%F %T')] round vc$N start model=$SERVED" >> "$LOG"
    python3 scripts/bench.py --mode agent --all --grade --stream --workers "$WORKERS" --output-dir "runs/vc$N" > "runs/vc$N.log" 2>&1
    RC=$?
    echo "[$(date '+%F %T')] round vc$N finished rc=$RC log=runs/vc$N.log" >> "$LOG"
    N=$((N + 1))
    DONE=$((DONE + 1))
    if [ "$MAX_ROUNDS" -gt 0 ] && [ "$DONE" -ge "$MAX_ROUNDS" ]; then
        echo "[$(date '+%F %T')] reached VC_LOOP_MAX=$MAX_ROUNDS, loop exits" >> "$LOG"
        break
    fi
    sleep 5
done
