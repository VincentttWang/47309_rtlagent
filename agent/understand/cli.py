"""题目理解模块扫描入口（纯规则，不调模型）。

用法（在 agent/ 目录下）：
    python -m understand.cli --all
    python -m understand.cli --task-id Prob030_popcount255 --dump
    python -m understand.cli --all --limit 20 --out outputs/understand_scan/scan20.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from understand.attribution import attribute
from understand.classify import assess_load, classify
from understand.sentences import slice_prompt
from understand.tables import parse_table
from understand.tags import ZH_DIMENSION, extract_tags, render_report_zh, zh


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_OUT = REPO_ROOT / "agent" / "outputs" / "understand_scan"


def list_tasks(dataset_dir: Path) -> list[str]:
    paths = sorted(dataset_dir.glob("Prob*_prompt.txt"))
    return [p.name[: -len("_prompt.txt")] for p in paths]


def analyze_task(dataset_dir: Path, task_id: str) -> dict:
    prompt_path = dataset_dir / f"{task_id}_prompt.txt"
    text = prompt_path.read_text(encoding="utf-8", errors="replace")

    sentences, ports = slice_prompt(text)
    input_names = [p.name for p in ports if p.direction == "input"]
    output_names = [p.name for p in ports if p.direction == "output"]

    parsed = []
    for sent in sentences:
        if sent.kind != "table":
            continue
        result = parse_table(sent.text, input_names, output_names)
        parsed.append(
            {
                "sentence_id": sent.id,
                "kind": result.kind,
                "degraded": result.degraded,
                "stateful": result.stateful,
                "mapping_entries": len(result.mapping) if result.mapping else 0,
                "cells": len(result.cells),
                "rows": len(result.rows),
                "columns": result.columns,
                "note": result.note,
            }
        )

    kinds = [p["kind"] for p in parsed]
    result = classify(text, kinds)
    prose = [s.text for s in sentences if s.kind == "text"]
    load = assess_load(
        text,
        n_sentences=len(prose),
        n_prose_chars=sum(len(t) for t in prose),
        n_tables=len(parsed),
        n_subtypes=len(result.subtypes),
    )

    tags = extract_tags(
        text,
        circuit_type=result.primary,
        table_kinds=kinds,
        ports=ports,
    )
    attribution = attribute(sentences, ports)

    return {
        "task_id": task_id,
        "primary": result.primary,
        "load": load.to_dict(),
        "tags": tags.to_dict(),
        "attribution": attribution.to_dict(),
        "confidence": result.confidence,
        "basis": result.basis,
        "keywords": result.keywords,
        "warnings": result.warnings,
        "subtypes": result.subtypes,
        "n_sentences": len(sentences),
        "sentence_kinds": dict(Counter(s.kind for s in sentences)),
        "ports": [p.to_dict() for p in ports],
        "n_ports": len(ports),
        "tables": parsed,
    }


def summarize(records: list[dict]) -> dict:
    primary = Counter(r["primary"] for r in records)
    subtypes = Counter(s for r in records for s in r["subtypes"])
    table_kinds = Counter(t["kind"] for r in records for t in r["tables"])
    n_tables = sum(len(r["tables"]) for r in records)
    n_unknown = sum(1 for r in records for t in r["tables"] if t["kind"] == "unknown")
    n_stateful = sum(1 for r in records for t in r["tables"] if t["stateful"])
    n_mapped = sum(1 for r in records for t in r["tables"] if t["mapping_entries"] > 0)
    n_no_port = sum(1 for r in records if r["n_ports"] == 0)
    n_degraded = sum(1 for r in records for t in r["tables"] if t["degraded"])
    n_warned = sum(1 for r in records if r["warnings"])
    effort = Counter(r["load"]["effort"] for r in records)
    text_scale = Counter(r["load"]["text_scale"] for r in records)
    logic_scale = Counter(r["load"]["logic_scale"] for r in records)

    def pct(values: list[int], q: float) -> int:
        if not values:
            return 0
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, int(len(ordered) * q))]

    sent_values = [r["load"]["n_sentences"] for r in records]
    cond_values = [r["load"]["n_conditions"] for r in records]
    prose_values = [r["load"]["n_prose_chars"] for r in records]

    return {
        "n_tasks": len(records),
        "primary_distribution": dict(primary.most_common()),
        "subtype_distribution": dict(subtypes.most_common()),
        "table_kind_distribution": dict(table_kinds.most_common()),
        "confidence_distribution": dict(Counter(r["confidence"] for r in records).most_common()),
        "basis_distribution": dict(Counter(r["basis"] for r in records).most_common()),
        "n_tables": n_tables,
        "n_unknown_tables": n_unknown,
        "n_degraded_tables": n_degraded,
        "n_stateful_tables": n_stateful,
        "n_tables_with_mapping": n_mapped,
        "n_tasks_without_ports": n_no_port,
        "n_tasks_with_warnings": n_warned,
        "attribution": {
            "output_total": sum(r["attribution"]["output_total"] for r in records),
            "output_mentioned": sum(r["attribution"]["output_mentioned"] for r in records),
            "input_total": sum(r["attribution"]["input_total"] for r in records),
            "input_mentioned": sum(r["attribution"]["input_mentioned"] for r in records),
            "tasks_with_unmentioned_output": sum(
                1 for r in records if r["attribution"]["unmentioned_outputs"]
            ),
        },
        "effort_distribution": dict(effort.most_common()),
        "text_scale_distribution": dict(text_scale.most_common()),
        "logic_scale_distribution": dict(logic_scale.most_common()),
        "load_quantiles": {
            "sentences": {q: pct(sent_values, q) for q in (0.5, 0.75, 0.9, 1.0)},
            "prose_chars": {q: pct(prose_values, q) for q in (0.5, 0.75, 0.9, 1.0)},
            "conditions": {q: pct(cond_values, q) for q in (0.5, 0.75, 0.9, 1.0)},
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="题目理解模块：句切片 / 表格解析 / 题型分类")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--task-id", help="单题，如 Prob030_popcount255")
    ap.add_argument("--all", action="store_true", help="跑整个题集")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题，0 表示全部")
    ap.add_argument("--out", type=Path, default=None, help="报告输出路径")
    ap.add_argument("--dump", action="store_true", help="控制台打印每题明细")
    args = ap.parse_args(argv)

    if not args.task_id and not args.all:
        ap.error("需指定 --task-id 或 --all")

    tasks = [args.task_id] if args.task_id else list_tasks(args.dataset_dir)
    if args.limit:
        tasks = tasks[: args.limit]

    records: list[dict] = []
    failures: list[dict] = []
    for task_id in tasks:
        try:
            records.append(analyze_task(args.dataset_dir, task_id))
        except Exception as exc:
            failures.append({"task_id": task_id, "error": f"{type(exc).__name__}: {exc}"})

    summary = summarize(records)
    summary["failures"] = failures

    out = args.out or (DEFAULT_OUT / "scan.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[报告] {out}")

    zh_report = out.parent / "tags_report_zh.md"
    zh_report.write_text(render_report_zh(records), encoding="utf-8")
    print(f"[中文汇报] {zh_report}")

    print(f"\n题数 {summary['n_tasks']}  失败 {len(failures)}")
    print("\n主类型分布:")
    for name, count in summary["primary_distribution"].items():
        print(f"  {name:<16} {count}")
    print("\n子类型分布:")
    for name, count in summary["subtype_distribution"].items():
        print(f"  {name:<16} {count}")
    ad = summary["attribution"]
    out_rate = ad["output_mentioned"] / ad["output_total"] if ad["output_total"] else 0
    in_rate = ad["input_mentioned"] / ad["input_total"] if ad["input_total"] else 0
    print("\n句-信号归属（M2 完整性审计）:")
    print(
        f"  被驱动信号（输出）被题面提到 {ad['output_mentioned']}/{ad['output_total']}"
        f" = {out_rate * 100:.1f}%"
    )
    print(
        f"  输入信号被题面提到 {ad['input_mentioned']}/{ad['input_total']}"
        f" = {in_rate * 100:.1f}%"
    )
    print(f"  有输出信号完全没被提到的题：{ad['tasks_with_unmentioned_output']} 道")

    print("\nTag 中文摘要:")
    tag_counters: dict[str, Counter] = defaultdict(Counter)
    for rec in records:
        payload = rec.get("tags") or {}
        tag_counters["circuit_type"][payload.get("circuit_type", "")] += 1
        for dim in ("primitives", "spec_forms", "constraints", "timing", "pitfalls"):
            for tag in payload.get(dim, []):
                tag_counters[dim][tag] += 1
    for dim in ("primitives", "spec_forms", "constraints", "timing", "pitfalls"):
        items = "  ".join(
            f"{zh(dim, tag)}×{count}" for tag, count in tag_counters[dim].most_common(8)
        )
        print(f"  {ZH_DIMENSION[dim]}: {items}")

    print("\n阅读负担 effort（下钻触发）:")
    for name, count in summary["effort_distribution"].items():
        print(f"  {name:<16} {count}")
    print(f"  文本规模 {summary['text_scale_distribution']}")
    print(f"  逻辑规模 {summary['logic_scale_distribution']}")
    print(f"  分位数 {summary['load_quantiles']}")

    print("\n分类依据（basis）:")
    for name, count in summary["basis_distribution"].items():
        print(f"  {name:<16} {count}")
    print("\n置信度:")
    for name, count in summary["confidence_distribution"].items():
        print(f"  {name:<16} {count}")
    print(
        "\n表格: 共 {} 个，类型 {}；可归并为映射 {}，时序/有状态 {}，未识别(降级) {}；"
        "无端口题 {}，有告警题 {}".format(
            summary["n_tables"],
            summary["table_kind_distribution"],
            summary["n_tables_with_mapping"],
            summary["n_stateful_tables"],
            summary["n_unknown_tables"],
            summary["n_tasks_without_ports"],
            summary["n_tasks_with_warnings"],
        )
    )

    if args.dump:
        for rec in records:
            print(
                f"  {rec['task_id']:<28} {rec['primary']:<14} "
                f"句{rec['n_sentences']:<3} 端口{rec['n_ports']} "
                f"表{[t['kind'] for t in rec['tables']]}"
            )

    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
