"""对照评测基准给模型读题产出打分（待办 3 的机检部分）。

用法：
    python -m eval.grade <run目录> [run目录 ...]

对基准中的每道题，在给定 run 目录里找 `contract.json`，输出三类机检差异：
1. `no_contract` —— 读题流水线没产出契约（写码步裸跑）；
2. `uncovered_sentences` —— 行为句没有任何命令的证据引用（漏读）；
3. `stray_evidence` —— 证据引用了非行为句（溯源造假/错位）。
`check_points` 的人工核对不在此脚本内，逐题列出待查项。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
BENCH = EVAL_DIR / "read_benchmark.json"


def grade_run(run_dir: Path, items: list[dict]) -> list[dict]:
    report = []
    for item in items:
        tid = item["task_id"]
        entry = {"task_id": tid, "effort": item["effort"], "issues": []}
        cf = run_dir / tid / "contract.json"
        if not cf.exists():
            entry["issues"].append({"kind": "no_contract"})
            report.append(entry)
            continue
        contract = json.loads(cf.read_text(encoding="utf-8"))
        cited: set[int] = set()
        outputs_covered = set()
        for name, sig in contract.get("signals", {}).items():
            if name in {p["name"] for p in item["ports"] if p["direction"] == "output"}:
                outputs_covered.add(name)
            for cmd in sig.get("commands", []):
                cited.update(cmd.get("evidence", []))
        behavior_ids = {s["id"] for s in item["behavior_sentences"]}
        uncovered = sorted(behavior_ids - cited)
        stray = sorted(cited - behavior_ids)
        missing_outputs = [
            p["name"] for p in item["ports"] if p["direction"] == "output"
        ] and sorted(
            {p["name"] for p in item["ports"] if p["direction"] == "output"}
            - outputs_covered
        )
        if uncovered:
            entry["issues"].append({"kind": "uncovered_sentences", "ids": uncovered[:8]})
        if stray:
            entry["issues"].append({"kind": "stray_evidence", "ids": stray[:8]})
        if missing_outputs:
            entry["issues"].append({"kind": "missing_outputs", "outputs": missing_outputs})
        if not item["reviewed"]:
            entry["issues"].append({
                "kind": "manual_pending",
                "hint": f"check_points {len(item['check_points'])} 条（人工核对）",
            })
        report.append(entry)
    return report


def main(argv: list[str]) -> int:
    if not BENCH.exists():
        print("基准不存在，先运行 python -m eval.benchmark_spec")
        return 2
    items = json.loads(BENCH.read_text(encoding="utf-8"))["items"]
    if not argv:
        print(__doc__)
        return 2
    for arg in argv:
        run = Path(arg)
        if not run.is_dir():
            print(f"跳过（目录不存在）: {run}")
            continue
        report = grade_run(run, items)
        n_issue = sum(1 for r in report if r["issues"])
        print(f"=== {run}：{n_issue}/{len(report)} 题有机检差异")
        for r in report:
            if not r["issues"]:
                continue
            kinds = "; ".join(
                i["kind"] + (f" {i.get('ids') or i.get('outputs') or i.get('hint', '')}"
                             if i.get("ids") or i.get("outputs") or i.get("hint") else "")
                for i in r["issues"]
            )
            print(f"  {r['task_id']:<28} [{r['effort']:<6}] {kinds[:130]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
