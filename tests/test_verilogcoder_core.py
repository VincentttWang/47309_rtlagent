"""The parts of the VerilogCoder port that can be checked without a model or Vivado."""
from __future__ import annotations

import importlib.util

import pytest

from verilogcoder import simulate, waveform
from verilogcoder.graph import base_name, build, source_excerpt
from verilogcoder.loop import input_ports
from verilogcoder.planner import parse_plan
from verilogcoder.task import extract_fences, extract_module

HAS_SLANG = importlib.util.find_spec("pyslang") is not None

MODULE = """module TopModule(input logic [7:0] a, input logic [7:0] b, output logic [7:0] y);
  logic [7:0] t;
  assign t = a + b;
  assign y = t;
endmodule
"""

VCD = """$timescale 1ps $end
$scope module tb $end
$var wire 8 ! a [7:0] $end
$var wire 8 " y [7:0] $end
$upscope $end
$enddefinitions $end
#0
b00000001 !
b00000010 "
#5
b00000101 !
#10
b00000111 "
"""


def test_plan_parser_ignores_prose_and_keeps_order():
    reply = 'Here is my plan:\n{"subtasks": [{"id": "1", "content": "ports", "source": "p"},' \
            ' {"id": "2", "content": "adder", "source": "a+b"}]}\nDone.'
    assert [row["content"] for row in parse_plan(reply)] == ["ports", "adder"]


def test_plan_parser_caps_and_drops_empty_rows():
    rows = ",".join(f'{{"id": "{index}", "content": "step {index}", "source": ""}}'
                    for index in range(10))
    plan = parse_plan('{"subtasks": [' + rows + ']}', max_subtasks=4)
    assert len(plan) == 4
    assert parse_plan('{"subtasks": [{"id": "1", "content": ""}]}') == []
    assert parse_plan("no json here") == []


def test_fences_and_module_extraction():
    reply = "text\n```verilog\nmodule Other(); endmodule\n```\n" \
            "```systemverilog\nmodule TopModule(); endmodule\n```\n"
    assert len(extract_fences(reply)) == 2
    assert "TopModule" in extract_module(reply)
    assert extract_module("no code") is None


def test_input_ports_come_from_the_header():
    assert input_ports("module TopModule(input logic [7:0] a, input logic clk,"
                       " output logic [7:0] y);") == ("a", "clk")
    assert input_ports("module M(output logic y);") == ()


def test_dump_block_is_added_once():
    bench = "module tb;\n  logic a;\nendmodule\n"
    once = simulate.with_dump(bench)
    assert once.count("$dumpvars") == 1 and "module tb;" in once
    assert simulate.with_dump(once) == once


def test_vcd_values_and_table(tmp_path):
    path = tmp_path / "wave.vcd"
    path.write_text(VCD, encoding="utf-8")
    signals = waveform.read_vcd(str(path))
    assert waveform.value_at(signals["a"], 0) == "00000001"
    assert waveform.value_at(signals["a"], 5) == "00000101"
    assert waveform.value_at(signals["y"], 5) == "00000010"
    rendered = waveform.table(signals, ["a", "y"], at=10)
    assert "a" in rendered and "00000111" in rendered


def test_mismatch_evidence_names_lines_without_a_waveform():
    mismatches = [{"time": "10", "signal": "y", "expected": "07", "actual": "02"}]
    text = waveform.evidence(MODULE, mismatches, "")
    assert "expected=07" in text
    if HAS_SLANG:
        assert "line" in text


@pytest.mark.skipif(not HAS_SLANG, reason="offline slang frontend not installed")
def test_graph_follows_assignments_and_guards():
    source = (
        "module TopModule(input logic clk, input logic sel, input logic [3:0] a,\n"
        "                  output logic [3:0] y);\n"
        "  always_ff @(posedge clk) begin\n"
        "    if (sel) y <= a;\n"
        "    else y <= 4'd0;\n"
        "  end\n"
        "endmodule\n"
    )
    graph = build(source)
    assert "y" in graph.edges.get("sel", {})
    assert graph.lines["y"][0] >= 4
    control, levels = graph.k_control_signals(["y"], 2)
    assert "y" in control and "sel" in control
    assert any("->" in relation for level in levels for relation in level)
    assert source_excerpt(source, 4, 5, pad=0).startswith("   4: ")


def test_base_name_strips_scope_and_slice():
    assert base_name("tb.dut.y[3:0]") == "y"


def test_a_testbench_is_never_delivered_as_the_module():
    """A repair reply often holds both; the testbench must never be the answer."""
    reply = ("```systemverilog\nmodule tb;\n  TopModule dut();\nendmodule\n```\n"
             "```systemverilog\nmodule TopModule(input a); endmodule\n```\n")
    assert "TopModule" in extract_module(reply)
    only_tb = "```systemverilog\nmodule tb;\n  TopModule dut();\nendmodule\n```\n"
    assert extract_module(only_tb) is None
    assert extract_module(only_tb, allow_any=True) is None


def test_strict_mode_needs_the_exact_top_name():
    reply = "```systemverilog\nmodule Renamed(input a); endmodule\n```\n"
    assert extract_module(reply) is None
    assert extract_module(reply, allow_any=True) is not None


# --- entity extraction and TCRG ----------------------------------------------


def test_entities_parse_tolerates_prose_and_bad_roles():
    from verilogcoder import entities
    reply = 'ok:/n{"signals": [{"name": "sr", "role": "Register", "note": "shift reg"},' \
            ' {"name": "", "role": "input"}, {"name": "in", "role": "banana"}],' \
            ' "state_transitions": "A->B on x", "examples": "|a|b|"}'
    parsed = entities.parse(reply)
    assert [row["name"] for row in parsed["signals"]] == ["sr", "in"]
    assert parsed["signals"][0]["role"] == "register"
    assert parsed["signals"][1]["role"] == "wire"      # unknown role is normalised
    assert parsed["state_transitions"] == "A->B on x"


def test_entities_parse_returns_empty_structure_on_garbage():
    from verilogcoder import entities
    for text in ("", "no json", '{"signals": "not a list"}'):
        parsed = entities.parse(text)
        assert parsed == {"signals": [], "state_transitions": "", "examples": ""}


def test_tcrg_attaches_signals_to_the_subtasks_that_name_them():
    from verilogcoder import retrieval
    plan = [{"id": "1", "content": "declare ports", "source": "interface list"},
            {"id": "2", "content": "shift sr on the clock", "source": "shift register"}]
    entities = {"signals": [{"name": "sr", "role": "register", "note": "4-bit"},
                            {"name": "unused", "role": "wire", "note": ""}],
                "state_transitions": "", "examples": ""}
    graph = retrieval.build(plan, entities)
    text = retrieval.query(graph, "2")
    assert "`sr` (register): 4-bit" in text
    assert "unused" not in text                        # not mentioned by this subtask
    assert retrieval.query(graph, "1") == "" or "`sr`" not in retrieval.query(graph, "1")
    assert retrieval.query(graph, "missing") == ""
    assert retrieval.query(graph, "2", k=0) == ""


def test_tcrg_notes_reach_only_the_subtasks_that_talk_about_state():
    from verilogcoder import retrieval
    plan = [{"id": "1", "content": "combinational output", "source": "y = a & b"},
            {"id": "2", "content": "state machine next state", "source": "transitions"}]
    entities = {"signals": [], "state_transitions": "A->B when x=1", "examples": ""}
    graph = retrieval.build(plan, entities)
    assert "A->B when x=1" in retrieval.query(graph, "2")
    assert "A->B" not in retrieval.query(graph, "1")
