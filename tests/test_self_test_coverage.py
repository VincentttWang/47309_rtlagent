"""Coverage claim: a pass over part of the interface is not a pass of the design.

Regression basis: on the 2026-10-22 mutant set, 0147's first candidate reached
2/1054 mismatches. The framework-built self-test accepted it with
`repair_eligible=True` and called it passed, because the test only compared one
output and the rest of the interface was never exercised. Nothing in the trace
recorded which outputs had been compared, so a partial pass looked like a full
one.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

# The fake Vivado stages live next door; importing them makes the fixture visible.
from test_synthesis_scheduling import GOOD, TASK, TOOLS, files, stages  # noqa: E402,F401

from fpga_agent import evaluation  # noqa: E402
from fpga_agent.controller import ControllerConfig, run_controller  # noqa: E402
from fpga_agent.knowledge import VivadoKnowledgeBase  # noqa: E402
from fpga_agent.self_test import SelfTestGenerationResult, with_coverage  # noqa: E402
from fpga_agent.verification_evidence import coverage_claim, scoped_behavior  # noqa: E402

PARTIAL = {"outputs_with_identified_comparisons": ["y"],
           "outputs_without_identified_comparison": ["z"]}
COMPLETE = {"outputs_with_identified_comparisons": ["y", "z"],
            "outputs_without_identified_comparison": []}


def test_absent_coverage_makes_no_claim():
    assert coverage_claim(None)["claim"] == "unknown"
    assert coverage_claim({})["claim"] == "unknown"


def test_uncovered_output_makes_the_claim_partial():
    claim = coverage_claim(PARTIAL)
    assert claim["claim"] == "partial"
    assert claim["covered"] == ["y"] and claim["uncovered"] == ["z"]


def test_no_identified_comparison_is_unknown_not_partial():
    """An unrecorded scope is missing information, not a narrow test."""
    claim = coverage_claim({"outputs_with_identified_comparisons": [],
                            "outputs_without_identified_comparison": ["y"]})
    assert claim["claim"] == "unknown"
    assert claim["uncovered"] == ["y"]


def test_everything_compared_is_complete():
    assert coverage_claim(COMPLETE)["claim"] == "complete"


def test_status_never_reports_passed_over_an_uncovered_output():
    base = dict(accepted=True, reason="ok", testbench_file="/tmp/tb.sv")
    assert SelfTestGenerationResult(**base).status == "passed"
    assert SelfTestGenerationResult(**base, coverage=coverage_claim(COMPLETE)).status == "passed"
    assert SelfTestGenerationResult(**base, coverage=coverage_claim(PARTIAL)).status == "partial"
    rejected = SelfTestGenerationResult(accepted=False, reason="no tb", testbench_file=None,
                                        coverage=coverage_claim(COMPLETE))
    assert rejected.status == "unknown"


def test_partial_coverage_withdraws_the_repair_licence():
    eligible = SelfTestGenerationResult(accepted=True, reason="ok", testbench_file="/tmp/tb.sv",
                                        repair_eligible=True)
    assert with_coverage(eligible, PARTIAL).repair_eligible is False
    # A complete claim keeps the licence: this must not turn into "never repair".
    assert with_coverage(eligible, COMPLETE).repair_eligible is True
    # An unknown claim changes nothing, so old callers keep their behaviour.
    assert with_coverage(eligible, None).repair_eligible is True


def test_partial_verdict_is_not_the_passed_verdict():
    passed, _ = scoped_behavior("passed", authoritative=True)
    partial, scope = scoped_behavior("partial", authoritative=True)
    assert partial != passed
    assert scope == "partial_public_checks"


def test_evaluator_downgrades_a_passing_but_narrow_self_test(tmp_path, stages):
    rtl, tb = files(tmp_path, GOOD)
    result = evaluation.evaluate_public_candidate(
        task=TASK, candidate_file=rtl, run_dir=tmp_path / "ev", tools=TOOLS,
        self_testbench_file=tb, self_test_repair_eligible=True,
        self_test_coverage=PARTIAL, defer_synthesis=True, lint_enabled=False,
        total_timeout=30)
    assert result["self_test"]["status"] == "partial"
    assert result["self_test"]["coverage"]["uncovered"] == ["z"]
    assert result["behavioral_verification"] == "public_self_test_partial"


def test_evaluator_keeps_a_fully_compared_self_test(tmp_path, stages):
    rtl, tb = files(tmp_path, GOOD)
    result = evaluation.evaluate_public_candidate(
        task=TASK, candidate_file=rtl, run_dir=tmp_path / "ev", tools=TOOLS,
        self_testbench_file=tb, self_test_repair_eligible=True,
        self_test_coverage=COMPLETE, defer_synthesis=True, lint_enabled=False,
        total_timeout=30)
    assert result["self_test"]["status"] == "passed"
    assert result["behavioral_verification"] == "public_self_test_passed"


def test_controller_carries_the_partial_verdict_into_the_result(tmp_path, stages):
    rtl, tb = files(tmp_path, GOOD)
    result = run_controller(
        task=TASK, initial_candidate_file=rtl, run_dir=tmp_path / "ctl",
        tools=TOOLS, config=ControllerConfig(max_rounds=1, total_timeout_seconds=60),
        knowledge_base=VivadoKnowledgeBase([]), self_testbench_file=tb,
        self_test_repair_eligible=True, self_test_coverage=PARTIAL,
        require_behavioral_verification=True,
    )
    assert result["behavioral_verification"] == "public_self_test_partial"


@pytest.mark.parametrize("status", ["partial", "unknown"])
def test_only_the_passed_verdict_satisfies_behavioral_verification(status):
    verdict, _ = scoped_behavior(status, authoritative=True)
    assert verdict != "public_self_test_passed"
