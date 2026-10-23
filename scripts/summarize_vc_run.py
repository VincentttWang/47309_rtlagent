#!/usr/bin/env python3
"""Summarise a VerilogCoder run: level, reason, and which stage failed.

Reads a run directory produced by scripts/bench.py (one subdirectory per task,
each with result.json or trace.jsonl) and, optionally, the run log, which is
the only place the official L0-L3 verdict is printed.

Usage:
    python3 scripts/summarize_vc_run.py runs/vc46_1023
    python3 scripts/summarize_vc_run.py runs/vc46_1023 --log runs/vc46_1023.log
    python3 scripts/summarize_vc_run.py runs/vc46_1023 --only-failed
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;]*m")
GRADE = re.compile(r"^\s*\[\s*\d+/\d+\]\s+(\S+)\s+(L[0-3])\s+(\S+)\s+([\d.]+)\s+([\d.]+s)", re.M)


def read_task(task_dir: Path) -> dict:
    result = task_dir / "result.json"
    if result.is_file():
        try:
            return json.loads(result.read_text(encoding="utf-8"))
        except ValueError:
            pass
    trace = task_dir / "trace.jsonl"
    data = {"task_id": task_dir.name, "reason": "no_record", "stages": []}
    if trace.is_file():
        for line in trace.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event") == "stage":
                data["stages"].append(event)
            elif event.get("event") == "result":
                data.update({key: event.get(key) for key in
                             ("passed", "reason", "rounds", "bytes", "elapsed_s")})
            elif event.get("event") == "crash":
                data["reason"] = "crash"
                data["error"] = event.get("error", "")
    return data


def levels_from_log(path: Path) -> dict[str, str]:
    if not path or not path.is_file():
        return {}
    text = ANSI.sub("", path.read_text(encoding="utf-8", errors="replace"))
    return {match.group(1): match.group(2) for match in GRADE.finditer(text)}


def failed_stages(stages: list[dict]) -> str:
    parts = []
    for stage in stages:
        name = stage.get("name", "?")
        if name in {"result"}:
            continue
        if not stage.get("ok", False):
            parts.append(f"{name}: {str(stage.get('detail', ''))[:60]}")
    return "; ".join(parts[:3])


def bench_source(stages: list[dict]) -> str:
    names = {stage.get("name") for stage in stages}
    if "testbench_table" in names:
        return "table"
    if "testbench" in names:
        return "model"
    return "-"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--log", type=Path, default=None,
                        help="run log holding the L0-L3 lines (default: <run_dir>.log)")
    parser.add_argument("--only-failed", action="store_true",
                        help="hide tasks that reached L3")
    args = parser.parse_args()

    log = args.log or args.run_dir.with_suffix(".log")
    levels = levels_from_log(log)

    rows = []
    for task_dir in sorted(path for path in args.run_dir.iterdir() if path.is_dir()):
        if not re.match(r"Prob\d", task_dir.name):
            continue
        data = read_task(task_dir)
        level = levels.get(task_dir.name, "?")
        rows.append((task_dir.name, level, data))

    if args.only_failed:
        rows = [row for row in rows if row[1] not in {"L3"}]

    print(f"{'task':34} {'lvl':3} {'reason':30} {'tb':5} {'rnd':3} {'llm':4} {'s':>6}  failed stages")
    print("-" * 130)
    for name, level, data in rows:
        stages = data.get("stages") or []
        print(f"{name:34} {level:3} {str(data.get('reason', '?'))[:30]:30} "
              f"{bench_source(stages):5} {str(data.get('rounds', '-')):3} "
              f"{str(data.get('llm_calls', '-')):4} {str(data.get('elapsed_s', '-')):>6}  "
              f"{failed_stages(stages)}")

    print()
    print("by level:", dict(Counter(level for _, level, _ in rows)))
    print("by reason:", dict(Counter(str(data.get("reason", "?")) for _, _, data in rows)))
    table = sum(1 for _, _, data in rows if bench_source(data.get("stages") or []) == "table")
    stubs = sum(1 for _, _, data in rows if "l1_stub" in str(data.get("reason", "")))
    print(f"table-oracle benches: {table}   l1 stubs delivered: {stubs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
