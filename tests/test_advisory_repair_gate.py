"""Evidence gate: an advisory witness may not by itself authorize an RTL edit.

Regression basis: on the 2026-10-22 mutant set, two candidates that matched the
reference (0059 shift register, 0079 timer) were replaced after a model-authored
test expected the wrong value, and the score fell from L3 to L1. Both failures
were non-authoritative (`repair_eligible=False`) yet drove a repair.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

# The fixture lives in this module-neighbour; importing it makes it visible here.
from test_synthesis_scheduling import stages  # noqa: E402,F401

from fpga_agent.controller import (  # noqa: E402
    advisory_repair_default,
    advisory_repair_permitted,
)


def test_authoritative_evidence_always_permits_repair():
    assert advisory_repair_permitted(authoritative=True, allow_advisory=False) is True


def test_advisory_evidence_is_blocked_by_default():
    assert advisory_repair_permitted(authoritative=False, allow_advisory=False) is False


def test_opt_in_restores_previous_behaviour():
    assert advisory_repair_permitted(authoritative=False, allow_advisory=True) is True


def test_environment_default_is_off(monkeypatch):
    monkeypatch.delenv("FPGA_ADVISORY_REPAIR", raising=False)
    assert advisory_repair_default() is False


@pytest.mark.parametrize("value,expected", [("1", True), ("0", False), ("", False), ("yes", False)])
def test_environment_override_is_explicit(monkeypatch, value, expected):
    monkeypatch.setenv("FPGA_ADVISORY_REPAIR", value)
    assert advisory_repair_default() is expected


def test_default_policy_keeps_the_design_and_stops(tmp_path, stages):
    """A corroborated model witness stops the run instead of editing the RTL."""
    from fpga_agent.controller import ControllerConfig, run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from test_synthesis_scheduling import GOOD, TASK, TOOLS, WRONG, files

    rtl, tb = files(tmp_path, WRONG)
    requests: list = []

    class Repair:
        def repair(self, request):
            requests.append(request)
            return GOOD

    result = run_controller(
        task=TASK, initial_candidate_file=rtl, run_dir=tmp_path / "controller",
        tools=TOOLS, config=ControllerConfig(max_rounds=2, total_timeout_seconds=100),
        knowledge_base=VivadoKnowledgeBase([]), self_testbench_file=tb,
        self_test_repair_eligible=False, require_behavioral_verification=True,
        repair_provider=Repair(),
        counterexample_review_provider=lambda *args: {
            "status": "rtl_defect",
            "diagnostics": ["A concrete public sampled-value conflict"]},
        test_recovery_provider=lambda *args: None,
    )
    assert requests == []
    assert result["termination_reason"] == "advisory_evidence_only"
    assert not result["passed"]
