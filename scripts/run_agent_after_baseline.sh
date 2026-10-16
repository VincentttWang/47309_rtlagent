#!/usr/bin/env bash
# ==============================================================================
#  自动接力: 等待当前 Baseline 生成结束 -> 同步启动 Agent 生成 + 实时流水线判级
# ==============================================================================
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -f env.sh ]; then
    source env.sh
fi

echo -e "\n=============================================================================="
echo -e " 🚀 自动化接力守护进程已启动"
echo -e " 模式: 等待当前 Baseline 生成结束 -> 同步启动 Agent 生成 + 实时流水线并发判级"
echo -e " 说明: 不重复触碰当前的 Baseline 评测，无缝接力 Agent"
echo -e "==============================================================================\n"

is_baseline_generating() {
    ps -eo cmd | grep -E "run_batch_baseline.*baseline|run_baseline\.sh|baseline\.py" | grep -v "grep" | grep -v "watch_and_grade" | grep -v "run_agent_after_baseline" >/dev/null 2>&1
}

# 1. 监听当前正在运行的 Baseline 生成进程
if is_baseline_generating; then
    echo "[*] 检测到 Baseline 生成进程正在运行中，守护进程进入静默监听..."
    while is_baseline_generating; do
        if [ -d "runs/baseline_all" ]; then
            done_count=$(find runs/baseline_all -name "solution.v" -size +0c 2>/dev/null | wc -l || echo 0)
            echo -ne "\r[*] [$(date '+%H:%M:%S')] 等待 Baseline 生成结束... 当前已生成: [${done_count}/145] "
        else
            echo -ne "\r[*] [$(date '+%H:%M:%S')] 等待 Baseline 生成产物... "
        fi
        sleep 10
    done
    echo -e "\n[*] [$(date '+%H:%M:%S')] 🎉 Baseline 生成进程已完全结束！"
else
    echo "[*] 未检测到运行中的 Baseline 生成进程，立即进入 Agent 生成与评测阶段。"
fi

sleep 3

# 2. 同步启动 Agent 生成 与 Agent 实时流水线并发评级
echo -e "\n------------------------------------------------------------------------------"
echo -e " 🤖 正在同步启动: Agent 生成 (全量 145 题) + 实时流水线判级 (8 Workers 并发)..."
echo -e "------------------------------------------------------------------------------"

# 后台启动 Agent 求解生成进程
python3 scripts/run_batch_baseline.py \
    --mode agent \
    --tasks-dir tasks_veval \
    --output-dir runs/agent_all > runs/agent_batch.log 2>&1 &
GEN_PID=$!

echo "[*] Agent 生成进程已在后台启动 (PID: $GEN_PID, 详细日志: runs/agent_batch.log)"
echo "[*] 启动 Agent 实时流水线评测监听器 (生成一道即判一道，8进程并发跑 Vivado)..."

# 前台运行实时监听判级器，生成一道即判一道，8进程并发跑 Vivado
python3 scripts/watch_and_grade.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/agent_all \
    --mode agent \
    --workers 8

# 等待生成进程安全结束
wait $GEN_PID 2>/dev/null || true

echo -e "\n=============================================================================="
echo -e " 🏆 Agent 生成与评测已全部达成！所有结果保存在 runs/agent_all/grading/"
echo -e "==============================================================================\n"

# 3. 如果 baseline 的评测报告已就绪，自动打印终局对比总结
if [ -f "runs/baseline_all/grading/grade_report.json" ] && [ -f "runs/agent_all/grading/grade_report.json" ]; then
    python3 - << 'EOF'
import json
from pathlib import Path

b_rep = json.loads(Path("runs/baseline_all/grading/grade_report.json").read_text(encoding="utf-8"))
a_rep = json.loads(Path("runs/agent_all/grading/grade_report.json").read_text(encoding="utf-8"))

from scripts.grading_report import paired_scores
try:
    comparison = paired_scores(b_rep, a_rep)
except ValueError as exc:
    print(f"暂不比较增益：{exc}")
    raise SystemExit(0)
b_p1, a_p1 = comparison["baseline"], comparison["agent"]
gain, gain_score = comparison["gain"], comparison["gain_score"]

print("="*75)
print(" 开发集同题范围对比 (Baseline vs Agent，非官方最终成绩)")
print("="*75)
print(f" Baseline Pass@1:        {b_p1:.4f}  (能力项得分: {b_p1*30:.2f} / 30.0)")
print(f" Agent    Pass@1:        {a_p1:.4f}  (能力项得分: {a_p1*30:.2f} / 30.0)")
print(f" -------------------------------------------------------------------------")
print(f" 绝对提升幅度:           {a_p1 - b_p1:+.4f} ({(a_p1 - b_p1)*100:+.2f}%)")
print(f" 官方归一化增益 g:       {gain:.4f}")
print(f" 算法增益项得分 (40分制): \033[1;32m{gain_score:.2f} / 40.0\033[0m")
print(f" 能力与增益小计:         \033[1;32m{a_p1*30 + gain_score:.2f} / 70.0\033[0m")
print("="*75)
EOF
fi
