"""Complete-scope development reports; no changes to the official judge or RTL."""
from __future__ import annotations

import json
from pathlib import Path

COEFFICIENTS = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}


def solution_path(solutions_dir: Path, task_id: str) -> Path:
    nested = solutions_dir / task_id / "solution.v"
    return nested if nested.is_file() else solutions_dir / f"{task_id}.v"


def build_report(task_ids, records, solutions_dir: Path, *, results_dir: Path,
                 mode: str, extra: dict | None = None) -> dict:
    """After generation ends, account for every selected task exactly once.

    Empty/missing solutions are L0. A nonempty solution without a usable judge
    result is ungraded, not L0 and not a silently removed successful sample.
    Tool errors remain ungraded; their subset mean is diagnostic, not a final score.
    """
    expected = sorted(set(task_ids))
    expected_set = set(expected)
    by_id = {}
    ignored = []
    for item in records:
        tid = item.get("task_id")
        if tid not in expected_set:
            ignored.append(tid)
            continue
        if tid in by_id:
            raise ValueError(f"Duplicate single-sample result for {tid}; cannot select the best")
        by_id[tid] = dict(item)
    results_dir.mkdir(parents=True, exist_ok=True)
    all_records = []
    counts = {level: 0 for level in COEFFICIENTS}
    empty_ids, ungraded_ids = [], []
    for tid in expected:
        record = by_id.get(tid)
        path = solution_path(solutions_dir, tid)
        if record is None:
            try:
                empty = not path.is_file() or not path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                empty = False
            if empty:
                record = {"task_id": tid, "level": 0, "coefficient": 0.0,
                          "stages": {"compile": False, "simulate": False, "synth": False},
                          "tool_error": None, "elapsed_s": 0.0,
                          "grading_basis": "empty_solution_rule",
                          "failure_reason": "missing_or_empty_solution"}
            else:
                record = {"task_id": tid, "level": None, "coefficient": None,
                          "tool_error": "Nonempty solution has no judge result; regrade required",
                          "elapsed_s": 0.0}
        level = record.get("level")
        if record.get("tool_error") or type(level) is not int or level not in COEFFICIENTS:
            record.update(level=None, coefficient=None)
            record["tool_error"] = record.get("tool_error") or "Invalid or unavailable judge result"
            ungraded_ids.append(tid)
        else:
            record["coefficient"] = COEFFICIENTS[level]
            counts[level] += 1
        if record.get("grading_basis") == "empty_solution_rule":
            empty_ids.append(tid)
        all_records.append(record)
        (results_dir / f"{mode}.{tid}.s0.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    valid = sum(counts.values())
    weighted = sum(COEFFICIENTS[level] * count for level, count in counts.items())
    diagnostic_mean = weighted / valid if valid else None
    complete = bool(expected) and not ungraded_ids and not (extra or {}).get("generator_error")
    mean = weighted / len(expected) if complete else None
    return {**(extra or {}), "report_schema_version": 2,
            "tasks_total": len(expected), "task_ids": expected, "valid_count": valid,
            "excluded_count": len(ungraded_ids), "ungraded_count": len(ungraded_ids),
            "ungraded_task_ids": ungraded_ids, "empty_solution_count": len(empty_ids),
            "empty_solution_task_ids": empty_ids, "level_counts": counts,
            "pass_at_1_mean": round(mean, 4) if mean is not None else None,
            "capability_score_30": round(mean * 30, 2) if mean is not None else None,
            "available_records_mean": round(diagnostic_mean, 4) if diagnostic_mean is not None else None,
            "score_complete": complete, "coefficient_sum": round(weighted, 4),
            "scored_task_ids": [r["task_id"] for r in all_records if r["level"] is not None],
            "ignored_result_task_ids": ignored, "evaluated_records": all_records,
            "sampling_note": "One recorded sample per task; not a five-sample official evaluation"}


def print_report(report: dict) -> None:
    print(f"题集范围: {report['tasks_total']} 题；有效分级: {report['valid_count']}；"
          f"缺失/空输出按L0: {report['empty_solution_count']}；未评级需复核: {report['ungraded_count']}")
    for level in COEFFICIENTS:
        print(f"  L{level}: {report['level_counts'][level]}")
    if report["score_complete"]:
        print(f"题集分级加权得分: {report['pass_at_1_mean']:.4f}; 能力项: {report['capability_score_30']:.2f}/30")
    else:
        print("完整成绩暂不计算：存在生成/工具异常、未评级记录或空题集；不得把子集均值当最终分数。")


def paired_scores(baseline: dict, agent: dict) -> dict:
    """Never compare a legacy partial denominator or differently excluded task sets."""
    for report in (baseline, agent):
        if report.get("report_schema_version") != 2 or not report.get("score_complete"):
            raise ValueError("Both reports need complete, scope-verified statistics; regrade legacy reports first")
    if baseline.get("task_ids") != agent.get("task_ids"):
        raise ValueError("Baseline and Agent task sets differ")
    b = baseline["coefficient_sum"] / baseline["valid_count"]
    a = agent["coefficient_sum"] / agent["valid_count"]
    gain = (a - b) / (1 - b) if b < 1 else 1.0
    return {"baseline": b, "agent": a, "gain": gain,
            "gain_score": min(40.0, max(0.0, gain / 0.6 * 40)),
            "note": "Development comparison only; matching task IDs does not prove matching model/config or five independent runs"}
