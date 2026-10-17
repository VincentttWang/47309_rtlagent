"""Scheduling regression with stubbed EDA stages, never actual model/task answers."""
import hashlib
import json
from pathlib import Path

import pytest

from fpga_agent import evaluation, vivado
from fpga_agent.controller import ControllerConfig, run_controller
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.models import StageResult, VivadoTools
from fpga_agent.trace import trace_to
from fpga_agent.verilog_eval import PublicRTLTask


GOOD = "module TopModule(input a, output y); assign y=a; endmodule\n"
WRONG = "module TopModule(input a, output y); assign y=~a; endmodule\n"
TASK = PublicRTLTask("unseen", "Implement TopModule(input a, output y). Set y equal to a.")
TOOLS = VivadoTools(*(Path(n) for n in ("vivado", "xvlog", "xelab", "xsim")))


@pytest.fixture
def stages(monkeypatch):
    calls = []
    def metadata(tools):
        return {"installation_version": "2026.1", "paths": {"vivado": str(tools.vivado)}}
    monkeypatch.setattr(vivado, "vivado_tool_metadata", metadata)
    monkeypatch.setattr(evaluation, "vivado_tool_metadata", metadata)
    def stage(name, command, run_dir, timeout, *args, **kwargs):
        calls.append((name, run_dir))
        source = (run_dir / "candidate.sv").read_text() if (run_dir / "candidate.sv").exists() else ""
        failed = name == "simulate" and "~a" in source
        return StageResult(name, status="failed" if failed else "passed", return_code=0,
                           diagnostics=["SELFTEST_FAIL expected=0 actual=1"] if failed else [],
                           elapsed_seconds=0.01)
    monkeypatch.setattr(vivado, "_stage_result", stage)
    return calls, stage


def files(tmp_path, source=GOOD):
    rtl = tmp_path / "input.sv"
    rtl.write_text(source)
    tb = tmp_path / "tb.sv"
    tb.write_text("module fpga_agent_selftest; endmodule")
    return rtl, tb


def fast(tmp_path, rtl, tb=None):
    return evaluation.evaluate_public_candidate(
        task=TASK, candidate_file=rtl, run_dir=tmp_path, tools=TOOLS,
        self_testbench_file=tb, self_test_repair_eligible=bool(tb),
        defer_synthesis=True, lint_enabled=False, total_timeout=30)


def gate(tmp_path, rtl, result, cache, **overrides):
    args = dict(evaluation=result, task=TASK, candidate_file=rtl, run_dir=tmp_path,
                tools=TOOLS, part="xczu3eg-sbva484-1-e", clock_period_ns=5,
                synthesis_timeout=20, total_timeout=30, cache=cache)
    args.update(overrides)
    return evaluation.complete_public_synthesis(**args)


@pytest.mark.parametrize("with_test", [True, False])
def test_fast_path_never_synthesizes_or_claims_synthesis_pass(tmp_path, stages, with_test):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb if with_test else None)
    assert result["passed"]  # Only provisional checks; controller must gate delivery.
    assert result["verification"]["stages"]["synthesize"]["status"] == "not_run"
    assert result["synthesis"] == {"status": "deferred", "passed": False,
                                   "reason": "delivery_gate_not_reached"}
    assert [name for name, _ in stages[0]] == ["compile", "elaborate"] + (["simulate"] if with_test else [])


def test_full_verifier_default_still_includes_synthesis(tmp_path, stages):
    rtl, tb = files(tmp_path)
    result = vivado.verify_rtl(tools=TOOLS, rtl_file=rtl, testbench_file=tb,
        design_top="TopModule", testbench_top="fpga_agent_selftest", run_dir=tmp_path / "full", task_id="unseen")
    assert result.passed and result.stages["synthesize"].passed
    assert [name for name, _ in stages[0]] == ["compile", "elaborate", "simulate", "synthesize"]


def controller(tmp_path, rtl, tb=None, **kwargs):
    enabled = kwargs.pop("synthesize_on_delivery", True)
    return run_controller(task=TASK, initial_candidate_file=rtl, run_dir=tmp_path,
        tools=TOOLS, config=ControllerConfig(max_rounds=2, total_timeout_seconds=30,
                                           synthesize_on_delivery=enabled),
        knowledge_base=VivadoKnowledgeBase([]), self_testbench_file=tb,
        self_test_repair_eligible=bool(tb), **kwargs)


def test_functional_failure_repairs_without_synthesis_until_ready(tmp_path, stages):
    rtl, tb = files(tmp_path, WRONG)
    requests = []
    class Repair:
        def repair(self, request):
            requests.append(request)
            return GOOD
    result = controller(tmp_path / "controller", rtl, tb,
                        repair_provider=Repair(), require_behavioral_verification=True)
    assert result["passed"] and result["rounds_completed"] == 2
    assert requests[0].failure["category"] == "functional_mismatch"
    synths = [folder for name, folder in stages[0] if name == "synthesize"]
    assert len(synths) == 1 and "round_01" in str(synths[0])
    assert result["attempts"][0]["synthesis"]["status"] == "deferred"
    assert result["attempts"][1]["synthesis"]["passed"]


@pytest.mark.parametrize("conflict", [False, True])
def test_unverified_or_rejected_candidate_does_not_synthesize(tmp_path, stages, conflict):
    rtl, _ = files(tmp_path)
    def review(*args):
        return {"status": "grounded_model_conflict", "diagnostics": ["public behavior differs"]}
    result = controller(tmp_path / "controller", rtl,
        require_behavioral_verification=True, candidate_review_provider=review if conflict else None)
    assert not result["passed"]
    assert not any(name == "synthesize" for name, _ in stages[0])


def test_synthesis_failure_uses_existing_repair_loop(tmp_path, stages, monkeypatch):
    rtl, tb = files(tmp_path)
    original = stages[1]
    synth_calls = []
    def stage(name, command, run_dir, timeout, *args, **kwargs):
        if name == "synthesize":
            synth_calls.append(run_dir)
            if len(synth_calls) == 1:
                return StageResult(name, status="failed", return_code=1,
                                   diagnostics=["ERROR: [Synth 8-1] cannot synthesize this construct"])
        return original(name, command, run_dir, timeout, *args, **kwargs)
    monkeypatch.setattr(vivado, "_stage_result", stage)
    requests = []
    class Repair:
        def repair(self, request):
            requests.append(request)
            # A prose comment is not a synthesis repair. Change the actual
            # implementation form while preserving the same public behavior.
            return GOOD.replace("assign y=a;", "always_comb y=a;")
    result = controller(tmp_path / "controller", rtl, tb,
                        repair_provider=Repair(), require_behavioral_verification=True)
    assert result["passed"] and len(synth_calls) == 2
    assert requests[0].failure["category"] == "synthesis_error"
    assert result["attempts"][0]["synthesis"]["passed"] is False
    assert result["attempts"][1]["synthesis"]["passed"] is True
    final = json.loads((tmp_path / "controller/rounds/round_01/evaluation.json").read_text())
    assert final["verification"]["stages"]["synthesize"]["status"] == "passed"


def test_synthesis_environment_failure_never_becomes_rtl_repair(tmp_path, stages, monkeypatch):
    rtl, tb = files(tmp_path)
    original = stages[1]
    def stage(name, command, run_dir, timeout, *args, **kwargs):
        if name == "synthesize":
            return StageResult(name, status="failed", return_code=1,
                               diagnostics=["ERROR: No valid license found"])
        return original(name, command, run_dir, timeout, *args, **kwargs)
    monkeypatch.setattr(vivado, "_stage_result", stage)
    result = controller(tmp_path / "controller", rtl, tb, require_behavioral_verification=True)
    assert not result["passed"] and result["termination_reason"] == "non_rtl_failure"
    assert result["attempts"][0]["failure"]["failure_class"] == "environment"


def test_synthesis_success_cache_is_exact_and_traced(tmp_path, stages):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb)
    cache = {}
    with trace_to(tmp_path / "trace.jsonl"):
        first = gate(tmp_path / "synth1", rtl, result, cache)
        again = gate(tmp_path / "synth2", rtl, result, cache)
    assert first["passed"] and again["passed"]
    assert first["synthesis"]["reused"] is False
    assert again["synthesis"]["reused"] is True
    assert sum(name == "synthesize" for name, _ in stages[0]) == 1
    assert again["synthesis"]["artifact"] == first["synthesis"]["artifact"]
    events = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    assert events[-1]["tool"] == "delivery_synthesis" and events[-1]["reused"]
    assert events[-1]["candidate_sha256"] == hashlib.sha256(rtl.read_bytes()).hexdigest()


@pytest.mark.parametrize("change", ["source", "part", "clock", "top", "tools", "version"])
def test_synthesis_cache_invalidates_changed_context(tmp_path, stages, monkeypatch, change):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb)
    cache = {}
    gate(tmp_path / "synth1", rtl, result, cache)
    overrides = {}
    if change == "source":
        rtl.write_text(GOOD + "// changed bytes\n")
        result = fast(tmp_path / "fast2", rtl, tb)
    elif change == "part": overrides["part"] = "other_part"
    elif change == "clock": overrides["clock_period_ns"] = 10
    elif change == "top": overrides["task"] = PublicRTLTask("unseen", TASK.prompt, design_top="OtherTop")
    elif change == "tools": overrides["tools"] = VivadoTools(*(Path("other") / n for n in ("vivado", "xvlog", "xelab", "xsim")))
    else: monkeypatch.setattr(evaluation, "vivado_tool_metadata", lambda tools: {"installation_version": "changed"})
    result = gate(tmp_path / "synth2", rtl, result, cache, **overrides)
    assert result["synthesis"]["reused"] is False
    assert sum(name == "synthesize" for name, _ in stages[0]) == 2


def test_budget_exhaustion_is_not_a_pass_even_with_cached_success(tmp_path, stages):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb)
    cache = {}
    gate(tmp_path / "synth1", rtl, result, cache)
    expired = gate(tmp_path / "expired", rtl, result, cache, total_timeout=0)
    assert not expired["passed"] and expired["stop_reason"] == "synthesize_timeout"
    assert sum(name == "synthesize" for name, _ in stages[0]) == 1
    assert expired["synthesis"]["passed"] is False


def test_gate_rejects_changed_source_after_public_checks(tmp_path, stages):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb)
    rtl.write_text(WRONG)
    with pytest.raises(ValueError, match="differs"):
        gate(tmp_path / "synth", rtl, result, {})
    assert not any(name == "synthesize" for name, _ in stages[0])


def test_failed_synthesis_is_never_reused(tmp_path, stages, monkeypatch):
    rtl, tb = files(tmp_path)
    result = fast(tmp_path / "fast", rtl, tb)
    original = stages[1]
    calls = []
    def stage(name, command, run_dir, timeout, *args, **kwargs):
        if name == "synthesize":
            calls.append(run_dir)
            return StageResult(name, status="failed", return_code=1,
                               diagnostics=["ERROR: [Synth 8-1] unsupported construct"])
        return original(name, command, run_dir, timeout, *args, **kwargs)
    monkeypatch.setattr(vivado, "_stage_result", stage)
    cache = {}
    assert not gate(tmp_path / "one", rtl, result, cache)["passed"]
    assert not gate(tmp_path / "two", rtl, result, cache)["passed"]
    assert cache == {} and len(calls) == 2


def test_bad_test_isolated_without_running_synthesis(tmp_path, stages, monkeypatch):
    rtl, tb = files(tmp_path)
    original = stages[1]
    def stage(name, command, run_dir, timeout, *args, **kwargs):
        if name == "compile" and str(tb.resolve()) in command:
            return StageResult(name, status="failed", return_code=1,
                               diagnostics=[f"ERROR: [VRFC 10-1] syntax error [{tb.name}:1]"])
        return original(name, command, run_dir, timeout, *args, **kwargs)
    monkeypatch.setattr(vivado, "_stage_result", stage)
    result = fast(tmp_path / "fast", rtl, tb)
    assert result["self_test"]["status"] == "invalid_discarded"
    assert result["behavioral_verification"] == "unverified"
    assert result["synthesis"]["passed"] is False
    assert not any(name == "synthesize" for name, _ in stages[0])


def test_gate_does_not_promote_failed_public_checks(tmp_path, stages):
    rtl, tb = files(tmp_path, WRONG)
    result = fast(tmp_path / "fast", rtl, tb)
    result = gate(tmp_path / "gate", rtl, result, {})
    assert not result["passed"] and result["failure"]["category"] == "functional_mismatch"
    assert not any(name == "synthesize" for name, _ in stages[0])


def test_default_agent_delivers_after_public_checks_without_synthesis(tmp_path, stages):
    assert ControllerConfig().synthesize_on_delivery is False
    rtl, tb = files(tmp_path)
    result = controller(tmp_path / "controller", rtl, tb,
                        synthesize_on_delivery=False, require_behavioral_verification=True)
    assert result["passed"] and result["synthesis_policy"] == "disabled"
    assert not any(name == "synthesize" for name, _ in stages[0])
    saved = json.loads((tmp_path / "controller/rounds/round_00/evaluation.json").read_text())
    assert saved["behavioral_verification"] == "public_self_test_passed"
    assert saved["verification"]["stages"]["synthesize"]["status"] == "not_run"
    assert saved["synthesis"] == {"status": "not_run", "passed": False,
                                  "reason": "disabled_by_configuration"}


def test_disabling_synthesis_preserves_functional_repair(tmp_path, stages):
    rtl, tb = files(tmp_path, WRONG)
    requests = []
    class Repair:
        def repair(self, request):
            requests.append(request)
            return GOOD
    result = controller(tmp_path / "controller", rtl, tb, repair_provider=Repair(),
                        synthesize_on_delivery=False, require_behavioral_verification=True)
    assert result["passed"] and result["rounds_completed"] == 2
    assert requests[0].failure["category"] == "functional_mismatch"
    assert not any(name == "synthesize" for name, _ in stages[0])


def test_cli_synthesis_is_an_explicit_opt_in():
    from fpga_agent.cli import build_parser
    args = ["benchmark", "--dataset-dir", "dataset", "--out", "runs", "--model", "test-model"]
    assert build_parser().parse_args(args).agent_synthesis is False
    assert build_parser().parse_args(args + ["--agent-synthesis"]).agent_synthesis is True
