#!/usr/bin/env bash
# ==============================================================================
#  自动化流水线: 监听 Baseline 完成 -> 自动启动 Agent -> 极速并发判级 -> 计算最终增益
# ==============================================================================
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -f env.sh ]; then
    source env.sh
fi

AUTO_SHUTDOWN=0
for arg in "$@"; do
    if [ "$arg" == "--shutdown" ]; then
        AUTO_SHUTDOWN=1
    fi
done

echo -e "\n=============================================================================="
echo -e " 🚀 自动化接力守护进程启动: [Baseline 监控] -> [Agent 求解] -> [并发评测与算分]"
echo -e " 工作目录: $ROOT"
echo -e " 自动关机: $( [ "$AUTO_SHUTDOWN" -eq 1 ] && echo "是 (全部完成后关机省算力)" || echo "否" )"
echo -e "==============================================================================\n"

is_baseline_running() {
    ps -eo cmd | grep -E "run_batch_baseline.*baseline|baseline\.py" | grep -v "grep" | grep -v "run_agent_after_baseline" >/dev/null 2>&1
}

# 1. 循环等待 Baseline 完成
if is_baseline_running; then
    echo "[*] 检测到 Baseline 正在运行中，守护进程进入监听状态..."
    while is_baseline_running; do
        if [ -d "runs/baseline_all" ]; then
            done_count=$(find runs/baseline_all -name "solution.v" -size +0c 2>/dev/null | wc -l || echo 0)
            echo -ne "\r[*] [$(date '+%H:%M:%S')] 正在等待 Baseline 结束... 当前产物: [${done_count}/145] "
        else
            echo -ne "\r[*] [$(date '+%H:%M:%S')] 正在等待 Baseline 生成产物... "
        fi
        sleep 10
    done
    echo -e "\n[*] [$(date '+%H:%M:%S')] Baseline 生成进程已完全结束！"
else
    echo "[*] 当前没有正在运行的 Baseline 进程，直接进入评测与 Agent 执行阶段。"
fi

# 确保文件完全刷盘
sleep 2

# 2. 步骤一: 对已生成的 Baseline 产物进行 8 进程极速判级
echo -e "\n------------------------------------------------------------------------------"
echo -e " 📊 [步骤 1/4] 对 Baseline 产物进行 8 进程并行极速判级..."
echo -e "------------------------------------------------------------------------------"
python3 scripts/grade_solutions.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/baseline_all \
    --workers 8 \
    --mode baseline

# 3. 步骤二: 无缝启动全量 145 题 Agent 批量生成
echo -e "\n------------------------------------------------------------------------------"
echo -e " 🤖 [步骤 2/4] 无缝启动全量 145 题 Agent 智能体批处理求解..."
echo -e "------------------------------------------------------------------------------"
python3 scripts/run_batch_baseline.py \
    --mode agent \
    --tasks-dir tasks_veval \
    --output-dir runs/agent_all

# 4. 步骤三: 对 Agent 产物进行 8 进程极速判级
echo -e "\n------------------------------------------------------------------------------"
echo -e " 📊 [步骤 3/4] 对 Agent 产物进行 8 进程并行极速判级..."
echo -e "------------------------------------------------------------------------------"
python3 scripts/grade_solutions.py \
    --tasks-dir tasks_veval \
    --solutions-dir runs/agent_all \
    --workers 8 \
    --mode agent

# 5. 步骤四: 官方公式对齐，计算归一化增益与综合总分
echo -e "\n------------------------------------------------------------------------------"
echo -e " 🏆 [步骤 4/4] 汇总官方成绩指标与算法归一化增益..."
echo -e "------------------------------------------------------------------------------"
python3 - << 'EOF'
import json
from pathlib import Path

b_file = Path("runs/baseline_all/grading/grade_report.json")
a_file = Path("runs/agent_all/grading/grade_report.json")

if not b_file.is_file() or not a_file.is_file():
    print("[!] 评测报告缺失，请检查判级日志。")
    exit(0)

b_rep = json.loads(b_file.read_text(encoding="utf-8"))
a_rep = json.loads(a_file.read_text(encoding="utf-8"))

b_p1 = b_rep.get("pass_at_1_mean", 0.0)
a_p1 = a_rep.get("pass_at_1_mean", 0.0)

gap = 1.0 - b_p1
gain = (a_p1 - b_p1) / gap if gap > 1e-6 else 0.0
gain_score = min(40.0, max(0.0, (gain / 0.6) * 40.0))
agent_cap_score = a_p1 * 30.0
baseline_cap_score = b_p1 * 30.0

print("\n" + "="*75)
print(" 🎯 官方终局成绩汇总表 (Baseline vs Agent)")
print("="*75)
print(f" 评测基准有效题数:       {b_rep.get('valid_count', 145)} 道")
print(f" -------------------------------------------------------------------------")
print(f" Baseline Pass@1:        {b_p1:.4f}  (能力项得分: {baseline_cap_score:.2f} / 30.0)")
print(f" Agent    Pass@1:        {a_p1:.4f}  (能力项得分: {agent_cap_score:.2f} / 30.0)")
print(f" -------------------------------------------------------------------------")
print(f" 绝对提升幅度:           {a_p1 - b_p1:+.4f} ({(a_p1 - b_p1)*100:+.2f}%)")
print(f" 官方归一化增益 g:       {gain:.4f}  (按剩余空间 1 - Baseline 归一化)")
print(f" 算法增益项得分 (40分制): \033[1;32m{gain_score:.2f} / 40.0\033[0m  (g >= 0.60 满分)")
print(f" 最终总得分 (30+40=70分): \033[1;32m{agent_cap_score + gain_score:.2f} / 70.0\033[0m")
print("="*75 + "\n")

summary = {
    "tasks_evaluated": b_rep.get("valid_count", 145),
    "baseline": {
        "pass_at_1": b_p1,
        "capability_score_30": round(baseline_cap_score, 2),
        "level_counts": b_rep.get("level_counts", {}),
    },
    "agent": {
        "pass_at_1": a_p1,
        "capability_score_30": round(agent_cap_score, 2),
        "level_counts": a_rep.get("level_counts", {}),
    },
    "comparison": {
        "absolute_improvement": round(a_p1 - b_p1, 4),
        "normalized_gain_g": round(gain, 4),
        "gain_score_40": round(gain_score, 2),
        "total_official_score_70": round(agent_cap_score + gain_score, 2),
    }
}
out_json = Path("runs/final_comparison.json")
out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"[*] 终局对比数据报告已保存至: {out_json.resolve()}\n")
EOF

echo -e "\n=============================================================================="
echo -e " 🎉 全链路接力任务已圆满完成！所有产物与报告已全部归档。"
echo -e "==============================================================================\n"

if [ "$AUTO_SHUTDOWN" -eq 1 ]; then
    echo "[*] 已开启自动关机选项，将在 10 秒后停止实例以节省算力点..."
    sleep 10
    poweroff || shutdown -h now
fi
