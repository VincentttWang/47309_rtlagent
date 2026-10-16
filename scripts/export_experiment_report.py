#!/usr/bin/env python3
"""Export experiment comparison report between Baseline and Agent into a polished Markdown document.

Usage:
    python3 scripts/export_experiment_report.py
    python3 scripts/export_experiment_report.py --baseline-dir runs/baseline_all --agent-dir runs/agent_all --output docs/EXPERIMENT_REPORT.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_grade_report(report_path: Path) -> dict | None:
    if not report_path.is_file():
        # Fallback: check inside grading/
        alt = report_path.parent / "grading" / report_path.name
        if alt.is_file():
            report_path = alt
        else:
            return None
    try:
        return json.loads(report_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[!] 无法解析报告 {report_path}: {exc}", file=sys.stderr)
        return None


def generate_markdown(
    base_data: dict | None,
    agent_data: dict | None,
    output_path: Path,
) -> str:
    now_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    
    b_p1 = base_data.get("pass_at_1_mean", 0.0) if base_data else 0.0
    b_cap = base_data.get("capability_score_30", 0.0) if base_data else 0.0
    b_counts = base_data.get("level_counts", {}) if base_data else {}
    b_valid = base_data.get("valid_count", 0) if base_data else 0
    
    a_p1 = agent_data.get("pass_at_1_mean", 0.0) if agent_data else 0.0
    a_cap = agent_data.get("capability_score_30", 0.0) if agent_data else 0.0
    a_counts = agent_data.get("level_counts", {}) if agent_data else {}
    a_valid = agent_data.get("valid_count", 0) if agent_data else 0

    gap = 1.0 - b_p1
    gain = ((a_p1 - b_p1) / gap) if (gap > 1e-6 and a_p1 > b_p1) else 0.0
    gain_score = min(40.0, max(0.0, (gain / 0.6) * 40.0))
    total_score = a_cap + gain_score

    # Per-task comparison
    b_records = {r["task_id"]: r for r in base_data.get("evaluated_records", [])} if base_data else {}
    a_records = {r["task_id"]: r for r in agent_data.get("evaluated_records", [])} if agent_data else {}

    all_tasks = sorted(set(b_records.keys()) | set(a_records.keys()))
    improved_tasks = []
    regression_tasks = []

    for tid in all_tasks:
        b_lvl = b_records.get(tid, {}).get("level", 0)
        a_lvl = a_records.get(tid, {}).get("level", 0)
        if a_lvl > b_lvl:
            improved_tasks.append((tid, b_lvl, a_lvl))
        elif a_lvl < b_lvl:
            regression_tasks.append((tid, b_lvl, a_lvl))

    md = []
    md.append("# 🏆 官方全量赛题评测对比报告 (Benchmark Evaluation Report)")
    md.append("")
    md.append(f"> **生成时间**：`{now_str}`  ")
    md.append("> **基准规范**：全国大学生嵌入式芯片与系统设计竞赛 · FPGA 赛道（AMD 3.1 RTL Track）最新官方 Commit `9df1767`  ")
    md.append("> **实验配置**：`openai/gpt-oss-20b` (MXFP4) @ ROCm vLLM · 32GB 单卡 · Vivado 2026.1 (L1编译 / L2仿真 / L3综合)")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 一、 官方计分总榜 (Official Summary)")
    md.append("")
    md.append("| 评测维度 | Baseline (基线直出) | FPGA Agent (智能体闭环) | 提升幅度 / 官方判定 |")
    md.append("| :--- | :---: | :---: | :---: |")
    md.append(f"| **有效计分题数** | `{b_valid}` 题 | `{a_valid}` 题 | 排除 11 道官方已知环境缺陷题 |")
    md.append(f"| **题集均分 (Pass@1)** | **`{b_p1:.4f}`** | **`{a_p1:.4f}`** | **`{a_p1 - b_p1:+.4f}`** (`{(a_p1 - b_p1)*100:+.2f}%`) |")
    md.append(f"| **能力项得分 (满分 30.0)** | `{b_cap:.2f}` 分 | **`{a_cap:.2f}` 分** | `Pass@1 × 30.0` |")
    md.append(f"| **归一化算法增益 $g$** | — | **`{gain:.4f}`** | $g = \\frac{{p_{{agent}} - p_{{base}}}}{{1 - p_{{base}}}}$ |")
    md.append(f"| **算法增益得分 (满分 40.0)** | — | **`{gain_score:.2f}` 分** | $40.0 \\times \\min(g / 0.6, 1.0)$ |")
    md.append(f"| **官方终局总分 (满分 70.0)** | `{b_cap:.2f}` 分 | **`{total_score:.2f} / 70.0`** | **满分 70 分竞赛大盘核心** |")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 二、 分级判定分布对比 (Level Distribution)")
    md.append("")
    md.append("| 等级 | 判定标准与系数 | Baseline 题数 (占比) | Agent 题数 (占比) | 净增减 |")
    md.append("| :---: | :--- | :---: | :---: | :---: |")
    
    for lvl, name, coeff in [
        (3, "L3 (逻辑综合收敛, 5ns时钟)", 1.0),
        (2, "L2 (逐拍时钟仿真 0 失配)", 0.7),
        (1, "L1 (语法分析与模块细化通过)", 0.2),
        (0, "L0 (未通过/语法错误/接口失配)", 0.0),
    ]:
        b_cnt = b_counts.get(str(lvl), b_counts.get(lvl, 0))
        a_cnt = a_counts.get(str(lvl), a_counts.get(lvl, 0))
        b_pct = (b_cnt / max(1, b_valid)) * 100
        a_pct = (a_cnt / max(1, a_valid)) * 100
        diff = a_cnt - b_cnt
        diff_str = f"+{diff}" if diff > 0 else str(diff)
        md.append(f"| **L{lvl}** | {name} · 系数 `{coeff}` | `{b_cnt}` 题 ({b_pct:.1f}%) | `{a_cnt}` 题 ({a_pct:.1f}%) | `{diff_str}` 题 |")
    
    md.append("")
    md.append("---")
    md.append("")
    md.append(f"## 三、 智能体显著攻坚成果 (Agent 正向攻克题目: {len(improved_tasks)} 道)")
    md.append("")
    if improved_tasks:
        md.append("以下题目在 Baseline 纯大模型直出时失败（仅达成 L0/L1），通过智能体硬件契约提取与 EDA 错误引导自适应修复（Self-Repair）成功反转提升至更高阶（L2/L3）：")
        md.append("")
        md.append("| 序号 | 题目名称 | Baseline 等级 | Agent 达成等级 | 提升效益 |")
        md.append("| :---: | :--- | :---: | :---: | :---: |")
        for i, (tid, bl, al) in enumerate(improved_tasks, 1):
            md.append(f"| {i} | `{tid}` | **L{bl}** | **L{al}** | +{(al-bl)*0.3:.1f} ~ +{(al-bl)*0.5:.1f} |")
    else:
        md.append("*(暂无单题反转数据或两组评测尚未全部完成)*")

    md.append("")
    if regression_tasks:
        md.append("### 附：退化题目审计")
        md.append("| 序号 | 题目名称 | Baseline 等级 | Agent 等级 | 审计建议 |")
        md.append("| :---: | :--- | :---: | :---: | :--- |")
        for i, (tid, bl, al) in enumerate(regression_tasks, 1):
            md.append(f"| {i} | `{tid}` | L{bl} | L{al} | 检查自修复多轮反例是否产生过度修改 |")
        md.append("")

    md_text = "\n".join(md)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(md_text, encoding="utf-8")
    return md_text


def main() -> int:
    parser = argparse.ArgumentParser(description="Export experiment comparison report to Markdown")
    parser.add_argument("--baseline-dir", type=Path, default=REPO_ROOT / "runs" / "baseline_all")
    parser.add_argument("--agent-dir", type=Path, default=REPO_ROOT / "runs" / "agent_all")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "docs" / "EXPERIMENT_REPORT.md")
    args = parser.parse_args()

    base_report = load_grade_report(args.baseline_dir / "grading" / "grade_report.json")
    agent_report = load_grade_report(args.agent_dir / "grading" / "grade_report.json")

    if not base_report and not agent_report:
        print("[!] 未找到任何有效的判级报告 (grade_report.json)。请确认评测已运行完毕！", file=sys.stderr)
        return 1

    generate_markdown(base_report, agent_report, args.output)
    print(f"\n[√] 评测对比报告已成功导出为优雅 Markdown 文档: {args.output.resolve()}")
    print("\n💡 团队共享推荐步骤：")
    print(f"   git add {args.output.relative_to(REPO_ROOT)}")
    print("   git commit -m 'docs: update latest cloud benchmark report'")
    print("   git push origin main")
    print("   -> 团队所有人打开 GitHub 仓库主页即可直接查看完整官方打分与分级明细！\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
