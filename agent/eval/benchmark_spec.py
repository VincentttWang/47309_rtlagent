"""散文题读题评测基准（待办 3）。

背景：模型读题的质量此前只有「六层审计通过率」一个度量，审计保证格式与
溯源，不保证语义正确。本基准提供人工核对的载体：
- `build()` 按 effort 分层抽取 30 道走模型读题的 prose 题，
  机器预填题面事实（端口 / 行为句清单 / tag / 已有规则契约标记）；
- `check_points` 留空，由人工按 `docs/读题评测基准.md` 的说明逐题补写
  「该题必须实现的行为点」（每条输出一行：复位值 / 边沿 / 优先级等可判定事实）；
- `grade.py` 拿一个 run 目录与基准对照，输出每题「行为句未被任何命令
  引用 / 输出无契约 / 证据指向非行为句」三类机检差异，人工检查点逐条列出。

用法：
    python -m eval.benchmark_spec            # 生成 eval/read_benchmark.json
"""

from __future__ import annotations

import json
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
DATASET = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
SCAN = AGENT_DIR / "outputs" / "understand_scan" / "scan.json"
OUT = Path(__file__).resolve().parent / "read_benchmark.json"

PER_TIER = 10


def _pick(candidates: list[str], n: int) -> list[str]:
    """确定性抽取：排序后均匀取 n 个，保证可复现。"""
    if len(candidates) <= n:
        return candidates
    step = len(candidates) / n
    return sorted({candidates[min(len(candidates) - 1, int(i * step))] for i in range(n)})


def build() -> dict:
    from understand.sentences import slice_prompt

    scan = json.loads(SCAN.read_text(encoding="utf-8"))
    recs = {r["task_id"]: r for r in scan["records"]}
    tc = json.loads(
        (AGENT_DIR / "outputs" / "understand_scan" / "toolchain.json")
        .read_text(encoding="utf-8")
    )
    contract_from = {
        r["task_id"]: r.get("contract_from") for r in tc["records"]
    }
    # 基准只收「真正走模型读题」的题：spec_form 含 prose 且没有规则契约
    prose_model = sorted(
        k for k, r in recs.items()
        if "prose" in (r["tags"].get("spec_forms") or [])
        and not contract_from.get(k)
    )
    by_tier: dict[str, list[str]] = {"low": [], "medium": [], "high": []}
    for tid in prose_model:
        by_tier[recs[tid]["load"]["effort"]].append(tid)

    picked = sorted(
        tid for tier in ("low", "medium", "high")
        for tid in _pick(by_tier[tier], PER_TIER)
    )

    items = []
    for tid in picked:
        rec = recs[tid]
        text = (DATASET / f"{tid}_prompt.txt").read_text(encoding="utf-8")
        sents, ports = slice_prompt(text)
        items.append({
            "task_id": tid,
            "effort": rec["load"]["effort"],
            "primary": rec["primary"],
            "subtypes": rec["subtypes"],
            "ports": [
                {"name": p.name, "direction": p.direction,
                 "width": max(p.width, 1)}
                for p in ports
            ],
            "tags": rec["tags"],
            # 行为句：人工核对时逐句判断「是否已被契约实现」
            "behavior_sentences": [
                {"id": s.id, "text": " ".join(s.text.split())}
                for s in sents if s.kind == "text"
            ],
            # 人工核对区：每条输出一行可判定事实，例如
            #   {"output": "q", "fact": "复位后为 0", "kind": "reset"}
            # kind ∈ reset | edge | priority | behavior | default
            "check_points": [],
            "reviewed": False,
        })

    bench = {
        "version": 1,
        "说明": "check_points 由人工补写；grade.py 用它对照模型读题产出",
        "n_total": len(items),
        "items": items,
    }
    OUT.write_text(json.dumps(bench, ensure_ascii=False, indent=1), encoding="utf-8")
    return bench


if __name__ == "__main__":
    bench = build()
    tiers = {}
    for it in bench["items"]:
        tiers[it["effort"]] = tiers.get(it["effort"], 0) + 1
    print(f"基准已生成: {OUT}")
    print(f"题数 {bench['n_total']}，分层 {tiers}")
