"""Next-state logic shape: computed equations, model wraps them, bench drives it."""
from __future__ import annotations

import time

from verilogcoder import fsm, interface

PORTS = (interface.Port("input", "y", 3), interface.Port("input", "w", 1),
         interface.Port("output", "Y1", 1))

PROMPT = """ - input  y (3 bits)
 - input  w
 - output Y1

Consider the state machine shown below. Implement the next-state logic for y[1].

  A (0) --0--> B
  A (0) --1--> A
  B (0) --0--> C
  B (0) --1--> D
  C (0) --0--> E
  C (0) --1--> D
  D (0) --0--> F
  D (0) --1--> A
  E (1) --0--> E
  E (1) --1--> D
  F (1) --0--> C
  F (1) --1--> D
"""

QUOTE = """  A (0) --0--> B
  A (0) --1--> A
  B (0) --0--> C
  B (0) --1--> D
  C (0) --0--> E
  C (0) --1--> D
  D (0) --0--> F
  D (0) --1--> A
  E (1) --0--> E
  E (1) --1--> D
  F (1) --0--> C
  F (1) --1--> D"""


def payload(**overrides):
    data = {
        "kind": "fsm", "quote": QUOTE,
        "states": ["A", "B", "C", "D", "E", "F"],
        "reset_state": "A", "reset_style": "unknown", "reset_level": "unknown",
        "moore": True, "inputs": ["w"],
        "transitions": [
            {"from": "A", "when": {"w": 0}, "to": "B"},
            {"from": "A", "when": {"w": 1}, "to": "A"},
            {"from": "B", "when": {"w": 0}, "to": "C"},
            {"from": "B", "when": {"w": 1}, "to": "D"},
            {"from": "C", "when": {"w": 0}, "to": "E"},
            {"from": "C", "when": {"w": 1}, "to": "D"},
            {"from": "D", "when": {"w": 0}, "to": "F"},
            {"from": "D", "when": {"w": 1}, "to": "A"},
            {"from": "E", "when": {"w": 0}, "to": "E"},
            {"from": "E", "when": {"w": 1}, "to": "D"},
            {"from": "F", "when": {"w": 0}, "to": "C"},
            {"from": "F", "when": {"w": 1}, "to": "D"},
        ],
        "state_outputs": {},
        "state_input": "y", "state_codes": {}, "output_bits": {"Y1": 1},
    }
    data.update(overrides)
    return data


def test_the_next_state_shape_needs_no_clock_and_no_reset():
    spec, problems = fsm.parse(payload(), PORTS, PROMPT)
    assert problems == [] and spec is not None and spec.logic
    assert spec.state_codes == {name: index for index, name in enumerate("ABCDEF")}


def test_one_hot_codes_are_carried_through():
    ports = (interface.Port("input", "y", 6), interface.Port("input", "w", 1),
             interface.Port("output", "Y1", 1), interface.Port("output", "Y3", 1))
    spec, problems = fsm.parse(payload(state_codes={"A": 1, "B": 2, "C": 4, "D": 8,
                                                    "E": 16, "F": 32},
                                       output_bits={"Y1": 1, "Y3": 3}), ports, PROMPT)
    assert problems == [] and spec.logic


def test_every_output_must_map_to_a_bit():
    spec, problems = fsm.parse(payload(output_bits={}), PORTS, PROMPT)
    assert spec is None and any("output_bits" in item for item in problems)


def test_equations_are_computed_and_cover_the_table():
    spec, _ = fsm.parse(payload(), PORTS, PROMPT)
    equations = fsm.logic_equations(spec, PORTS)
    assert set(equations) == {"Y1"} and equations["Y1"]


def test_the_fallback_module_assigns_the_equation():
    spec, _ = fsm.parse(payload(), PORTS, PROMPT)
    text = fsm.logic_module(spec, PORTS)
    assert text.startswith("module TopModule(input [2:0] y, input w, output logic Y1);")
    assert "assign Y1 =" in text and text.rstrip().endswith("endmodule")


def test_the_bench_drives_each_state_code():
    spec, _ = fsm.parse(payload(), PORTS, PROMPT)
    bench = fsm.logic_bench(spec, PORTS)
    assert bench.count("MISMATCH") == 12          # 6 states x 2 inputs
    assert "y = 3'd5;" in bench and "w = 1'd1;" in bench


def test_the_loop_hands_the_equations_to_the_model(monkeypatch, tmp_path):
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.client import Answer
    from verilogcoder.task import Budget, TaskState

    spec, _ = fsm.parse(payload(), PORTS, PROMPT)
    seen = {}

    def fake_handoff(client, spec_text, equations, ports, top="TopModule", **kwargs):
        seen.update(equations)
        body = "module TopModule(input [2:0] y, input w, output logic Y1);\n" \
               f"  assign Y1 = {equations['Y1']};\nendmodule\n"
        return Answer(text="```systemverilog\n" + body + "```", ok=True, seconds=2.0)

    monkeypatch.setattr(extract, "fsm", lambda *a, **k: (spec, "next-state logic"))
    monkeypatch.setattr(extract, "verify", lambda *a, **k: (True, "agrees", None, 1.0))
    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(extract, "handoff", fake_handoff)
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: ([], 0.0, "0 subtasks"))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the model must not write the logic from scratch")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    task = TaskState(task_id="t", prompt=PROMPT)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert seen.get("Y1")
    assert result.passed is True and "assign Y1" in result.module
    names = [stage.name for stage in task.attempts]
    assert "fsm_equations" in names and "expr_handoff" in names


def test_an_empty_handoff_falls_back_to_the_computed_module(monkeypatch, tmp_path):
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.client import Answer
    from verilogcoder.task import Budget, TaskState

    spec, _ = fsm.parse(payload(), PORTS, PROMPT)
    monkeypatch.setattr(extract, "fsm", lambda *a, **k: (spec, "next-state logic"))
    monkeypatch.setattr(extract, "verify", lambda *a, **k: (True, "agrees", None, 1.0))
    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(extract, "handoff", lambda *a, **k: Answer(text="", ok=False))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: ([], 0.0, "0 subtasks"))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("fallback should be the computed module")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    task = TaskState(task_id="t", prompt=PROMPT)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)
    assert result.passed is True and "fsm_synth" in [stage.name for stage in task.attempts]


# --- how the model happens to write a code or a bit index --------------------

ONEHOT_PORTS = (interface.Port("input", "y", 6), interface.Port("input", "w", 1),
                interface.Port("output", "Y1", 1))
ONEHOT_PROMPT = PROMPT.replace("y (3 bits)", "y (6 bits)")


def test_bit_string_state_codes_are_read_as_binary():
    """091 wrote {"A": "000001", "F": "100000"}; int("000010") is ten, not two."""
    data = payload()
    data["state_codes"] = {"A": "000001", "B": "000010", "C": "000100",
                           "D": "001000", "E": "010000", "F": "100000"}
    spec, problems = fsm.parse(data, ONEHOT_PORTS, ONEHOT_PROMPT)
    assert problems == [] and spec is not None
    assert spec.state_codes["B"] == 2 and spec.state_codes["F"] == 32
    assert fsm.logic_equations(spec, ONEHOT_PORTS)


WIDE_PROMPT = """ - input  state (2 bits)
 - input  in
 - output next_state (2 bits)
 - output out

  State | Next state in=0 | Next in=1
  A     | A              | B
  B     | C              | B
  C     | A              | D
  D     | C              | B
"""

WIDE_QUOTE = """  State | Next state in=0 | Next in=1
  A     | A              | B
  B     | C              | B
  C     | A              | D
  D     | C              | B"""

WIDE_PORTS = (interface.Port("input", "state", 2), interface.Port("input", "in", 1),
              interface.Port("output", "next_state", 2),
              interface.Port("output", "out", 1))


def wide_payload(output_bits):
    return {
        "kind": "fsm", "quote": WIDE_QUOTE,
        "states": ["A", "B", "C", "D"], "reset_state": "A", "moore": True,
        "inputs": ["in"], "state_input": "state",
        "state_codes": {"A": 0, "B": 1, "C": 2, "D": 3},
        "output_bits": output_bits,
        "state_outputs": {"A": {"out": 0}, "B": {"out": 0},
                          "C": {"out": 0}, "D": {"out": 1}},
        "transitions": [
            {"from": "A", "when": {"in": 0}, "to": "A"},
            {"from": "A", "when": {"in": 1}, "to": "B"},
            {"from": "B", "when": {"in": 0}, "to": "C"},
            {"from": "B", "when": {"in": 1}, "to": "B"},
            {"from": "C", "when": {"in": 0}, "to": "A"},
            {"from": "C", "when": {"in": 1}, "to": "D"},
            {"from": "D", "when": {"in": 0}, "to": "C"},
            {"from": "D", "when": {"in": 1}, "to": "B"}],
    }


def test_an_output_that_is_the_whole_next_state_takes_a_bit_per_lane():
    """100_fsm3comb exposes next_state as a 2-bit port; one index cannot say that."""
    spec, problems = fsm.parse(wide_payload({"next_state": [1, 0]}), WIDE_PORTS, WIDE_PROMPT)
    assert problems == [] and spec is not None
    assert spec.output_bits["next_state"] == (1, 0)
    text = fsm.logic_module(spec, WIDE_PORTS)
    assert "assign next_state = {" in text
    # 100_fsm3comb also exposes a Moore output; dropping it passed its own bench
    assert "assign out" in text
    bench = fsm.logic_bench(spec, WIDE_PORTS)
    assert "next_state = 2'd" in bench or "next_state" in bench
    assert "if (out !==" in bench



def test_a_prose_objection_about_a_signal_counts():
    """100_fsm3comb answered the check in prose and the objection was dropped."""
    from verilogcoder import loop

    eq = {"next_state": "in", "out": "1'b0"}
    assert loop._specific(None, eq, "Expression outputs 1 for state B when in=0, "
                                    "but diagram requires 0.")
    assert not loop._specific(None, eq, "I could not check this.")
    assert loop._specific({"signal": "out"}, eq, "")


# Prob079_fsm3onehot: the model read ``out`` twice — as lane 1 of the next-state
# code and as a Moore column — and the two readings disagree.
FIELDS_PROMPT = """ - input  in
 - input  state (4 bits)
 - output next_state (4 bits)
 - output out

  State | Next state in=0, Next state in=1 | Output
  A     | A, B                             | 0
  B     | C, B                             | 0
  C     | A, D                             | 0
  D     | C, B                             | 1
"""

FIELDS_TABLE = ("State | Next state in=0, Next state in=1 | Output\n"
                "  A     | A, B                             | 0\n"
                "  B     | C, B                             | 0\n"
                "  C     | A, D                             | 0\n"
                "  D     | C, B                             | 1")

FIELDS = {
    "kind": "fsm", "quote": FIELDS_TABLE, "states": ["A", "B", "C", "D"],
    "reset_state": "A", "moore": True, "inputs": ["in"],
    "transitions": [
        {"from": "A", "when": {"in": 0}, "to": "A"},
        {"from": "A", "when": {"in": 1}, "to": "B"},
        {"from": "B", "when": {"in": 0}, "to": "C"},
        {"from": "B", "when": {"in": 1}, "to": "B"},
        {"from": "C", "when": {"in": 0}, "to": "A"},
        {"from": "C", "when": {"in": 1}, "to": "D"},
        {"from": "D", "when": {"in": 0}, "to": "C"},
        {"from": "D", "when": {"in": 1}, "to": "B"},
    ],
    "state_outputs": {"A": {"out": 0}, "B": {"out": 0},
                      "C": {"out": 0}, "D": {"out": 1}},
    "state_input": "state", "state_codes": {"A": 1, "B": 2, "C": 4, "D": 8},
    "output_bits": {"out": 1, "next_state": [3, 2, 1, 0]},
}


def test_an_output_read_as_a_lane_and_as_a_table_column_keeps_the_column():
    """079: lane 1 of the next state is 1 exactly when the next state is B,
    while the table says out is 1 only in D. Reading the lane made module and
    bench wrong together; the column is the text, so the column wins."""
    ports = interface.parse(FIELDS_PROMPT)
    machine, problems = fsm.parse(FIELDS, ports, FIELDS_PROMPT)
    assert machine is not None, problems
    assert "out" not in machine.output_bits
    assert machine.state_codes and machine.outputs["D"]["out"] == 1
    assert machine.outputs["A"]["out"] == 0
    bench = fsm.bench(machine, ports)
    zeros = bench.count("if (out !== 1'd0)")
    ones = bench.count("if (out !== 1'd1)")
    assert (zeros, ones) == (6, 2), (zeros, ones)


def test_the_output_column_is_read_from_the_table_when_the_model_omits_it():
    """The second 079 run dropped state_outputs and the lane reading came back.

    The column is printed in the problem, so it does not depend on the model
    repeating it: a generic "Output" heading covers the one output port the
    other headings do not name.
    """
    import copy
    ports = interface.parse(FIELDS_PROMPT)
    payload = copy.deepcopy(FIELDS)
    payload.pop("state_outputs")
    machine, problems = fsm.parse(payload, ports, FIELDS_PROMPT)
    assert machine is not None, problems
    assert "out" not in machine.output_bits
    assert machine.outputs["D"]["out"] == 1 and machine.outputs["C"]["out"] == 0
    bench = fsm.bench(machine, ports)
    assert (bench.count("if (out !== 1'd0)"), bench.count("if (out !== 1'd1)")) == (6, 2)


# --- a state vector wide enough that the pool cannot be enumerated ------------
#
# 143 names 10 of its 1024 codes. With every unnamed code taken as a don't-care
# the merge pool is 2048 items, and pairing them never finished a round in 180 s,
# so the problem could not be answered at all. Growing from the named rows instead
# never enumerates the unnamed ones.

WIDE10_PORTS = (interface.Port("input", "state", 10), interface.Port("input", "in", 1),
                interface.Port("output", "next_state", 10),
                interface.Port("output", "out1", 1), interface.Port("output", "out2", 1))

MOORE10 = {"S7": (0, 1), "S8": (1, 0), "S9": (1, 1)}


def wide10_machine():
    """143 as printed: ten one-hot codes, one input, two outputs, and a note that
    the state may hold several bits at once."""
    codes = {f"S{i}": 1 << i for i in range(10)}
    when_one = {0: 2, 1: 4, 2: 8, 3: 16, 4: 32, 5: 64, 6: 128, 7: 128, 8: 2, 9: 2}
    when_zero = {0: 1, 1: 1, 2: 1, 3: 1, 4: 1, 5: 256, 6: 512, 7: 1, 8: 1, 9: 1}
    by_code = {code: name for name, code in codes.items()}
    transitions = {(f"S{i}", (value,)): by_code[(when_one if value else when_zero)[i]]
                   for i in range(10) for value in (0, 1)}
    outputs = {name: {"out1": MOORE10.get(name, (0, 0))[0],
                      "out2": MOORE10.get(name, (0, 0))[1]} for name in codes}
    return fsm.Fsm(states=tuple(codes), reset_state="S0", reset_style="",
                   reset_level="", inputs=("in",), transitions=transitions,
                   outputs=outputs, state_input="state", state_codes=codes,
                   output_bits={"next_state": tuple(range(9, -1, -1))})


def test_a_wide_state_vector_still_produces_the_reference_shape():
    """The reference is `out1 = state[8] | state[9]`, and each next-state lane is
    one term per source state. Those are the shapes that come out of growing."""
    machine = wide10_machine()
    equations = fsm.logic_equations(machine, WIDE10_PORTS)

    assert equations["out1"] == "state[8] | state[9]"
    assert equations["out2"] == "state[7] | state[9]"
    lanes = equations["next_state"].strip("{}").split(", ")
    assert len(lanes) == 10
    assert lanes[0] == "state[6] & ~in"                  # next_state[9]
    assert "state[0] & in" in lanes[8] and "state[8] & in" in lanes[8]
    assert lanes[9] == ("state[0] & ~in | state[1] & ~in | state[2] & ~in | "
                        "state[3] & ~in | state[4] & ~in | state[7] & ~in | "
                        "state[8] & ~in | state[9] & ~in")


def test_the_empty_state_code_is_not_a_dont_care():
    """The all-zero code answers 0 in the reference; leaving it free let the
    minimiser answer `~state[6] & ~state[5] & ~in`, which is 1 there."""
    rows, dont_cares, width, widths = fsm._logic_rows(wide10_machine(), WIDE10_PORTS)
    assert len(rows) == 20
    assert 0 not in dont_cares and 1 not in dont_cares     # state = 0, both inputs
    assert 20 in dont_cares and 2047 in dont_cares         # unnamed codes stay free


def test_too_wide_to_minimise_gives_up_instead_of_merging():
    """Past EXPAND_LIMIT there is no cheap path left, so the caller gets "" and
    falls back to the model. Before this guard the wide pool went to the merge
    anyway and ate the whole deadline (143/150 were 900 s of nothing)."""
    size = 22
    names = [f"b{i}" for i in range(size)]
    ones = {0, 1, 2}
    dont_cares = set(range(3, 1 << size))

    started = time.monotonic()
    assert fsm._minimise(ones, dont_cares, names) == ""
    assert time.monotonic() - started < 5.0


# --- outputs printed as a tuple after the state -------------------------------
#
# 143 prints ``S7 (0, 1) --0--> S0`` and says the tuple is "(out1, out2)". The
# model handed both outputs back as lanes of the next-state code instead, which
# made out1 and out2 both equal next_state[0]; the module and its bench agreed
# with each other and both disagreed with the diagram. The tuple is printed, so
# the script reads it and the table column wins over the lane.

ARROW_PROMPT = """ - input  in
 - input  state (2 bits)
 - output next_state (2 bits)
 - output out1
 - output out2

Given the follow state machine with 1 input and 2 outputs (the outputs
are given as "(out1, out2)"):

  S0 (0, 0) --0--> S0
  S0 (0, 0) --1--> S1
  S1 (0, 1) --0--> S0
  S1 (0, 1) --1--> S1

The outputs are zero unless otherwise specified.
"""

ARROW_QUOTE = ("  S0 (0, 0) --0--> S0\n  S0 (0, 0) --1--> S1\n"
               "  S1 (0, 1) --0--> S0\n  S1 (0, 1) --1--> S1")

ARROW_PAYLOAD = {
    "kind": "fsm", "quote": ARROW_QUOTE,
    "states": ["S0", "S1"], "reset_state": "S0", "moore": True,
    "inputs": ["in"],
    "transitions": [
        {"from": "S0", "when": {"in": 0}, "to": "S0"},
        {"from": "S0", "when": {"in": 1}, "to": "S1"},
        {"from": "S1", "when": {"in": 0}, "to": "S0"},
        {"from": "S1", "when": {"in": 1}, "to": "S1"},
    ],
    "state_input": "state", "state_codes": {"S0": 1, "S1": 2},
    "output_bits": {"next_state": [1, 0], "out1": 0, "out2": 0},
}


def test_a_tuple_output_is_read_instead_of_being_taken_as_a_lane():
    ports = interface.parse(ARROW_PROMPT)
    machine, problems = fsm.parse(dict(ARROW_PAYLOAD), ports, ARROW_PROMPT)

    assert machine is not None, problems
    assert "out1" not in machine.output_bits and "out2" not in machine.output_bits
    assert machine.outputs["S0"] == {"out1": 0, "out2": 0}
    assert machine.outputs["S1"] == {"out1": 0, "out2": 1}
    equations = fsm.logic_equations(machine, ports)
    assert equations["out1"] == "1'b0"
    assert equations["out2"] == "state[1]"


# --- outputs printed as name=value, empty parentheses meaning zero ------------

LABEL_PROMPT = """ - input  d
 - input  state (3 bits)
 - output next_state (3 bits)
 - output flag

The module should implement the following Moore state machine:

state   (output)      --input--> next state
-------------------------------------------
  S     ()            --d=0--> S
  S     ()            --d=1--> A
  A     (flag=1)      --d=0--> A
  A     (flag=1)      --d=1--> B
  B     ()            --d=0--> B
  B     ()            --d=1--> S

Unless otherwise stated in the diagram, assume outputs are 0.
"""

LABEL_QUOTE = ("state   (output)      --input--> next state\n"
               "-------------------------------------------\n"
               "  S     ()            --d=0--> S\n"
               "  S     ()            --d=1--> A\n"
               "  A     (flag=1)      --d=0--> A\n"
               "  A     (flag=1)      --d=1--> B\n"
               "  B     ()            --d=0--> B\n"
               "  B     ()            --d=1--> S")

LABEL_PAYLOAD = {
    "kind": "fsm", "quote": LABEL_QUOTE,
    "states": ["S", "A", "B"], "reset_state": "S", "moore": True,
    "inputs": ["d"],
    "transitions": [
        {"from": "S", "when": {"d": 0}, "to": "S"},
        {"from": "S", "when": {"d": 1}, "to": "A"},
        {"from": "A", "when": {"d": 0}, "to": "A"},
        {"from": "A", "when": {"d": 1}, "to": "B"},
        {"from": "B", "when": {"d": 0}, "to": "B"},
        {"from": "B", "when": {"d": 1}, "to": "S"},
    ],
    "state_input": "state", "state_codes": {"S": 1, "A": 2, "B": 4},
    "output_bits": {"next_state": [2, 1, 0], "flag": 1},
}


def test_a_name_value_output_is_not_taken_as_a_lane():
    """150: `flag` was handed over as lane 1 of the next state, so the output
    equation became the next-state equation for A instead of A's own output."""
    ports = interface.parse(LABEL_PROMPT)
    machine, problems = fsm.parse(dict(LABEL_PAYLOAD), ports, LABEL_PROMPT)

    assert machine is not None, problems
    assert "flag" not in machine.output_bits
    assert machine.outputs["S"] == {"flag": 0}
    assert machine.outputs["A"] == {"flag": 1}
    assert machine.outputs["B"] == {"flag": 0}
    equations = fsm.logic_equations(machine, ports)
    assert equations["flag"] == "state[1]"
