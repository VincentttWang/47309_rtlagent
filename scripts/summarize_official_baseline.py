"""Read saved baseline artifacts without model calls, EDA, or repair feedback."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(run_dir: Path) -> dict:
    score = json.loads((run_dir / "score.json").read_text(encoding="utf-8"))
    records = [json.loads(path.read_text(encoding="utf-8"))
               for path in sorted((run_dir / "results").glob("baseline.*.s0.json"))]
    levels = Counter(record["verdict"] for record in records)
    scored = {record["task_id"] for record in records}
    generation_counts = Counter()
    generation_tasks = {}
    for path in sorted((run_dir / "outputs").glob("*/trace.jsonl")):
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        calls = [event for event in events if event.get("tool") == "llm"]
        if not calls:
            continue
        event = calls[-1]
        error = event.get("error", "")
        if error:
            category = "request_timeout" if "Timeout" in error or "timed out" in error.lower() else "transport_or_service_error"
        elif event.get("finish") == "length":
            category = "token_limit"
        elif event.get("empty_content"):
            category = "empty_content"
        else:
            category = "completed_response"
        generation_counts[category] += 1
        generation_tasks.setdefault(category, []).append(path.parent.name)
    failed_stages = Counter()
    for record in records:
        if record["verdict"] not in {"L0", "L1"}:
            continue
        stages = record.get("official_judge", {}).get("stages", {})
        failed = next((name for name, result in stages.items() if result.get("rc") != 0), None)
        failed_stages[failed or ("generation_or_empty" if not stages else "behavior_mismatch")] += 1
    tasks_with_trace = {task for tasks in generation_tasks.values() for task in tasks}
    n = len(records)
    return {
        "run_dir": str(run_dir.resolve()), "model": score["metadata"].get("model"),
        "graded_tasks": n, "requested_tasks": score["metadata"].get("task_count"),
        "complete": score.get("complete", False), "level_counts": dict(levels),
        "functional_pass_rate": round((levels["L2"] + levels["L3"]) / n, 6) if n else None,
        "official_weighted_set_score": score.get("baseline", {}).get("set_score"),
        "generation_counts_including_ungraded": dict(generation_counts),
        "generation_tasks": generation_tasks, "failed_stages": dict(failed_stages),
        "ungraded_tasks_with_trace": sorted(tasks_with_trace - scored),
        "note": "Timeouts remain in official scores; diagnostic grouping does not change grading. No private reference/test contents are read.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    print(json.dumps(summarize(parser.parse_args().run_dir), ensure_ascii=True, indent=2))
