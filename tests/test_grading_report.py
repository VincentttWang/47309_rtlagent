import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from scripts.grading_report import build_report, paired_scores


def report(tmp_path, ids, records, **kwargs):
    return build_report(ids, records, tmp_path / "solutions", results_dir=tmp_path / "results",
                        mode="agent", **kwargs)


def result(tid, level):
    return {"task_id": tid, "level": level, "coefficient": {0: 0, 1: .2, 2: .7, 3: 1}[level],
            "tool_error": None, "elapsed_s": 0.1, "stages": {}}


def test_134_observed_records_do_not_shrink_145_task_denominator(tmp_path):
    ids = [f"unseen_{i:03}" for i in range(145)]
    levels = [3] * 107 + [1] * 21 + [0] * 6
    r = report(tmp_path, ids, [result(tid, level) for tid, level in zip(ids, levels)])
    assert r["tasks_total"] == r["valid_count"] == 145
    assert r["empty_solution_count"] == 11
    assert r["level_counts"] == {0: 17, 1: 21, 2: 0, 3: 107}
    assert r["pass_at_1_mean"] == .7669 and r["capability_score_30"] == 23.01
    assert len(r["evaluated_records"]) == 145


def test_empty_missing_and_whitespace_solutions_are_saved_as_l0(tmp_path):
    sol = tmp_path / "solutions"
    for tid, contents in (("empty", ""), ("whitespace", " \n\t")):
        path = sol / tid / "solution.v"
        path.parent.mkdir(parents=True)
        path.write_text(contents)
    r = report(tmp_path, ["missing", "empty", "whitespace"], [])
    assert r["score_complete"] and r["level_counts"][0] == 3
    assert r["pass_at_1_mean"] == 0
    saved = json.loads((tmp_path / "results/agent.missing.s0.json").read_text())
    assert saved["grading_basis"] == "empty_solution_rule" and saved["tool_error"] is None


def test_nonempty_ungraded_solution_is_not_a_fake_zero_or_excluded_full_score(tmp_path):
    path = tmp_path / "solutions/unseen/solution.v"
    path.parent.mkdir(parents=True)
    path.write_text("module TopModule; endmodule")
    r = report(tmp_path, ["unseen"], [])
    assert not r["score_complete"] and r["pass_at_1_mean"] is None
    assert r["ungraded_task_ids"] == ["unseen"] and r["empty_solution_count"] == 0


@pytest.mark.parametrize("error", ["LICENSE_ERROR", "judge crashed", "判定超时"])
def test_tool_errors_remain_visible_and_prevent_a_claimed_complete_score(tmp_path, error):
    bad = result("error", 0)
    bad["tool_error"] = error
    r = report(tmp_path, ["good", "error"], [result("good", 3), bad])
    assert r["valid_count"] == 1 and r["ungraded_count"] == 1
    assert r["pass_at_1_mean"] is None and r["capability_score_30"] is None
    assert r["available_records_mean"] == 1
    assert r["level_counts"][0] == 0


def test_duplicate_results_cannot_silently_choose_a_success(tmp_path):
    with pytest.raises(ValueError, match="Duplicate"):
        report(tmp_path, ["unseen"], [result("unseen", 0), result("unseen", 3)])


def test_unrelated_results_do_not_count_in_selected_scope(tmp_path):
    r = report(tmp_path, ["wanted"], [result("other", 3)])
    assert r["tasks_total"] == 1 and r["level_counts"][0] == 1
    assert r["ignored_result_task_ids"] == ["other"]


def test_level_is_the_source_of_weight_not_an_inconsistent_coefficient(tmp_path):
    wrong_weight = result("unseen", 1)
    wrong_weight["coefficient"] = 1
    r = report(tmp_path, ["unseen"], [wrong_weight])
    assert r["pass_at_1_mean"] == .2


def test_generator_failure_does_not_claim_complete_evaluation(tmp_path):
    r = report(tmp_path, ["unseen"], [], extra={"generator_error": "worker exception"})
    assert not r["score_complete"] and r["pass_at_1_mean"] is None


def test_pairing_rejects_legacy_partial_and_different_task_scopes(tmp_path):
    a = report(tmp_path / "a", ["one"], [result("one", 3)])
    b = report(tmp_path / "b", ["two"], [result("two", 3)])
    with pytest.raises(ValueError, match="task sets"):
        paired_scores(a, b)
    with pytest.raises(ValueError, match="legacy"):
        paired_scores({"pass_at_1_mean": .8299}, a)


def test_pairing_uses_full_scope_and_handles_perfect_baseline(tmp_path):
    b = report(tmp_path / "b", ["one", "two"], [result("one", 3)])
    a = report(tmp_path / "a", ["one", "two"], [result("one", 3), result("two", 3)])
    comparison = paired_scores(b, a)
    assert comparison["baseline"] == .5 and comparison["gain_score"] == 40
    assert paired_scores(a, a)["gain_score"] == 40


def make_tasks(tmp_path, ids):
    tasks, solutions = tmp_path / "tasks", tmp_path / "solutions"
    solutions.mkdir()
    for tid in ids:
        path = tasks / tid
        path.mkdir(parents=True)
        (path / "prompt.txt").write_text("public fixture")
    return tasks, solutions


def test_batch_grader_counts_missing_outputs_instead_of_dropping_them(tmp_path, monkeypatch):
    import scripts.grade_solutions as batch
    tasks, solutions = make_tasks(tmp_path, ["one", "two", "Prob034_dff8"])
    (solutions / "one.v").write_text("module TopModule; endmodule")
    calls = []
    def judge(item):
        calls.append(item)
        return result("one", 3)
    monkeypatch.setattr(batch, "_judge_worker", judge)
    r = batch.grade_all(tasks, solutions, workers=1)
    assert len(calls) == 1
    assert r["task_ids"] == ["one", "two"] and r["pass_at_1_mean"] == .5


def test_live_watcher_adds_zeros_only_after_generation_stops(tmp_path, monkeypatch):
    import scripts.watch_and_grade as watcher
    tasks, solutions = make_tasks(tmp_path, ["one", "two"])
    active = iter([True, False])
    monkeypatch.setattr(watcher, "is_generator_running", lambda: next(active, False))
    original_sleep = time.sleep
    def sleep(_):
        (solutions / "one.v").write_text("module TopModule; endmodule")
        original_sleep(.001)
    monkeypatch.setattr(watcher, "time", SimpleNamespace(time=time.time, sleep=sleep))
    monkeypatch.setattr(watcher, "judge", lambda **kwargs: result("one", 3))
    r = watcher.watch_and_grade(tasks, solutions, idle_exit_seconds=0, poll_interval=.001, workers=1)
    assert r["pass_at_1_mean"] == .5 and r["empty_solution_task_ids"] == ["two"]


def test_live_resume_does_not_hide_regenerated_solution_with_old_empty_record(tmp_path, monkeypatch):
    import scripts.watch_and_grade as watcher
    tasks, solutions = make_tasks(tmp_path, ["one"])
    build_report(["one"], [], solutions, results_dir=solutions / "grading/results", mode="agent")
    (solutions / "one.v").write_text("module TopModule; endmodule")
    monkeypatch.setattr(watcher, "is_generator_running", lambda: False)
    monkeypatch.setattr(watcher, "judge", lambda **kwargs: result("one", 3))
    r = watcher.watch_and_grade(tasks, solutions, mode_name="agent", idle_exit_seconds=0, workers=1)
    assert r["pass_at_1_mean"] == 1 and r["empty_solution_count"] == 0


def test_agent_pipeline_uses_same_full_scope_accounting(tmp_path, monkeypatch):
    import auto_agent_pipeline as pipeline
    tasks, solutions = make_tasks(tmp_path, ["one", "two"])
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "run.sh").write_text("#!/bin/sh\n")
    monkeypatch.setattr(pipeline, "REPO_ROOT", repo)
    monkeypatch.setattr(pipeline, "is_baseline_generating", lambda: False)
    monkeypatch.setattr(pipeline, "run_agent_generator", lambda tasks, out, script:
                        (out / "one" / "solution.v").write_text("module TopModule; endmodule"))
    (solutions / "one").mkdir()
    monkeypatch.setattr(pipeline, "judge", lambda *args: result("one", 3))
    original_sleep = time.sleep
    clock = [0]
    def now():
        clock[0] += 60
        return clock[0]
    monkeypatch.setattr(pipeline, "time", SimpleNamespace(time=now, sleep=lambda _: original_sleep(.001)))
    pipeline.run_pipeline(tasks, solutions, workers=1)
    r = json.loads((solutions / "grading/grade_report.json").read_text())
    assert r["pass_at_1_mean"] == .5 and r["tasks_total"] == 2
