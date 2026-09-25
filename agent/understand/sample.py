"""抽样导出题面摘要，辅助人工归纳 tag 体系。

用法（在 agent/ 目录下）：
    python -m understand.sample                 # 每 6 题取第 1、4 题
    python -m understand.sample --every 6 --take 0,3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from understand.sentences import slice_prompt


REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
SCAN = REPO_ROOT / "agent" / "outputs" / "understand_scan" / "scan.json"


def prose_of(task_id: str) -> str:
    text = (DATASET / f"{task_id}_prompt.txt").read_text(encoding="utf-8", errors="replace")
    sentences, _ = slice_prompt(text)
    pieces = [s.text for s in sentences if s.kind == "text"]
    return " ".join(pieces)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="抽样导出题面摘要")
    ap.add_argument("--every", type=int, default=6, help="每 N 题一组")
    ap.add_argument("--take", default="0,3", help="组内取第几个（0 起，逗号分隔）")
    ap.add_argument("--width", type=int, default=300, help="描述截断长度")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--with-tags", action="store_true", help="同时输出程序打的 tag，便于人工核对")
    args = ap.parse_args(argv)

    scan = json.loads(SCAN.read_text(encoding="utf-8"))
    records = {r["task_id"]: r for r in scan["records"]}
    tasks = sorted(records)

    takes = [int(x) for x in args.take.split(",") if x.strip()]
    picked: list[str] = []
    for start in range(0, len(tasks), args.every):
        group = tasks[start : start + args.every]
        for k in takes:
            if k < len(group):
                picked.append(group[k])

    lines: list[str] = []
    for task_id in picked:
        rec = records[task_id]
        load = rec["load"]
        desc = prose_of(task_id).replace("\n", " ")
        if len(desc) > args.width:
            desc = desc[: args.width] + "…"
        block = (
            f"### {task_id}\n"
            f"[{rec['primary']}] effort={load['effort']} 表={[t['kind'] for t in rec['tables']]}\n"
        )
        if args.with_tags:
            tags = rec.get("tags") or {}
            block += (
                f"原语={tags.get('primitives')} 描述={tags.get('spec_forms')} "
                f"约束={tags.get('constraints')} 时序={tags.get('timing')} "
                f"易错={tags.get('pitfalls')}\n"
            )
        block += f"{desc}\n"
        lines.append(block)

    body = "\n".join(lines)
    header = f"抽样：每 {args.every} 题取组内第 {takes} 题，共 {len(picked)} 题\n\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(header + body, encoding="utf-8")
        print(f"[导出] {args.out}  ({len(picked)} 题)")
    else:
        print(header + body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
