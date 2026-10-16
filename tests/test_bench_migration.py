import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from scripts import bench
from scripts.solve_timing import run_solver


def test_timing_real_child_return_and_timezone(tmp_path):
    record = run_solver([sys.executable, "-c", "print('fixture')"], cwd=tmp_path,
                        task_id="fixture", output_dir=tmp_path)
    assert record["return_code"] == 0 and not record["timed_out"]
    assert record["solve_elapsed_s"] >= 0
    assert record["done_at_beijing"].endswith("+08:00")
    assert record["solution_bytes"] == 0  # returned does not mean correct
    assert json.loads((tmp_path / "solve_return.json").read_text()) == record


def test_timing_timeout_is_explicit_and_does_not_abort_batch(tmp_path):
    record = run_solver([sys.executable, "-c", "import time; time.sleep(10)"], cwd=tmp_path,
                        task_id="fixture", output_dir=tmp_path, timeout_s=.1)
    assert record["timed_out"] and record["return_code"] == 124


def test_bench_generation_keeps_timeout_and_return_log(tmp_path, monkeypatch, capsys):
    def fake(command, **kwargs):
        assert kwargs["timeout_s"] == 123
        assert kwargs["log_name"] == "generation.log"
        return dict(task_id="fixture", done_at_beijing="2026-10-16T12:00:00+08:00",
                    solve_elapsed_s=2, return_code=0, solution_bytes=12)
    monkeypatch.setattr(bench, "run_solver", fake)
    assert bench.run_single_generation(Path("run.sh"), Path("fixture"), tmp_path, 123) == (0, 2, 12)
    assert "[SOLVE RETURN]" in capsys.readouterr().out


def test_stream_grades_before_next_generation_finishes_and_saves_report(tmp_path, monkeypatch):
    tasks = tmp_path / "tasks"
    out = tmp_path / "out"
    for name in ("Prob001_one", "Prob002_two", "Prob003_empty"):
        path = tasks / name
        path.mkdir(parents=True)
        (path / "prompt.txt").write_text("fixture")
    first_graded = threading.Event()
    def generate(script, task, output, **kwargs):
        if task.name == "Prob002_two":
            assert first_graded.wait(3), "grading did not overlap generation"
        path = output / task.name
        path.mkdir(parents=True)
        if task.name != "Prob003_empty":
            (path / "solution.v").write_text("module TopModule; endmodule")
        return 0, .1, 0 if task.name == "Prob003_empty" else 32
    def grade(task, sol, timeout):
        first_graded.set()
        return dict(task_id=task.name, level=3, coefficient=1, tool_error=None, elapsed_s=.1)
    monkeypatch.setattr(bench, "ensure_environment", lambda: None)
    monkeypatch.setattr(bench, "run_single_generation", generate)
    monkeypatch.setattr(bench, "grade_task_single", grade)
    monkeypatch.setattr(bench, "ProcessPoolExecutor", ThreadPoolExecutor)
    args = argparse.Namespace(tasks_dir=str(tasks), task=None, range=None, mode="agent",
                              grade_only=None, output_dir=str(out), grade=True, stream=True,
                              workers=2, timeout=10, report=False)
    assert bench.execute_pipeline(args) == 0
    report = json.loads((out / "grading/grade_report.json").read_text())
    assert report["tasks_total"] == 3
    assert report["level_counts"] == {"0": 1, "1": 0, "2": 0, "3": 2}
    assert report["pass_at_1_mean"] == .6667


def test_single_empty_generation_counts_as_l0_without_judge(tmp_path, monkeypatch):
    tasks = tmp_path / "tasks" / "Prob001_one"
    tasks.mkdir(parents=True)
    (tasks / "prompt.txt").write_text("fixture")
    monkeypatch.setattr(bench, "ensure_environment", lambda: None)
    monkeypatch.setattr(bench, "run_single_generation", lambda *a, **k: (0, .1, 0))
    monkeypatch.setattr(bench, "grade_task_single", lambda *a: pytest.fail("empty solution sent to judge"))
    out = tmp_path / "out"
    args = argparse.Namespace(tasks_dir=str(tasks.parent), task=None, range=None, mode="agent",
                              grade_only=None, output_dir=str(out), grade=True, stream=True,
                              workers=2, timeout=10, report=False)
    bench.execute_pipeline(args)
    report = json.loads((out / "grading/grade_report.json").read_text())
    assert report["level_counts"]["0"] == 1 and report["score_complete"]
