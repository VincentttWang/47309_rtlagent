#!/usr/bin/env bash
# Serve pre-downloaded GPT-OSS (default), or MODEL_PROFILE=awq.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m fpga_agent.serve_model
