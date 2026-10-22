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
