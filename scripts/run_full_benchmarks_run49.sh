#!/usr/bin/env bash
cd /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc
export FPGA_DEADLINE_S=900 EDA_TMP=/var/tmp/eda AGENT_TMP=/var/tmp SELFTEST_TMP=/var/tmp MAX_MODEL_LEN=24576
source ./env.sh

mkdir -p /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs
mkdir -p /workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/extra

out_mother="/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/run49"
out_extra="/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/extra/run13"

mkdir -p "$out_mother"
mkdir -p "$out_extra"

echo "=========================================================="
echo "🚀 FPGA_SocChina_2026 全量全链路双榜评测 (Run49 & Extra Run13)"
echo "启动时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "母题目录: $out_mother (145 题, tasks_veval)"
echo "拓展题目录: $out_extra (100 题, benchmt_extra_audited_v4_20261023)"
echo "=========================================================="

echo ">>> [Phase 1/2] 正在执行全量母题评测 (145 题)..."
python3 -u scripts/bench.py --mode agent --all --grade --stream --workers 3 \
    --tasks-dir /workspace/FPGA_SocChina_2026/tasks_veval \
    --output-dir "$out_mother" 2>&1 | tee "$out_mother/pipeline.log"
rc_mother=$?
echo ">>> [Phase 1/2] 全量母题完成，状态码: $rc_mother，结束时间: $(date '+%Y-%m-%d %H:%M:%S')"

echo ">>> [Phase 2/2] 正在执行全量拓展题评测 (100 题)..."
python3 -u scripts/bench.py --mode agent --all --grade --stream --workers 3 \
    --tasks-dir /workspace/WYH_FPGA_SocChina/datasets/benchmt_extra_audited_v4_20261023 \
    --output-dir "$out_extra" 2>&1 | tee "$out_extra/pipeline.log"
rc_extra=$?
echo ">>> [Phase 2/2] 全量拓展题完成，状态码: $rc_extra，结束时间: $(date '+%Y-%m-%d %H:%M:%S')"

echo "=========================================================="
echo "全部评测完成!"
echo "完成时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "母题结果: $out_mother (退出码: $rc_mother)"
echo "拓展题结果: $out_extra (退出码: $rc_extra)"
echo "=========================================================="

