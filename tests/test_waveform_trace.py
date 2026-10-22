"""Waveform tracing: a mismatch must name the line that produced it.

Regression basis: the repair loop used to pass the whole failing transcript to
the model. On 0059 the reported mismatch was in `out`, whose driver was a
single bit of `sr`; nothing in the transcript said so, and the model edited the
shift direction instead.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

from fpga_agent.waveform_trace import (  # noqa: E402
    Assignment,
    base_name,
    assignments,
    parse_vcd,
    trace,
)

VCD = """$timescale 1ns $end
$scope module TopModule $end
$var wire 1 ! clk $end
$var wire 4 " sr $end
$var wire 1 # out $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
b0001 "
0#
$end
#5
1!
#10
0!
b0010 "
#15
1!
"""

HAS_SLANG = importlib.util.find_spec("pyslang") is not None

SHIFT_SOURCE = """module TopModule(input logic clk, output logic [3:0] sr);
  assign out = sr[3];
endmodule
"""


def test_vcd_values_are_read_by_time():
    signals = parse_vcd(VCD)
    assert signals["sr"].width == 4
    assert signals["sr"].value_at(0) == "0001"
    assert signals["sr"].value_at(5) == "0001"     # holds until the next change
    assert signals["sr"].value_at(10) == "0010"
    assert signals["clk"].value_at(5) == "1"
    assert signals["clk"].value_at(0) == "0"


def test_unknown_values_are_detectable():
    vcd = "$var wire 1 ! q $end\n#0\nx!\n#5\n0!\n"
    signals = parse_vcd(vcd)
    assert signals["q"].is_undetermined(0) is True
    assert signals["q"].is_undetermined(5) is False


def test_reference_forms_resolve_to_one_signal():
    assert base_name("tb.dut.min[3]") == "min"
    assert base_name("sr") == "sr"


def test_trace_names_the_driving_statement_without_the_slang_frontend():
    """The tracing logic itself must be testable without pyslang installed."""
    graph = (Assignment(target="out", sources=("sr",), statement="out = sr[3]", line=2),)
    signals = parse_vcd(VCD)
    finding = trace("out", graph=graph, signals=signals, time=10, expected="1", actual="0")
    assert finding is not None
    assert finding.line == 2 and "sr[3]" in finding.statement
    assert finding.inputs["sr"] == "0010"
    assert finding.reason == "driving_statement"


def test_trace_reports_no_driver_instead_of_guessing():
    finding = trace("ghost", graph=(), signals=parse_vcd(VCD), time=10)
    assert finding is not None and finding.reason == "no_driving_statement"


CHAIN_VCD = (
    "$var wire 1 ! out $end\n"
    "$var wire 1 \" mid $end\n"
    "$var wire 1 # sr $end\n"
    "#0\n0!\n0\"\n1#\n"
    "#5\n0#\n"
    "#10\n1!\n"
)

CHAIN_GRAPH = (
    Assignment(target="out", sources=("mid",), statement="out = mid", line=3),
    Assignment(target="mid", sources=("sr",), statement="mid = sr", line=4),
)


def test_cone_is_breadth_first_and_deduplicated_by_line():
    from fpga_agent.waveform_trace import cone
    graph = (
        Assignment(target="y", sources=("m",), line=5),
        Assignment(target="m", sources=("a", "b"), line=6),
        Assignment(target="m", sources=("a", "b"), line=6),  # same statement seen twice
    )
    found = cone("y", graph, max_depth=3)
    assert [(item.line, distance) for item, distance in found] == [(5, 0), (6, 1)]


def test_cone_respects_the_depth_bound():
    from fpga_agent.waveform_trace import cone
    assert [item.line for item, _ in cone("out", CHAIN_GRAPH, max_depth=1)] == [3]


def test_changed_window_names_only_signals_that_moved():
    from fpga_agent.waveform_trace import changed_between
    signals = parse_vcd(CHAIN_VCD)
    assert changed_between(signals, None, 0) == ("mid", "out", "sr")
    assert changed_between(signals, 0, 10) == ("out", "sr")
    # A window after the last change contains nothing.
    assert changed_between(signals, 10, 20) == ()


def test_cone_puts_statements_reading_a_changed_input_first():
    """Distance is not the only ordering: a steady input cannot explain the value."""
    finding = trace("out", graph=CHAIN_GRAPH, signals=parse_vcd(CHAIN_VCD),
                    time=10, expected="1", actual="0", window_start=0)
    assert finding is not None
    assert finding.statement == "out = mid"          # closest statement
    assert [item.line for item in finding.cone] == [4, 3]  # but mid <- sr ranks first


def test_hint_names_lines_and_values_instead_of_dumping_the_log():
    from fpga_agent.waveform_trace import hint
    finding = trace("out", graph=CHAIN_GRAPH, signals=parse_vcd(CHAIN_VCD),
                    time=0, expected="1", actual="0")
    text = hint(finding)
    assert "WAVEFORM LOCALISATION for out at t=0: expected 1 actual 0" in text
    assert "line 4" in text and "line 3" in text
    assert "mid=0" in text


def test_hint_is_empty_without_a_finding():
    from fpga_agent.waveform_trace import hint
    assert hint(None) == ""
    assert hint(trace("ghost", graph=(), signals=parse_vcd(VCD))) == ""


@pytest.mark.skipif(not HAS_SLANG, reason="offline slang frontend not installed")
def test_assignments_come_from_the_syntax_tree_with_line_numbers():
    source = (
        "module TopModule(input logic a, b, output logic y);\n"
        "  assign y = a & b;\n"
        "endmodule\n"
    )
    found = assignments(source)
    assert len(found) == 1
    assert found[0].target == "y"
    assert set(found[0].sources) == {"a", "b"}
    assert found[0].line == 2


@pytest.mark.skipif(not HAS_SLANG, reason="offline slang frontend not installed")
def test_procedural_assignment_is_attributed_to_its_line():
    source = (
        "module TopModule(input logic clk, d, output logic q);\n"
        "  always_ff @(posedge clk) begin\n"
        "    q <= d;\n"
        "  end\n"
        "endmodule\n"
    )
    found = assignments(source)
    assert [(item.target, item.line, item.kind) for item in found] == [("q", 3, "procedural")]


# --- from a testbench transcript ---------------------------------------------

TRANSCRIPT = (
    "SELFTEST_FAIL trace=0 step=0 output=out expected=1 actual=0\n"
    "SELFTEST_FAIL trace=0 step=1 output=out expected=0 actual=1\n"
    "SIMULATION FAILED\n"
)


def test_observations_are_read_from_the_testbench_lines():
    from fpga_agent.waveform_trace import parse_observations
    found = parse_observations(TRANSCRIPT)
    assert [(item.signal, item.expected, item.actual, item.step) for item in found] == [
        ("out", "1", "0", 0), ("out", "0", "1", 1)]


def test_a_transcript_without_observations_yields_nothing():
    from fpga_agent.waveform_trace import parse_observations
    assert parse_observations("ERROR: [VRFC 10-4982] syntax error") == ()
    assert parse_observations("") == ()


def test_localise_returns_none_when_the_log_has_no_mismatch_record():
    from fpga_agent.waveform_trace import localise
    assert localise("compilation failed", SHIFT_SOURCE) is None


@pytest.mark.skipif(not HAS_SLANG, reason="offline slang frontend not installed")
def test_localise_maps_the_first_mismatch_onto_a_source_line():
    from fpga_agent.waveform_trace import localise
    source = (
        "module TopModule(input logic a, output logic y);\n"
        "  assign y = ~a;\n"
        "endmodule\n"
    )
    finding = localise("SELFTEST_FAIL step=0 output=y expected=1 actual=0", source)
    assert finding is not None
    assert finding.line == 2 and "y = ~a" in finding.statement
    assert finding.expected == "1" and finding.actual == "0"


def test_localisation_is_only_computed_for_an_observed_mismatch():
    from fpga_agent.controller import waveform_localisation
    clean = {"stage": "compile", "diagnostics": ["ERROR: [VRFC 10-4982] syntax error"]}
    assert waveform_localisation(clean, SHIFT_SOURCE) == ""
    assert waveform_localisation({}, SHIFT_SOURCE) == ""
    assert waveform_localisation({"diagnostics": ["output=y expected=1 actual=0"]}, "") == ""


def test_localisation_reaches_the_repair_prompt_as_its_own_section():
    from fpga_agent.controller import RepairRequest
    from fpga_agent.repair import _build_repair_prompt
    from fpga_agent.verilog_eval import PublicRTLTask

    task = PublicRTLTask("t", "Implement TopModule(input a, output y). Set y equal to a.")
    request = RepairRequest(
        task=task, round_index=0, candidate=SHIFT_SOURCE,
        failure={"stage": "simulate", "category": "functional_mismatch",
                 "diagnostics": ["output=y expected=1 actual=0"],
                 "waveform_localisation": "WAVEFORM LOCALISATION for y at t=None..."},
        static_issues=[], knowledge=[])
    prompt = _build_repair_prompt(request)
    assert "WAVEFORM LOCALISATION" in prompt
    assert "search space, not a verdict" in prompt


def test_repair_prompt_is_unchanged_without_localisation():
    from fpga_agent.controller import RepairRequest
    from fpga_agent.repair import _build_repair_prompt
    from fpga_agent.verilog_eval import PublicRTLTask

    task = PublicRTLTask("t", "Implement TopModule(input a, output y). Set y equal to a.")
    request = RepairRequest(
        task=task, round_index=0, candidate=SHIFT_SOURCE,
        failure={"stage": "simulate", "category": "functional_mismatch",
                 "diagnostics": ["output=y expected=1 actual=0"]},
        static_issues=[], knowledge=[])
    assert "WAVEFORM LOCALISATION" not in _build_repair_prompt(request)
