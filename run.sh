#!/usr/bin/env bash
# Official RTL task entry: run.sh <input_dir> <output_dir>.
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$ROOT/agent${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m fpga_agent.official_entry "$1" "$2"
