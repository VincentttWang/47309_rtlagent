"""Measure a local solver return, separately from subsequent independent grading."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time


def run_solver(command: list[str], *, cwd: Path, task_id: str, output_dir: Path,
               mode: str = "agent", timeout_s: float | None = None,
               log_name: str = "run.log") -> dict:
    started_at = datetime.now(timezone.utc)
    started = time.monotonic()
    timed_out = False
    with (output_dir / log_name).open("w", encoding="utf-8") as log:
        try:
            process = subprocess.run(command, cwd=str(cwd), stdout=log,
                                     stderr=subprocess.STDOUT, timeout=timeout_s)
            return_code = process.returncode
        except subprocess.TimeoutExpired:
            # subprocess.run has killed and waited for the direct child here.
            return_code = 124
            timed_out = True
    elapsed = round(time.monotonic() - started, 3)
    returned_at = datetime.now(timezone.utc)
    solution = output_dir / "solution.v"
    record = {"task_id": task_id, "mode": mode, "return_code": return_code,
              "timed_out": timed_out,
              "solution_bytes": solution.stat().st_size if solution.is_file() else 0,
              "solve_elapsed_s": elapsed, "started_at": started_at.isoformat(),
              "returned_at": returned_at.isoformat(),
              "done_at_beijing": returned_at.astimezone(timezone(timedelta(hours=8))).isoformat(),
              "timing_basis": "local solver subprocess returned; excludes subsequent grading; not official HTTP done polling",
              "solver_returned": True}
    temporary = output_dir / "solve_return.json.tmp"
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(output_dir / "solve_return.json")
    return record


def return_message(record: dict) -> str:
    return (f"[SOLVE RETURN] {record['task_id']} done_at={record['done_at_beijing']} "
            f"solve={record['solve_elapsed_s']:.3f}s rc={record['return_code']} "
            f"size={record['solution_bytes']} (returned, not a correctness verdict)")
