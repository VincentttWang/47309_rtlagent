"""把「题目理解模块的判断」与 `golden.json`（从参考实现反推）逐题比对。

只比对 ref 能给出确定答案的三项：端口、逻辑风格、复位类型。
描述形式 / 实现约束 / 易错点 不在比对范围内——参考实现里没有这些信息。

用法（在 agent/ 目录下）：
    python -m understand.evaluate
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCAN = REPO_ROOT / "agent" / "outputs" / "understand_scan" / "scan.json"
DEFAULT_GOLDEN = REPO_ROOT / "agent" / "outputs" / "golden" / "golden.json"
DEFAULT_OUT = REPO_ROOT / "agent" / "outputs" / "golden" / "evaluation.json"

# primary 对逻辑风格的先验预期。
# 注意 fsm **不在此列**：VerilogEval 有一批题只要求实现状态转移逻辑与输出逻辑
# （即 FSM 的组合部分，不含状态寄存器），此时参考实现是纯组合的。
# 所以 "fsm → sequential" 是错误先验，fsm 题单独统计 golden 分布。
PRIMARY_TO_STYLE = {
    "sequential": "sequential",
    "combinational": "combinational",
}


def compare_ports(mine: list[dict], golden: list[dict]) -> dict:
    """逐端口比对：名字、方向、位宽。"""

    mine_map = {p["name"]: p for p in mine}
    gold_map = {p["name"]: p for p in golden}
    missing = sorted(set(gold_map) - set(mine_map))
    extra = sorted(set(mine_map) - set(gold_map))
    dir_bad, width_bad = [], []
    for name in sorted(set(mine_map) & set(gold_map)):
        a, b = mine_map[name], gold_map[name]
        if a["direction"] != b["direction"]:
            dir_bad.append({"name": name, "mine": a["direction"], "golden": b["direction"]})
        if b["width"] is not None and a["width"] != b["width"]:
            width_bad.append({"name": name, "mine": a["width"], "golden": b["width"]})
    exact = not missing and not extra and not dir_bad and not width_bad
    return {
        "exact": exact,
        "missing": missing,
        "extra": extra,
        "direction_mismatch": dir_bad,
        "width_mismatch": width_bad,
        "n_golden": len(gold_map),
        "n_mine": len(mine_map),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="比对题目理解结果与 golden")
    ap.add_argument("--scan", type=Path, default=DEFAULT_SCAN)
    ap.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    scan = json.loads(args.scan.read_text(encoding="utf-8"))
    golden = json.loads(args.golden.read_text(encoding="utf-8"))["golden"]
    records = {r["task_id"]: r for r in scan["records"]}

    port_exact = 0
    port_issues: list[dict] = []
    style_matrix: Counter = Counter()
    style_mismatch: list[dict] = []
    style_skipped: list[str] = []
    fsm_style: Counter = Counter()
    reset_matrix: Counter = Counter()
    reset_mismatch: list[dict] = []

    for task_id, gold in sorted(golden.items()):
        rec = records.get(task_id)
        if rec is None:
            continue

        # ---- 端口
        cmp_result = compare_ports(rec["ports"], gold["ports"])
        if cmp_result["exact"]:
            port_exact += 1
        else:
            port_issues.append({"task_id": task_id, **cmp_result})

        # ---- 逻辑风格
        if rec["primary"] == "fsm":
            fsm_style[gold["style"]] += 1
        expected = PRIMARY_TO_STYLE.get(rec["primary"])
        if expected is None:
            style_skipped.append(task_id)
        else:
            style_matrix[(expected, gold["style"])] += 1
            if expected != gold["style"]:
                style_mismatch.append(
                    {"task_id": task_id, "primary": rec["primary"],
                     "mine": expected, "golden": gold["style"]}
                )

        # ---- 复位
        mine_resets = set(rec["tags"]["timing"]) & {"reset_sync", "reset_async"}
        golden_reset = gold["reset_kind"]
        mine_label = (
            "async" if "reset_async" in mine_resets
            else "sync" if "reset_sync" in mine_resets
            else "none"
        )
        gold_label = golden_reset or "none"
        reset_matrix[(mine_label, gold_label)] += 1
        if mine_label != gold_label:
            reset_mismatch.append(
                {"task_id": task_id, "mine": mine_label, "golden": gold_label}
            )

    total = len(golden)
    correct_style = sum(c for (m, g), c in style_matrix.items() if m == g)
    judged_style = sum(style_matrix.values())
    correct_reset = sum(c for (m, g), c in reset_matrix.items() if m == g)

    report = {
        "n_tasks": total,
        "ports": {
            "exact_tasks": port_exact,
            "exact_rate": round(port_exact / total, 4),
            "issues": port_issues,
        },
        "style": {
            "judged_tasks": judged_style,
            "skipped_tasks": style_skipped,
            "correct": correct_style,
            "accuracy": round(correct_style / judged_style, 4) if judged_style else None,
            "matrix": {f"{m}->{g}": c for (m, g), c in style_matrix.items()},
            "mismatches": style_mismatch,
            "fsm_golden_style": dict(fsm_style),
        },
        "reset": {
            "correct": correct_reset,
            "accuracy": round(correct_reset / total, 4),
            "matrix": {f"{m}->{g}": c for (m, g), c in reset_matrix.items()},
            "mismatches": reset_mismatch,
        },
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[评测] {args.out}\n")
    print(f"端口  完全正确 {port_exact}/{total} = {report['ports']['exact_rate'] * 100:.1f}%")
    if port_issues:
        print(f"       有差异 {len(port_issues)} 题，前 5 例：")
        for issue in port_issues[:5]:
            print(
                f"         {issue['task_id']:<28} 缺{issue['missing']} 多{issue['extra']} "
                f"方向错{len(issue['direction_mismatch'])} 位宽错{len(issue['width_mismatch'])}"
            )
    print(
        f"\n逻辑风格  可比对 {judged_style}/{total} 题，"
        f"正确 {correct_style} = {(report['style']['accuracy'] or 0) * 100:.1f}%"
        f"（跳过 {len(style_skipped)} 题：waveform/table_defined 无法先验判断）"
    )
    for key, count in sorted(style_matrix.items()):
        print(f"        {key[0]:<14} -> golden {key[1]:<14} {count}")
    if fsm_style:
        print(f"        状态机题的 golden 风格分布: {dict(fsm_style)}"
              f"  ← 组合部分是 {fsm_style.get('combinational', 0)} 道，说明 fsm≠sequential")
    for item in style_mismatch[:8]:
        print(f"         ! {item['task_id']:<28} 我判 {item['mine']:<14} 实际 {item['golden']}")
    print(
        f"\n复位  正确 {correct_reset}/{total} = {report['reset']['accuracy'] * 100:.1f}%"
    )
    for key, count in sorted(reset_matrix.items()):
        print(f"        {key[0]:<8} -> golden {key[1]:<8} {count}")
    for item in reset_mismatch[:8]:
        print(f"         ! {item['task_id']:<28} 我判 {item['mine']:<6} 实际 {item['golden']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
