"""Official task entry: ``python3 -m cxd_pipeline.entry <input_dir> <output_dir>``.

Same contract as before: read only ``prompt.txt`` (+ optional ``interface.txt``),
write ``solution.v`` and ``trace.jsonl``. The scratch directory is kept under
``output_dir/diagnostics`` so a bad run can be read back afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
import traceback
from pathlib import Path

from cxd_pipeline import loop
from cxd_pipeline.client import Client
from cxd_pipeline.task import Budget, TaskState, env_float, env_int


def _write_trace(path: Path, events: list[dict]) -> None:
    """Append the stage events, keeping the per-call lines already on disk.

    The previous version rewrote the whole file here, which silently discarded
    every "llm" line the client had appended during the run -- the trace then
    carried stage names only. Existing (event, ts) pairs are skipped so the
    incremental start line is not duplicated.
    """
    seen: set[tuple] = set()
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            seen.add((obj.get("event"), obj.get("ts")))
    except OSError:
        pass
    payload = []
    for event in events:
        key = (event.get("event"), event.get("ts"))
        if key in seen:
            continue
        seen.add(key)
        payload.append(json.dumps(event, ensure_ascii=False))
    if not payload:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(payload) + "\n")


def solve(input_dir: Path, output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    solution = output_dir / "solution.v"
    trace_path = output_dir / "trace.jsonl"
    solution.write_text("", encoding="utf-8")
    events: list[dict] = []
    started = time.time()

    prompt = (input_dir / "prompt.txt").read_text(encoding="utf-8")
    interface_file = input_dir / "interface.txt"
    if interface_file.is_file():
        interface = interface_file.read_text(encoding="utf-8").strip()
        if interface:
            prompt += "\n\nInterface:\n" + interface
    if not prompt.strip():
        _write_trace(trace_path, [{"event": "empty_prompt"}])
        return 1

    deadline_s = env_float("FPGA_DEADLINE_S", 900.0)
    budget = Budget(total_seconds=max(30.0, deadline_s - 5.0))
    model = os.environ.get("MODEL_NAME", "").strip() or "gpt-oss-20b"
    client = Client(model=model, budget=budget,
                    effort=os.environ.get("VC_REASONING_EFFORT", "low"))
    task = TaskState(task_id=os.getenv("FPGA_TASK_ID", input_dir.name), prompt=prompt)
    # Appended to as it runs: a task killed by the harness timeout still says
    # which stage it died in, instead of leaving an empty directory.
    task.trace_path = trace_path
    events.append({"event": "start", "model": model, "budget_s": budget.total_seconds,
                   "max_subtasks": env_int("VC_MAX_SUBTASKS", 2)})
    with open(trace_path, "a", encoding="utf-8") as _h:
        _h.write(json.dumps(events[-1], ensure_ascii=False) + "\n")

    # Artifacts are written where they are wanted: copying a scratch directory
    # at the end loses everything when the harness kills the task.
    workdir = output_dir / "diagnostics"
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    # Every prompt and reply lands in diagnostics/llm/, so a stage that
    # produced nothing can be read back instead of guessed at.
    client.log_dir = workdir / "llm"
    client.trace_path = trace_path
    os.environ["VC_TRACE_PATH"] = str(trace_path)
    try:
        result = loop.solve(task, client, budget, workdir,
                            max_debug=env_int("VC_MAX_DEBUG", 2))
        events.extend({"event": "stage", "name": stage.name,
                       "seconds": stage.seconds, "ok": stage.ok,
                       "detail": stage.detail} for stage in task.attempts)
        if result.module.strip():
            solution.write_text(result.module, encoding="utf-8")
        events.append({"event": "result", "passed": result.passed,
                       "reason": result.reason, "rounds": result.rounds,
                       "bytes": solution.stat().st_size,
                       "elapsed_s": round(time.time() - started, 1)})
        summary = {"task_id": task.task_id, "model": model,
                   "passed": result.passed, "reason": result.reason,
                   "rounds": result.rounds, "bytes": solution.stat().st_size,
                   "llm_calls": client.calls,
                   "elapsed_s": round(time.time() - started, 1),
                   "stages": [{"name": stage.name, "seconds": stage.seconds,
                               "ok": stage.ok, "detail": stage.detail}
                              for stage in task.attempts]}
        (output_dir / "result.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as error:  # noqa: BLE001 - the official protocol wants an empty file
        events.append({"event": "crash", "error": f"{type(error).__name__}: {error}",
                       "traceback": traceback.format_exc()[-1500:]})
        (output_dir / "result.json").write_text(json.dumps(
            {"task_id": task.task_id, "model": model, "passed": False,
             "reason": "crash", "error": f"{type(error).__name__}: {error}",
             "llm_calls": client.calls,
             "elapsed_s": round(time.time() - started, 1),
             "stages": [{"name": stage.name, "seconds": stage.seconds,
                         "ok": stage.ok, "detail": stage.detail}
                        for stage in task.attempts]},
            ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        _write_trace(trace_path, events)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VerilogCoder-style RTL entry")
    parser.add_argument("input_dir", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args(argv)
    return solve(args.input_dir, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
