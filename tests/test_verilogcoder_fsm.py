"""State-machine path: table checks, synthesis, sequential bench."""
from __future__ import annotations

import pytest

from verilogcoder import fsm, interface

PORTS = (interface.Port("input", "clk", 1), interface.Port("input", "reset", 1),
         interface.Port("input", "w", 1), interface.Port("output", "z", 1))

PROMPT = """I would like you to implement a module named TopModule with the following
interface.

 - input  clk
 - input  reset
 - input  w
 - output z

The module should implement the state machine shown below:

  A (0) --0--> A
  A (0) --1--> B
  B (1) --0--> A
  B (1) --1--> B

Reset resets into state A and is synchronous active-high.
"""

QUOTE = """  A (0) --0--> A
  A (0) --1--> B
  B (1) --0--> A
  B (1) --1--> B"""


def machine(**overrides):
    payload = {
        "kind": "fsm", "quote": QUOTE,
        "states": ["A", "B"], "reset_state": "A",
        "reset_style": "sync", "reset_level": "high", "moore": True,
        "clock_port": "clk", "reset_port": "reset",
        "inputs": ["w"],
        "transitions": [
            {"from": "A", "when": {"w": 0}, "to": "A"},
            {"from": "A", "when": {"w": 1}, "to": "B"},
            {"from": "B", "when": {"w": 0}, "to": "A"},
            {"from": "B", "when": {"w": 1}, "to": "B"},
        ],
        "state_outputs": {"A": {"z": 0}, "B": {"z": 1}},
    }
    payload.update(overrides)
    return payload


def test_a_complete_table_is_accepted():
    spec, problems = fsm.parse(machine(), PORTS, PROMPT)
    assert problems == [] and spec is not None
    assert spec.summary().startswith("2 states, 4 edges, sync reset")


def test_a_missing_edge_is_refused():
    payload = machine()
    payload["transitions"] = [edge for edge in payload["transitions"]
                              if not (edge["from"] == "B" and edge["when"]["w"] == 1)]
    spec, problems = fsm.parse(payload, PORTS, PROMPT)
    assert spec is None and any("does not define every input combination" in item
                                for item in problems)


def test_an_unstated_reset_style_defaults_to_synchronous():
    spec, problems = fsm.parse(machine(reset_style="unknown", reset_level="unknown",
                                       reset_state="unknown"), PORTS, PROMPT)
    assert problems == [] and spec is not None
    assert (spec.reset_style, spec.reset_level, spec.reset_state) == ("sync", "high", "A")
    assert "synchronous reset" in spec.assumed and "reset state" in spec.assumed


def test_a_mealy_machine_is_refused():
    spec, problems = fsm.parse(machine(moore=False), PORTS, PROMPT)
    assert spec is None and any("Moore" in item for item in problems)


def test_a_prose_only_quote_is_refused():
    spec, problems = fsm.parse(machine(quote="A state machine with two states."),
                               PORTS, PROMPT)
    assert spec is None and any("diagram" in item for item in problems)


def test_synthesis_uses_the_reset_style_and_every_state():
    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    text = fsm.module(spec, PORTS)
    assert "module TopModule(input logic clk, input logic reset, input logic w, output logic z);" in text
    assert "always_ff @(posedge clk)" in text          # synchronous reset
    assert "if (reset) state <= S_A;" in text
    assert "S_B: begin" in text and "case (state)" in text


def test_an_async_reset_uses_the_edge_sensitivity():
    spec, _ = fsm.parse(machine(reset_style="async"), PORTS, PROMPT)
    text = fsm.module(spec, PORTS)
    assert "always_ff @(posedge clk or posedge reset)" in text


def test_the_bench_clocks_and_checks_the_delayed_output():
    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    bench = fsm.bench(spec, PORTS, cycles=20)
    assert "always #5 clk = ~clk;" in bench
    assert bench.count("@(posedge clk)") >= 20
    assert bench.count("MISMATCH") == 20
    assert "TEST PASSED" in bench


def test_the_loop_takes_the_state_machine_path(monkeypatch, tmp_path):
    from verilogcoder import entities as entity_stage
    from verilogcoder import extract, loop, planner, simulate
    from verilogcoder.task import Budget, TaskState

    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    monkeypatch.setattr(extract, "invariants", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(extract, "fsm", lambda *a, **k: (spec, "2 states"))
    from verilogcoder.client import Answer
    monkeypatch.setattr(extract, "verify", lambda *a, **k: (True, "agrees", None, 1.0))
    monkeypatch.setattr(extract, "handoff", lambda *a, **k: Answer(text="", ok=False))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: ([], 0.0, "0 subtasks"))
    monkeypatch.setattr(entity_stage, "extract", lambda *a, **k: (
        {"signals": [], "state_transitions": "", "examples": ""}, 0.0))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the model must not write RTL for a checked table")))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))
    monkeypatch.setattr(simulate, "elaborate", lambda *a, **k: (True, ""))

    task = TaskState(task_id="t", prompt=PROMPT)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert result.passed is True
    assert "always_ff" in result.module
    names = [stage.name for stage in task.attempts]
    assert "fsm_spec" in names and "fsm_synth" in names and "testbench_table" in names
    assert "complete" not in names


def test_a_graph_shaped_reply_is_accepted():
    """The model answers a diagram with nodes/edges and a label, not our schema."""
    payload = {"quote": QUOTE,
               "nodes": [{"name": "A", "output": {"z": 0}},
                         {"name": "B", "output": {"z": 1}}],
               "edges": [{"from": "A", "to": "A", "label": "0"},
                         {"from": "A", "to": "B", "label": "1"},
                         {"from": "B", "to": "A", "label": "0"},
                         {"from": "B", "to": "B", "label": "1"}],
               "clock": "clk", "reset": "reset", "reset_state": "A",
               "reset_style": "sync", "reset_level": "high"}
    spec, problems = fsm.parse(payload, PORTS, PROMPT)
    assert problems == [] and spec is not None
    assert spec.transitions[("A", (1,))] == "B"
    assert spec.outputs["B"] == {"z": 1}


def test_condition_strings_are_parsed():
    payload = {"kind": "fsm", "quote": QUOTE, "states": ["A", "B"],
               "transitions": [
                   {"from": "A", "to": "A", "condition": "w==0"},
                   {"from": "A", "to": "B", "condition": "w==1"},
                   {"from": "B", "to": "A", "condition": "w==0"},
                   {"from": "B", "to": "B", "condition": "w==1"}],
               "state_outputs": {"A": {"z": 0}, "B": {"z": 1}},
               "clock_port": "clk", "reset_port": "reset", "reset_state": "A",
               "reset_style": "sync", "reset_level": "high"}
    spec, problems = fsm.parse(payload, PORTS, PROMPT)
    assert problems == [] and spec.transitions[("B", (1,))] == "B"


def test_a_missing_state_input_is_inferred_from_the_spare_port():
    ports = (interface.Port("input", "y", 6), interface.Port("input", "w", 1),
             interface.Port("output", "Y1", 1), interface.Port("output", "Y3", 1))
    payload = {"kind": "fsm", "quote": QUOTE,
               "states": ["A", "B"], "inputs": ["w"], "moore": True,
               "transitions": [
                   {"from": "A", "to": "A", "when": {"w": 0}},
                   {"from": "A", "to": "B", "when": {"w": 1}},
                   {"from": "B", "to": "A", "when": {"w": 0}},
                   {"from": "B", "to": "B", "when": {"w": 1}}],
               "state_codes": {"A": 1, "B": 2},
               "output_bits": {"Y1": 1, "Y3": 3}}
    spec, problems = fsm.parse(payload, ports, PROMPT)
    assert problems == [] and spec.state_input == "y"


def test_a_diagram_wrapper_is_unwrapped():
    payload = {"diagram": {"nodes": ["A", "B"],
                           "edges": [{"from": "A", "to": "A", "label": "0"},
                                     {"from": "A", "to": "B", "label": "1"},
                                     {"from": "B", "to": "A", "label": "0"},
                                     {"from": "B", "to": "B", "label": "1"}],
                           "state_outputs": {"A": {"z": 0}, "B": {"z": 1}}},
               "quote": QUOTE, "reset_state": "A",
               "clock": "clk", "reset": "reset",
               "reset_style": "sync", "reset_level": "high"}
    spec, problems = fsm.parse(payload, PORTS, PROMPT)
    assert problems == [] and spec is not None


def test_the_clocked_shape_becomes_equations_too():
    """state/w -> next bit and output, not a case table."""
    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    equations = fsm.equations(spec, PORTS)
    assert set(equations) == {"next[0]", "z"}
    assert equations["next[0]"] == "w"          # next state follows the input
    assert equations["z"] == "state[0]"         # output is 1 exactly in state B


def test_notes_carry_the_reset_and_the_encoding():
    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    text = fsm.notes(spec, PORTS)
    assert "A=0" in text and "synchronous" in text and "active-high" in text


def test_a_claim_is_only_acted_on_when_it_reproduces():
    from verilogcoder import loop

    spec, _ = fsm.parse(machine(), PORTS, PROMPT)
    equations = fsm.equations(spec, PORTS)       # next[0] = w, z = state[0]
    faithful = {"signal": "z", "state": "B", "inputs": {}, "got": 1}
    invented = {"signal": "z", "state": "B", "inputs": {}, "got": 0}
    assert loop._reproduces(faithful, equations, spec) is True
    assert loop._reproduces(invented, equations, spec) is False


def test_evaluate_reads_state_bits_and_inputs():
    assert fsm.evaluate("state[0] & ~w", 1, {"w": 0}, 8) == 1
    assert fsm.evaluate("state[0] & ~w", 1, {"w": 1}, 8) == 0


def test_the_structural_bench_only_checks_for_x():
    from verilogcoder import structbench

    comb = structbench.build((interface.Port("input", "a", 1),
                              interface.Port("input", "b", 1),
                              interface.Port("output", "out", 1)))
    assert comb.count("=== 1'bx") == 4          # one per input combination
    assert "TEST PASSED" in comb

    seq = structbench.build(PORTS)
    assert "always #5 clk = ~clk;" in seq
    assert "reset = 1;" in seq and "reset = 0;" in seq
    assert seq.count("=== 1'bx") == 16


def test_string_edges_are_refused_instead_of_crashing():
    """143 answered transitions as ["A -> B", ...]; parse used to raise."""
    payload = machine()
    payload["transitions"] = ["A -> B", "B -> A"]
    spec, problems = fsm.parse(payload, PORTS, PROMPT)
    assert spec is None and any("not an object" in item for item in problems)
