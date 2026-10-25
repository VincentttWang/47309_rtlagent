"""The deterministic parts: port contract, table parsing, table-driven bench."""
from __future__ import annotations

from verilogcoder import interface, tablebench, tables

POPCOUNT = """
I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise
specified.

 - input  in  (8 bits)
 - output out (4 bits)

The module should count the number of bits in the input vector that are 1.
"""

BUG_FIX = """The following module has a bug. Fix it.

module TopModule(input clk, input [3:0] d, output reg [3:0] q);
  always @(posedge clk) q <= d;
endmodule
"""

COLUMNAR = """| a | b | out |
|---|---|---|
| 0 | 0 | 0 |
| 0 | 1 | 1 |
| 1 | 0 | 1 |
| 1 | 1 | 0 |
"""

KMAP = """                bc
  a           00  01  11  10
        0 | 1 | 1 | 0 | 0 |
        1 | 0 | 1 | 1 | 0 |
"""


def test_ports_come_from_the_bullet_list():
    ports = interface.parse(POPCOUNT)
    assert [(p.direction, p.name, p.width) for p in ports] == [
        ("input", "in", 8), ("output", "out", 4)]
    assert interface.canonical(ports) == (
        "module TopModule(input [7:0] in, output logic [3:0] out);")


def test_inputs_are_nets_so_a_blocking_stimulus_cannot_lose_the_race():
    """066 under the judge's own compile flow: ``input logic`` ports take their
    value through an implicit assignment one delta late, so at a clock edge the
    design samples the pre-edge input while the reference (net ports) samples
    the new one — 6 mismatches in 266 samples, L1 instead of L3, with logic
    identical to the reference."""
    ports = interface.parse(POPCOUNT)
    header = interface.canonical(ports)
    assert "input logic" not in header
    assert header.startswith("module TopModule(input [7:0] in,")


def test_ports_fall_back_to_a_quoted_header():
    ports = interface.parse(BUG_FIX)
    assert [(p.direction, p.name, p.width) for p in ports] == [
        ("input", "clk", 1), ("input", "d", 4), ("output", "q", 4)]


def test_ports_decline_a_prompt_that_declares_nothing():
    assert interface.parse("Build a circuit that adds two numbers.") == ()


def test_compliance_is_three_valued():
    ports = interface.parse(POPCOUNT)
    good = "module TopModule(input [7:0] in, output [3:0] out);\nendmodule\n"
    bad = "module TopModule(input [7:0] data, output [3:0] out);\nendmodule\n"
    assert interface.matches(good, ports) is True
    assert interface.matches(bad, ports) is False
    assert interface.matches("not a module", ports) is None


def test_a_narrowed_port_is_a_mismatch():
    ports = interface.parse(POPCOUNT)
    narrow = "module TopModule(input [3:0] in, output [3:0] out);\nendmodule\n"
    assert interface.matches(narrow, ports) is False


def test_the_stub_carries_every_port_and_drives_zero():
    ports = interface.parse(POPCOUNT)
    stub = interface.stub(ports)
    assert "input [7:0] in" in stub and "output logic [3:0] out" in stub
    assert "assign out = '0;" in stub and stub.rstrip().endswith("endmodule")


def test_the_interface_block_is_appended_to_the_spec():
    ports = interface.parse(POPCOUNT)
    spec = interface.augment(POPCOUNT, ports)
    assert "[Interface — must match exactly]" in spec
    assert "module TopModule(input [7:0] in, output logic [3:0] out);" in spec
    assert interface.augment(POPCOUNT, ()) == POPCOUNT


def test_columnar_truth_table_is_read():
    parsed = tables.parse_table(COLUMNAR, ["a", "b"], ["out"])
    assert parsed.kind == "truth" and parsed.mapping is not None
    assert parsed.mapping["01"] == {"out": "1"}
    assert len(parsed.mapping) == 4


def test_kmap_grid_is_read_in_row_then_column_order():
    parsed = tables.parse_table(KMAP, ["a", "b", "c"], ["out"])
    assert parsed.kind == "kmap"
    assert parsed.columns[:2] == ["a", "bc"]
    assert parsed.mapping["001"] == {"out": "1"}
    assert parsed.mapping["100"] == {"out": "0"}


def test_a_waveform_table_is_refused():
    text = "time a out\n0ns 0 1\n5ns 1 0\n"
    parsed = tables.parse_table(text, ["a"], ["out"])
    assert parsed.kind == "waveform"


def test_truth_table_bench_drives_every_listed_row():
    ports = (interface.Port("input", "a", 1), interface.Port("input", "b", 1),
             interface.Port("output", "out", 1))
    bench = tablebench.build(COLUMNAR, ports)
    assert bench is not None and bench.rows == 4
    text = bench.text
    assert "TopModule dut (.out(out), .a(a), .b(b));" in text
    assert text.count("MISMATCH") == 4
    assert "a = 1'd1; b = 1'd0;" in text
    assert "TEST PASSED" in text


def test_bench_is_refused_when_it_cannot_be_an_oracle():
    ports = (interface.Port("input", "a", 1), interface.Port("input", "b", 1),
             interface.Port("output", "out", 1))
    sequential = ports + (interface.Port("input", "clk", 1),)
    assert tablebench.build(COLUMNAR, sequential) is None
    assert tablebench.build(COLUMNAR, ()) is None
    assert tablebench.build("no table here", ports) is None


def test_bench_refuses_dont_care_rows():
    text = """| a | b | out |
|---|---|---|
| 0 | 0 | x |
| 0 | 1 | 1 |
| 1 | 0 | 0 |
| 1 | 1 | 1 |
"""
    ports = (interface.Port("input", "a", 1), interface.Port("input", "b", 1),
             interface.Port("output", "out", 1))
    bench = tablebench.build(text, ports)
    assert bench is not None and bench.rows == 3


def test_kmap_bench_follows_the_table_not_the_port_order():
    ports = (interface.Port("input", "c", 1), interface.Port("input", "b", 1),
             interface.Port("input", "a", 1), interface.Port("output", "out", 1))
    bench = tablebench.build(KMAP, ports)
    assert bench is not None and bench.rows == 8
    # Key 001 is a=0,b=0,c=1 regardless of declaration order.
    assert "a = 1'd0; b = 1'd0; c = 1'd1;" in bench.text


# --- wiring -----------------------------------------------------------------


def test_a_table_in_the_prompt_replaces_the_model_bench(monkeypatch, tmp_path):
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.task import Budget, TaskState

    monkeypatch.setattr(extract, "invariants", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(extract, "logic", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: (
        [{"id": "1", "content": "gate", "source": "table"}], 0.0, "1 subtasks"))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (
        "module TopModule(input a, input b, output out);\n  assign out = a & b;\nendmodule\n", []))
    monkeypatch.setattr(planner, "baseline_write", lambda *a, **k: (
        "module TopModule(input a, input b, output out);\n  assign out = a & b;\nendmodule\n", 0.0))
    monkeypatch.setattr(planner, "write_testbench",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("the model must not be asked for a bench")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(
        kind="mismatch", mismatches=[{"time": "1", "signal": "out",
                                      "expected": "1", "actual": "0"}]))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    prompt = COLUMNAR + "\n - input a\n - input b\n - output out\n"
    task = TaskState(task_id="t", prompt=prompt)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    names = [stage.name for stage in task.attempts]
    assert "testbench_table" in names and "testbench" not in names
    assert result.reason == "mismatch"


def test_a_module_that_cannot_elaborate_is_replaced_by_a_stub(monkeypatch, tmp_path):
    from verilogcoder import loop, simulate
    from verilogcoder.task import TaskState

    monkeypatch.setattr(simulate, "elaborate",
                        lambda module, top, workdir, **k: ("assign out = '0;" in module, ""))
    task = TaskState(task_id="t", prompt=POPCOUNT)
    result = loop.Result(module="module TopModule(input [7:0] in, output [3:0] out);\n"
                                "  assign out = in /\nendmodule\n", reason="repair_declined")

    out = loop._floor(result, task, tmp_path, top="TopModule")
    assert "assign out = '0;" in out.module
    assert out.reason.endswith("/l1_stub")
    assert "l1_stub" in [stage.name for stage in task.attempts]



def test_only_a_reproducing_named_mismatch_earns_a_repair(monkeypatch, tmp_path):
    """031/080/133/144 were correct before repair and wrong after it."""
    from verilogcoder import loop, simulate
    from verilogcoder.task import Budget

    class Sim:
        def __init__(self, kind, items):
            self.kind, self.mismatches = kind, items

        @property
        def ok(self):
            return self.kind == "passed"

    budget = Budget(total_seconds=600)
    named = [{"signal": "q", "expected": "3", "actual": "5"}]
    vague = [{"time": "10", "signal": None, "expected": None, "actual": None}]

    assert not loop._confirmed("m", "tb", tmp_path, 0, Sim("mismatch", vague), "TopModule", budget)

    monkeypatch.setattr(simulate, "run", lambda *a, **k: Sim("mismatch", named))
    assert loop._confirmed("m", "tb", tmp_path, 0, Sim("mismatch", named), "TopModule", budget)

    monkeypatch.setattr(simulate, "run", lambda *a, **k: Sim("passed", []))
    assert not loop._confirmed("m", "tb", tmp_path, 1, Sim("mismatch", named), "TopModule", budget)

    other = [{"signal": "q", "expected": "1", "actual": "0"}]
    monkeypatch.setattr(simulate, "run", lambda *a, **k: Sim("mismatch", other))
    assert not loop._confirmed("m", "tb", tmp_path, 2, Sim("mismatch", named), "TopModule", budget)


def test_a_problem_with_no_check_uses_the_baselines_single_call(monkeypatch, tmp_path):
    """Nothing to check it against: one call in the baseline's shape, not three."""
    from verilogcoder import loop, planner, simulate
    from verilogcoder.task import Budget, TaskState

    prompt = """ - input  a (16 bits)
 - input  b (16 bits)
 - output out (16 bits)

Compute something the problem never pins down, over a wide input.
"""
    monkeypatch.setattr(loop.planner, "make_plan", lambda *a, **k: (
        _ for _ in ()).throw(AssertionError("an unverifiable problem needs no plan")))
    seen = {}

    def fake_baseline(client, spec, *, top="TopModule", timeout=None):
        seen["spec"] = spec
        return "module TopModule(input logic [15:0] a, output logic [15:0] out);\n" \
               "assign out = a;\nendmodule\n", 3.0

    monkeypatch.setattr(loop.planner, "baseline_write", fake_baseline)
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))

    task = TaskState(task_id="t", prompt=prompt)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    # One call, one module, and no verdict claimed: there is nothing to check
    # against, so the run says "unverified" rather than "passed".
    assert result.reason == "unverified"
    assert "assign out = a;" in result.module
    assert "baseline_write" in [stage.name for stage in task.attempts]
    assert "plan" not in [stage.name for stage in task.attempts]


def test_a_problem_with_an_output_declared_as_input_is_not_restated():
    """031 declares q as an input; restating it makes the model deliver nothing."""
    from verilogcoder import interface

    prompt = " - input clk\n - input d\n - input q\n\nA single D flip-flop.\n"
    ports = interface.parse(prompt)
    assert [p.direction for p in ports] == ["input", "input", "input"]
    assert interface.augment(prompt, ports) == prompt


# tasks_cvdp declares ports in ANSI style, with the type keyword in the bullet.
CVDP_PORTS = """I would like you to implement a module named TopModule with the following interface:

- input  logic               clk
- input  logic signed [7:0]  x_in
- input  logic [1:0]         access_way // Which way was just accessed
- output logic [15:0]        y_out
- output logic               valid_out

Description:
Design a 4-tap FIR filter.
"""


def test_a_bullet_that_names_its_type_still_yields_the_port_name():
    """Every cvdp port used to be named ``logic``: the reader took the token
    after the direction, which on that bank is the type keyword."""
    ports = interface.parse(CVDP_PORTS)
    assert [(p.direction, p.name, p.width) for p in ports] == [
        ("input", "clk", 1), ("input", "x_in", 8), ("input", "access_way", 2),
        ("output", "y_out", 16), ("output", "valid_out", 1)]
    assert interface.canonical(ports).startswith(
        "module TopModule(input clk, input [7:0] x_in, input [1:0] access_way")


MULTI_BULLET = """- input  logic [7:0] a00, a01, a10, a11
- output logic [16:0] c00, c01, c10, c11

- Output transaction is valid only when BOTH inputs are valid: m_valid = s0_valid & s1_valid.
- Input block_in[65:64] is the 2-bit synchronization header:
"""


def test_a_bullet_listing_several_ports_declares_all_of_them():
    """cvdp_15/cvdp_46 write four ports on one line; reading the last name
    dropped three quarters of the interface."""
    ports = interface.parse(MULTI_BULLET)
    assert [(p.direction, p.name, p.width) for p in ports] == [
        ("input", "a00", 8), ("input", "a01", 8),
        ("input", "a10", 8), ("input", "a11", 8),
        ("output", "c00", 17), ("output", "c01", 17),
        ("output", "c10", 17), ("output", "c11", 17)]


def test_a_sentence_that_starts_with_output_is_not_a_port():
    """cvdp_32/42/49 have prose bullets beginning "Output ..." / "Input ...".
    They were parsed as declarations and injected bogus ports into the header."""
    prose = ("- Output transaction is valid only when BOTH inputs are valid: "
             "m_valid = s0_valid & s1_valid.\n"
             "- Output encrypted_state = internal_state ^ cipher_key.\n")
    assert interface.parse(prose) == ()


def test_a_header_keeps_its_width_across_comma_separated_names():
    """The reference solution writes ``input logic [7:0] a00, a01, ...``;
    resetting the width per item made a01 look 1 bit wide in this reader."""
    header = ("module TopModule (\n"
              "  input  logic [7:0] a00, a01,\n"
              "  input  logic       clk,\n"
              "  output logic [16:0] c0, c1\n"
              ");\n")
    match = interface.HEADER.search(header)
    ports = interface._header_ports(match.group("ports"))
    assert [(p.name, p.width) for p in ports] == [
        ("a00", 8), ("a01", 8), ("clk", 1), ("c0", 17), ("c1", 17)]


def test_a_comment_inside_a_header_is_not_a_port():
    """Prob150's reference writes ``input [9:0] state, // 10-bit one-hot current
    state``; the comment words became ports named one/hot/current."""
    header = ("module TopModule (\n"
              "  input ack,\n"
              "  input [9:0] state, // 10-bit one-hot current state\n"
              "  output done\n"
              ");\n")
    match = interface.HEADER.search(header)
    ports = interface._header_ports(match.group("ports"))
    assert [(p.direction, p.name, p.width) for p in ports] == [
        ("input", "ack", 1), ("input", "state", 10), ("output", "done", 1)]
