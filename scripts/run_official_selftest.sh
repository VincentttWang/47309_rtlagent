#!/usr/bin/env bash
# Linux/WSL: run the pinned organiser harness against this Agent, both modes.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
export LLM_BACKEND=openai
export MODEL_NAME="${MODEL_NAME:-gpt-oss-20b}"
export LLM_BASE_URL="${LLM_BASE_URL:-http://127.0.0.1:8000/v1}"
export EDA_TMP="${EDA_TMP:-/tmp/eda}"
export SELFTEST_TMP="${SELFTEST_TMP:-/tmp/eda}"
export OUT_DIR="${OUT_DIR:-$ROOT/runs/gptoss/paired/official_$(date +%Y%m%d_%H%M%S)}"
chmod +x "$ROOT/run.sh" "$ROOT/run_baseline.sh"
# Keep the organiser files intact. The --agent option selects our root entry.
# Pass --tasks <converted_tasks> and --samples 5; --check needs no model call.
exec bash "$ROOT/tools/official_selftest/run_selftest.sh" --agent "$ROOT" "$@"
