import subprocess

script = """#!/usr/bin/env bash
set -e
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
export FPGA_DEADLINE_S=900 EDA_TMP=/var/tmp/eda AGENT_TMP=/var/tmp SELFTEST_TMP=/var/tmp MAX_MODEL_LEN=24576
source ./env.sh

out="$(python3 -c 'from pathlib import Path; from scripts.bench import allocate_run_directory; print(allocate_run_directory(Path("runs/extra")))')"
echo "Starting Extra regression in: $out"
python3 -u scripts/bench.py --mode agent --tasks 25 65 81 129 143 147 166 --grade --stream --workers 3 --tasks-dir /workspace/WYH_FPGA_SocChina/datasets/benchmt_extra100_v1 --output-dir "$out"
"""

p = subprocess.Popen(["ssh", "amd-cloud", "bash"], stdin=subprocess.PIPE)
p.communicate(input=script.replace('\r\n', '\n').encode('utf-8'))
raise SystemExit(p.returncode)
