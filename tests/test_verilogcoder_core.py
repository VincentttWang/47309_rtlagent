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


def test_baseline_extract_takes_the_module_out_of_an_unfenced_reply():
    """The baseline prompt forbids fences, so most replies have none: 130 got a
    whole page of prose with the module inside and shipped nothing."""
    from verilogcoder.planner import baseline_extract
    bare = ("Here is the module.\n"
            "module TopModule(input logic a, output logic b);\n"
            "  assign b = ~a;\n"
            "endmodule\n"
            "That counts the bits.")
    got = baseline_extract(bare, "TopModule")
    assert got.startswith("module TopModule") and got.rstrip().endswith("endmodule")
    assert "prose" not in got and "bits" not in got
    fenced = "```verilog\nmodule TopModule(); endmodule\n```"
    assert baseline_extract(fenced, "TopModule") == "module TopModule(); endmodule\n"
    assert baseline_extract("nothing at all", "TopModule") == "nothing at all\n"


def test_baseline_write_asks_once_with_the_designer_system_prompt():
    """One call, system = the designer prompt, user = the problem. Passing the
    system text as the prompt (and a bool as system) made vLLM answer HTTP 400
    and every fallback problem ship empty."""
    from verilogcoder.planner import baseline_write

    class Stub:
        def __init__(self):
            self.seen = None

        def ask(self, prompt, **kwargs):
            self.seen = (prompt, kwargs)

            class Answer:
                text = ("module TopModule(input logic a, output logic b);\n"
                        "  assign b = ~a;\nendmodule")
                seconds = 1.0
            return Answer()

    stub = Stub()
    module, seconds = baseline_write(stub, "the problem text", top="TopModule")
    prompt, kwargs = stub.seen
    assert prompt == "the problem text"
    assert kwargs["system"].startswith("You are an expert Verilog designer")
    assert "TopModule" in kwargs["system"]
    assert kwargs["max_tokens"] == 16384
    assert module.startswith("module TopModule") and seconds == 1.0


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
