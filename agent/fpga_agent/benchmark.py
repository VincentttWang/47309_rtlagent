from __future__ import annotations

import csv
import json
import math
import os
import re
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable


JobRunner = Callable[[str, str, Path], dict]
LEVEL_COEFFICIENTS = {"L0": 0.0, "L1": 0.2, "L2": 0.7, "L3": 1.0}


@dataclass(frozen=True)
class BenchmarkConfig:
    task_ids: tuple[str, ...]
    modes: tuple[str, ...]
    run_dir: Path
    run_metadata: dict
    rerun_failed: bool = False
    heartbeat_interval_seconds: float = 30.0
    heartbeat_console_interval_seconds: float = 120.0


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _level_from_evaluation(evaluation: dict | None) -> str | None:
    """Apply the official L0-L3 stage rubric to a local final evaluation.

    A local static precheck is not one of the official grading stages. If it
    prevented Vivado from running, leave the level ungraded rather than
    claiming that the official judge reached L0.
    """

    if not isinstance(evaluation, dict):
        return None
    if evaluation.get("tool_error"):
        return None
    verification = evaluation.get("verification")
    if not isinstance(verification, dict):
        return None
    stages = verification.get("stages")
    if not isinstance(stages, dict):
        return None
    diagnostic_text = "\n".join(
        str(line)
        for stage in stages.values()
        if isinstance(stage, dict)
        for line in stage.get("diagnostics", [])
    )
    if re.search(r"\blicen[cs]e\b|not licensed|part_not_licensed", diagnostic_text, re.IGNORECASE):
        return None

    def status(name: str) -> str | None:
        stage = stages.get(name)
        return stage.get("status") if isinstance(stage, dict) else None

    if status("compile") != "passed" or status("elaborate") != "passed":
        if status("compile") in {None, "not_run"} and status("elaborate") in {
            None, "not_run"
        }:
            return None
        return "L0"
    if status("simulate") != "passed":
        return "L1"
    if status("synthesize") != "passed":
        return "L2"
    return "L3"


def _graded_record(record: dict) -> dict:
    enriched = dict(record)
    result_file = enriched.get("result_file")
    evaluation = _read_json(Path(result_file)) if isinstance(result_file, str) else None
    level = _level_from_evaluation(evaluation)
    basis = "final_verification" if level else "evaluation_unavailable"
    # Official judge.py assigns an empty solution L0. An Agent that completed
    # without any final RTL has the same outcome, even if planning/protocol
    # validation stopped before Vivado. Do not confuse this with a missing
    # report, interrupted run, tool failure, or an existing unscored candidate.
    no_solution_reasons = {
        "compact_planning_failed", "semantic_planning_failed",
        "semantic_planning_timeout", "semantic_review_unavailable",
        "total_timeout_after_initial_generation",
    }
    initial_generation = (evaluation or {}).get("initial_generation") or {}
    reasoning = initial_generation.get("reasoning") or {} if isinstance(initial_generation, dict) else {}
    planning = reasoning.get("planning") or {} if isinstance(reasoning, dict) else {}
    planning_exception = isinstance(planning, dict) and planning.get("status") == "planning_error"
    if (level is None and enriched.get("status") == "completed"
            and enriched.get("mode") == "agent"
            and isinstance(evaluation, dict) and evaluation.get("mode") == "agent"
            and "final_rtl_file" in evaluation and not evaluation["final_rtl_file"]
            and not evaluation.get("tool_error")
            and not planning_exception
            and evaluation.get("termination_reason") in no_solution_reasons):
        level = "L0"
        basis = "official_empty_solution_rule"
    if level is None and isinstance(evaluation, dict) and evaluation.get("tool_error"):
        basis = "tool_error"
    enriched["level"] = level
    enriched["coefficient"] = LEVEL_COEFFICIENTS.get(level)
    enriched["grading_status"] = "graded" if level else "ungraded"
    enriched["grading_basis"] = basis
    return enriched


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_progress_event(run_dir: Path, event: dict) -> dict:
    """Append one durable machine-readable and human-readable progress event."""

    payload = dict(event)
    payload.setdefault("timestamp", _utc_now())
    run_dir.mkdir(parents=True, exist_ok=True)

    with (run_dir / "progress.jsonl").open(
        "a", encoding="utf-8", newline="\n"
    ) as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())

    displayed = [str(payload["timestamp"]), str(payload.get("event", "event"))]
    for key in ("task_id", "mode", "attempt", "status", "elapsed_seconds", "message"):
        value = payload.get(key)
        if value is None:
            continue
        normalized = " ".join(str(value).splitlines())
        displayed.append(f"{key}={normalized}")
    with (run_dir / "progress.log").open(
        "a", encoding="utf-8", newline="\n"
    ) as handle:
        handle.write(" | ".join(displayed) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return payload


def _write_live_status(run_dir: Path, payload: dict) -> None:
    status = dict(payload)
    status.setdefault("schema_version", 1)
    status["updated_at"] = _utc_now()
    _write_json_atomic(run_dir / "benchmark_status.json", status)


def _next_attempt_dir(mode_dir: Path) -> Path:
    indexes: list[int] = []
    for path in mode_dir.glob("attempt_*"):
        if path.is_dir():
            try:
                indexes.append(int(path.name.removeprefix("attempt_")))
            except ValueError:
                pass
    attempt = mode_dir / f"attempt_{max(indexes, default=0) + 1:03d}"
    attempt.mkdir(parents=True, exist_ok=False)
    return attempt


def _format_duration(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "calculating"
    value = max(0, int(round(seconds)))
    hours, remainder = divmod(value, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _estimate_remaining(
    records: Iterable[dict], pending_jobs: Iterable[tuple[str, str]]
) -> float | None:
    completed = [
        record
        for record in records
        if isinstance(record.get("wall_time_seconds"), (int, float))
        and record["wall_time_seconds"] >= 0
    ]
    if not completed:
        return None
    global_average = sum(record["wall_time_seconds"] for record in completed) / len(
        completed
    )
    mode_averages: dict[str, float] = {}
    for mode in {record.get("mode") for record in completed}:
        samples = [
            record["wall_time_seconds"]
            for record in completed
            if record.get("mode") == mode
        ]
        if samples:
            mode_averages[str(mode)] = sum(samples) / len(samples)
    return sum(mode_averages.get(mode, global_average) for _, mode in pending_jobs)


def _build_summary(
    *,
    config: BenchmarkConfig,
    records: list[dict],
    pending_jobs: list[tuple[str, str]],
    started_at: str,
) -> dict:
    normal = [record for record in records if record.get("status") == "completed"]
    passed = sum(bool(record.get("passed")) for record in normal)
    failed = len(normal) - passed
    errors = sum(record.get("status") == "error" for record in records)
    total_jobs = len(config.task_ids) * len(config.modes)
    level_counts = {level: 0 for level in LEVEL_COEFFICIENTS}
    level_counts["ungraded"] = 0
    for record in records:
        level = record.get("level")
        level_counts[level if level in LEVEL_COEFFICIENTS else "ungraded"] += 1
    graded_jobs = len(records) - level_counts["ungraded"]
    coefficient_sum = round(
        sum(float(record.get("coefficient") or 0) for record in records), 4
    )
    per_mode: dict[str, dict] = {}
    for mode in config.modes:
        mode_records = [record for record in records if record.get("mode") == mode]
        mode_normal = [
            record for record in mode_records if record.get("status") == "completed"
        ]
        elapsed = [
            float(record["wall_time_seconds"])
            for record in mode_records
            if isinstance(record.get("wall_time_seconds"), (int, float))
        ]
        mode_passed = sum(bool(record.get("passed")) for record in mode_normal)
        mode_graded = [
            record for record in mode_records
            if record.get("level") in LEVEL_COEFFICIENTS
        ]
        mode_coefficient_sum = round(
            sum(float(record["coefficient"]) for record in mode_graded), 4
        )
        per_mode[mode] = {
            "finished": len(mode_records),
            "passed": mode_passed,
            "failed": len(mode_normal) - mode_passed,
            "errors": sum(record.get("status") == "error" for record in mode_records),
            "pass_rate": round(mode_passed / len(mode_normal), 4)
            if mode_normal
            else None,
            "average_wall_time_seconds": round(sum(elapsed) / len(elapsed), 3)
            if elapsed
            else None,
            "level_counts": {
                **{
                    level: sum(record.get("level") == level for record in mode_records)
                    for level in LEVEL_COEFFICIENTS
                },
                "ungraded": len(mode_records) - len(mode_graded),
            },
            "graded_jobs": len(mode_graded),
            "coefficient_sum": mode_coefficient_sum,
            "score": round(mode_coefficient_sum / len(config.task_ids), 4)
            if len(mode_graded) == len(config.task_ids)
            else None,
        }
    eta = _estimate_remaining(records, pending_jobs)
    comparison = None
    if {"baseline", "agent"}.issubset(config.modes):
        normal_by_job = {
            (record.get("task_id"), record.get("mode")): record
            for record in normal
        }
        paired = [
            (
                normal_by_job[(task_id, "baseline")],
                normal_by_job[(task_id, "agent")],
            )
            for task_id in config.task_ids
            if (task_id, "baseline") in normal_by_job
            and (task_id, "agent") in normal_by_job
        ]
        baseline_rate = per_mode["baseline"]["pass_rate"]
        agent_rate = per_mode["agent"]["pass_rate"]
        comparison = {
            "paired_tasks": len(paired),
            "agent_gain_count": sum(
                not baseline.get("passed") and bool(agent.get("passed"))
                for baseline, agent in paired
            ),
            "agent_regression_count": sum(
                bool(baseline.get("passed")) and not agent.get("passed")
                for baseline, agent in paired
            ),
            "both_passed_count": sum(
                bool(baseline.get("passed")) and bool(agent.get("passed"))
                for baseline, agent in paired
            ),
            "both_failed_count": sum(
                not baseline.get("passed") and not agent.get("passed")
                for baseline, agent in paired
            ),
            "agent_minus_baseline_pass_rate": round(agent_rate - baseline_rate, 4)
            if agent_rate is not None and baseline_rate is not None
            else None,
            "agent_minus_baseline_score": round(
                per_mode["agent"]["score"] - per_mode["baseline"]["score"], 4
            )
            if per_mode["agent"]["score"] is not None
            and per_mode["baseline"]["score"] is not None
            else None,
        }
    return {
        "schema_version": 1,
        "started_at": started_at,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "run_metadata": config.run_metadata,
        "task_count": len(config.task_ids),
        "modes": list(config.modes),
        "total_jobs": total_jobs,
        "finished_jobs": len(records),
        "pending_jobs": len(pending_jobs),
        "completion_fraction": round(len(records) / total_jobs, 4)
        if total_jobs
        else 1.0,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "level_counts": level_counts,
        "graded_jobs": graded_jobs,
        "ungraded_jobs": level_counts["ungraded"],
        "coefficient_sum": coefficient_sum,
        "score": round(coefficient_sum / total_jobs, 4)
        if total_jobs and graded_jobs == total_jobs and len(config.modes) == 1
        else None,
        "grading_basis": "official_L0_L3_rubric_from_local_final_verification",
        "estimated_remaining_seconds": round(eta, 1) if eta is not None else None,
        "estimated_remaining_hms": _format_duration(eta),
        "per_mode": per_mode,
        "comparison": comparison,
        "records": records,
    }


def _write_csv(path: Path, records: list[dict]) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fields = (
        "task_id",
        "mode",
        "status",
        "passed",
        "level",
        "coefficient",
        "grading_status",
        "termination_reason",
        "wall_time_seconds",
        "attempt_dir",
        "result_file",
        "error_type",
        "error_message",
    )
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    try:
        temporary.replace(path)
    except PermissionError:
        # Excel/WPS and some preview tools lock an open CSV on Windows. Keep
        # the latest complete CSV in .tmp and let the benchmark continue; a
        # later persist will promote it once the reader releases the lock.
        return False
    return True


def refresh_benchmark_report(run_dir: Path) -> dict:
    """Regrade saved final evaluations and rebuild reports without running jobs."""

    run_dir = run_dir.resolve()
    existing = _read_json(run_dir / "benchmark_summary.json")
    if existing is None or not isinstance(existing.get("records"), list):
        raise ValueError("A completed benchmark_summary.json is required")
    status = _read_json(run_dir / "benchmark_status.json")
    if existing.get("pending_jobs") != 0 or (
        status is not None and status.get("state") != "completed"
    ):
        raise ValueError("Cannot refresh a benchmark that is still running")
    records = [_graded_record(record) for record in existing["records"]]
    task_ids = tuple(dict.fromkeys(record["task_id"] for record in records))
    config = BenchmarkConfig(
        task_ids=task_ids,
        modes=tuple(existing.get("modes", ())),
        run_dir=run_dir,
        run_metadata=existing.get("run_metadata", {}),
    )
    summary = _build_summary(
        config=config,
        records=records,
        pending_jobs=[],
        started_at=existing["started_at"],
    )
    _write_json_atomic(run_dir / "benchmark_summary.json", summary)
    if not _write_csv(run_dir / "benchmark_summary.csv", records):
        raise PermissionError("Close benchmark_summary.csv and retry the report refresh")
    for task_id in task_ids:
        task_path = run_dir / "tasks" / task_id / "task_summary.json"
        task_summary = _read_json(task_path)
        if task_summary is None:
            continue
        task_summary["modes"] = {
            record["mode"]: record for record in records
            if record["task_id"] == task_id
        }
        task_summary["updated_at"] = _utc_now()
        _write_json_atomic(task_path, task_summary)
    return summary


def run_benchmark(
    *,
    config: BenchmarkConfig,
    runner: JobRunner,
    emit: Callable[[str], None] = print,
) -> dict:
    if not config.task_ids:
        raise ValueError("At least one task is required")
    if not config.modes or any(mode not in {"baseline", "agent"} for mode in config.modes):
        raise ValueError("Modes must contain baseline and/or agent")

    run_dir = config.run_dir.resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = run_dir / "benchmark_config.json"
    expected_manifest = {
        "schema_version": 1,
        "run_metadata": config.run_metadata,
    }
    existing_manifest = _read_json(manifest_path)
    if existing_manifest is not None and existing_manifest != expected_manifest:
        raise ValueError(
            "Benchmark configuration differs from the existing output directory; "
            "use a new --out directory."
        )
    if existing_manifest is None:
        _write_json_atomic(manifest_path, expected_manifest)

    existing_summary = _read_json(run_dir / "benchmark_summary.json")
    started_at = (
        str(existing_summary["started_at"])
        if existing_summary and existing_summary.get("started_at")
        else _utc_now()
    )
    jobs = [(task_id, mode) for task_id in config.task_ids for mode in config.modes]
    job_set = set(jobs)
    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")

    def output(message: str) -> None:
        if emit is print:
            print(message, flush=True)
        else:
            emit(message)

    def marker_path(task_id: str, mode: str) -> Path:
        return run_dir / "tasks" / task_id / mode / "result.json"

    records_by_job: dict[tuple[str, str], dict] = {}
    resumed_from_incomplete_summary = False
    if (
        existing_summary
        and existing_summary.get("run_metadata") == config.run_metadata
        and existing_summary.get("modes") == list(config.modes)
        and existing_summary.get("task_count") == len(config.task_ids)
        and existing_summary.get("total_jobs") == len(jobs)
        and isinstance(existing_summary.get("records"), list)
        and 0 < int(existing_summary.get("pending_jobs", 0)) < len(jobs)
    ):
        candidate_records: dict[tuple[str, str], dict] = {}
        valid = True
        for record in existing_summary["records"]:
            if not isinstance(record, dict):
                valid = False
                break
            key = (record.get("task_id"), record.get("mode"))
            if key not in job_set or key in candidate_records:
                valid = False
                break
            candidate_records[key] = record
        if valid and len(candidate_records) == int(
            existing_summary.get("finished_jobs", -1)
        ):
            records_by_job.update(
                (key, _graded_record(record))
                for key, record in candidate_records.items()
            )
            resumed_from_incomplete_summary = True

    if not resumed_from_incomplete_summary:
        for job in jobs:
            existing = _read_json(marker_path(*job))
            rerun = (
                config.rerun_failed
                and existing is not None
                and not existing.get("passed")
            )
            if existing is not None and not rerun:
                records_by_job[job] = _graded_record(existing)

    pending = [job for job in jobs if job not in records_by_job]

    resumed = len(records_by_job)
    if resumed:
        source = (
            "the interrupted batch summary"
            if resumed_from_incomplete_summary
            else "existing results"
        )
        output(
            f"Resume: {resumed}/{len(jobs)} jobs restored from {source}; "
            "they will be skipped."
        )

    _append_progress_event(
        run_dir,
        {
            "event": "benchmark_resumed" if resumed else "benchmark_started",
            "session_id": session_id,
            "total_jobs": len(jobs),
            "finished_jobs": resumed,
            "pending_jobs": len(pending),
            "rerun_failed": config.rerun_failed,
            "resume_source": "incomplete_summary"
            if resumed_from_incomplete_summary
            else "result_markers",
        },
    )

    csv_lock_warning_emitted = False

    def persist() -> dict:
        nonlocal csv_lock_warning_emitted
        records = [records_by_job[job] for job in jobs if job in records_by_job]
        remaining = [job for job in jobs if job not in records_by_job]
        summary = _build_summary(
            config=config,
            records=records,
            pending_jobs=remaining,
            started_at=started_at,
        )
        _write_json_atomic(run_dir / "benchmark_summary.json", summary)
        csv_path = run_dir / "benchmark_summary.csv"
        csv_updated = _write_csv(csv_path, records)
        if not csv_updated and not csv_lock_warning_emitted:
            output(
                "Warning: benchmark_summary.csv is locked by another program. "
                "The benchmark will continue and keep the latest CSV in "
                "benchmark_summary.csv.tmp. Close the CSV and resume once to promote it."
            )
            csv_lock_warning_emitted = True
        return summary

    summary = persist()
    _write_live_status(
        run_dir,
        {
            "state": "running" if pending else "completed",
            "session_id": session_id,
            "current_job": None,
            "finished_jobs": summary["finished_jobs"],
            "pending_jobs": summary["pending_jobs"],
            "total_jobs": summary["total_jobs"],
            "estimated_remaining_seconds": summary["estimated_remaining_seconds"],
            "estimated_remaining_hms": summary["estimated_remaining_hms"],
        },
    )

    def persist_task_summary(task_id: str) -> dict | None:
        task_records = {
            selected_mode: records_by_job[(task_id, selected_mode)]
            for selected_mode in config.modes
            if (task_id, selected_mode) in records_by_job
        }
        if not task_records:
            return None
        task_complete = len(task_records) == len(config.modes)
        task_summary = {
            "schema_version": 1,
            "task_id": task_id,
            "status": "completed" if task_complete else "partial",
            "passed": all(record.get("passed") for record in task_records.values())
            if task_complete
            else None,
            "finished_modes": len(task_records),
            "total_modes": len(config.modes),
            "updated_at": _utc_now(),
            "modes": task_records,
        }
        _write_json_atomic(
            run_dir / "tasks" / task_id / "task_summary.json", task_summary
        )
        return task_summary

    for restored_task_id in config.task_ids:
        persist_task_summary(restored_task_id)

    completed_tasks_logged = {
        task_id
        for task_id in config.task_ids
        if all((task_id, mode) in records_by_job for mode in config.modes)
    }

    for task_id, mode in pending:
        mode_dir = marker_path(task_id, mode).parent
        attempt_dir = _next_attempt_dir(mode_dir)
        attempt = attempt_dir.name
        started = time.monotonic()
        job_number = len(records_by_job) + 1
        output(f"[START {job_number}/{len(jobs)}] {task_id} {mode} ({attempt})")
        _append_progress_event(
            run_dir,
            {
                "event": "job_started",
                "session_id": session_id,
                "task_id": task_id,
                "mode": mode,
                "attempt": attempt,
                "job_number": job_number,
                "total_jobs": len(jobs),
            },
        )

        heartbeat_stop = threading.Event()

        def heartbeat() -> None:
            interval = max(0.01, float(config.heartbeat_interval_seconds))
            console_interval = max(
                interval, float(config.heartbeat_console_interval_seconds)
            )
            last_console_elapsed = 0.0
            while not heartbeat_stop.wait(interval):
                elapsed = round(time.monotonic() - started, 1)
                _append_progress_event(
                    run_dir,
                    {
                        "event": "job_heartbeat",
                        "session_id": session_id,
                        "task_id": task_id,
                        "mode": mode,
                        "attempt": attempt,
                        "elapsed_seconds": elapsed,
                    },
                )
                _write_live_status(
                    run_dir,
                    {
                        "state": "running",
                        "session_id": session_id,
                        "current_job": {
                            "task_id": task_id,
                            "mode": mode,
                            "attempt": attempt,
                            "elapsed_seconds": elapsed,
                        },
                        "finished_jobs": len(records_by_job),
                        "pending_jobs": len(jobs) - len(records_by_job),
                        "total_jobs": len(jobs),
                    },
                )
                if elapsed - last_console_elapsed >= console_interval:
                    output(
                        f"[WORKING {job_number}/{len(jobs)}] {task_id} {mode} "
                        f"{_format_duration(elapsed)} elapsed"
                    )
                    last_console_elapsed = elapsed

        heartbeat_thread = threading.Thread(
            target=heartbeat,
            name=f"benchmark-heartbeat-{task_id}-{mode}",
            daemon=True,
        )
        heartbeat_thread.start()
        try:
            try:
                detail = runner(task_id, mode, attempt_dir)
                record = {
                    "task_id": task_id,
                    "mode": mode,
                    "status": "completed",
                    "passed": bool(detail.get("passed")),
                    "termination_reason": detail.get(
                        "termination_reason", "unknown"
                    ),
                    "wall_time_seconds": round(time.monotonic() - started, 3),
                    "attempt_dir": str(attempt_dir.resolve()),
                    "result_file": detail.get("result_file"),
                }
            except Exception as error:  # Continue after a task-local failure.
                (attempt_dir / "error.txt").write_text(
                    traceback.format_exc(), encoding="utf-8"
                )
                record = {
                    "task_id": task_id,
                    "mode": mode,
                    "status": "error",
                    "passed": False,
                    "termination_reason": "exception",
                    "wall_time_seconds": round(time.monotonic() - started, 3),
                    "attempt_dir": str(attempt_dir.resolve()),
                    "error_type": type(error).__name__,
                    "error_message": str(error),
                }
        except KeyboardInterrupt:
            elapsed = round(time.monotonic() - started, 3)
            _append_progress_event(
                run_dir,
                {
                    "event": "job_interrupted",
                    "session_id": session_id,
                    "task_id": task_id,
                    "mode": mode,
                    "attempt": attempt,
                    "status": "interrupted",
                    "elapsed_seconds": elapsed,
                },
            )
            _write_live_status(
                run_dir,
                {
                    "state": "interrupted",
                    "session_id": session_id,
                    "current_job": {
                        "task_id": task_id,
                        "mode": mode,
                        "attempt": attempt,
                        "elapsed_seconds": elapsed,
                    },
                    "finished_jobs": len(records_by_job),
                    "pending_jobs": len(jobs) - len(records_by_job),
                    "total_jobs": len(jobs),
                },
            )
            raise
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=1.0)

        record = _graded_record(record)
        _write_json_atomic(marker_path(task_id, mode), record)
        records_by_job[(task_id, mode)] = record
        summary = persist()
        state = "PASS" if record["passed"] else "FAIL"
        if record["status"] == "error":
            state = "ERROR"
        _append_progress_event(
            run_dir,
            {
                "event": "job_completed"
                if record["status"] == "completed"
                else "job_error",
                "session_id": session_id,
                "task_id": task_id,
                "mode": mode,
                "attempt": attempt,
                "status": state,
                "passed": record["passed"],
                "level": record["level"],
                "coefficient": record["coefficient"],
                "elapsed_seconds": record["wall_time_seconds"],
                "termination_reason": record["termination_reason"],
                "finished_jobs": summary["finished_jobs"],
                "total_jobs": summary["total_jobs"],
            },
        )
        output(
            f"[{summary['finished_jobs']}/{summary['total_jobs']} "
            f"{summary['completion_fraction']:.0%}] {task_id} {mode}: {state} "
            f"[{record['level'] or 'ungraded'}] "
            f"({record['wall_time_seconds']:.1f}s) | ETA "
            f"{summary['estimated_remaining_hms']}"
        )

        task_summary = persist_task_summary(task_id)
        if task_summary is None:
            raise RuntimeError(f"Missing task summary after completing {task_id} {mode}")
        if task_summary["status"] == "completed" and task_id not in completed_tasks_logged:
            completed_tasks_logged.add(task_id)
            _append_progress_event(
                run_dir,
                {
                    "event": "task_completed",
                    "session_id": session_id,
                    "task_id": task_id,
                    "status": "PASS" if task_summary["passed"] else "FAIL",
                    "completed_modes": list(task_summary["modes"]),
                },
            )
            output(
                f"[TASK DONE] {task_id}: "
                f"{'PASS' if task_summary['passed'] else 'FAIL'}"
                + (
                    f" | " + ", ".join(
                        f"{selected_mode}={item.get('level') or 'ungraded'}"
                        for selected_mode, item in task_summary["modes"].items()
                    )
                )
            )

        _write_live_status(
            run_dir,
            {
                "state": "running" if summary["pending_jobs"] else "completed",
                "session_id": session_id,
                "current_job": None,
                "finished_jobs": summary["finished_jobs"],
                "pending_jobs": summary["pending_jobs"],
                "total_jobs": summary["total_jobs"],
                "estimated_remaining_seconds": summary[
                    "estimated_remaining_seconds"
                ],
                "estimated_remaining_hms": summary["estimated_remaining_hms"],
            },
        )

    summary = persist()
    _write_live_status(
        run_dir,
        {
            "state": "completed",
            "session_id": session_id,
            "current_job": None,
            "finished_jobs": summary["finished_jobs"],
            "pending_jobs": summary["pending_jobs"],
            "total_jobs": summary["total_jobs"],
            "estimated_remaining_seconds": 0,
            "estimated_remaining_hms": "00:00:00",
        },
    )
    _append_progress_event(
        run_dir,
        {
            "event": "benchmark_completed",
            "session_id": session_id,
            "finished_jobs": summary["finished_jobs"],
            "total_jobs": summary["total_jobs"],
            "passed": summary["passed"],
            "failed": summary["failed"],
            "errors": summary["errors"],
        },
    )
    return summary
