"""Tests for the unit expert: which unit a problem is, and what the fill refuses.

The template stopped emitting RTL — 031 came out as ``logic q`` beside
``output logic q`` plus ``assign q = q``, and the edge template has no "both
edges" value for 045 to fill — so nothing here builds a circuit any more. What a
fill still produces is the property bench and the sentences that name each port;
the sentences are checked here, the bench is simulated against a real module once
one is written.
"""
from verilogcoder import interface, units

TIMER = """ - input  clk
 - input  load
 - input  data (10 bits)
 - output tc

The timer counts down from the loaded value, which is at most 999, and asserts tc
while it sits at 0.
"""

STAGE = """ - input clk
 - input w
 - input R
 - input E
 - input L
 - output Q

R resets the stage to zero, E shifts when high, L loads w. The reset is active
high and synchronous with the clock.
"""

# 066 as printed: the answer that made the alias necessary.
EDGECAP = """ - input  clk
 - input  reset
 - input  in    (32 bits)
 - output out   (32 bits)

The module should examine each bit in the 32-bit input vector, and
capture when the input signal changes from 1 in one clock cycle to 0 the
next. "Capture" means that the output will remain 1 until the register is
reset (active high synchronous reset). Assume all sequential logic is
triggered on the positive edge of the clock.
"""


def stage_unit():
    ports = interface.parse(STAGE)
    payload = {"kind": "unit", "template": "dff",
               "roles": {"clock": "clk", "reset": "R", "enable": "E",
                         "load": "L", "data_in": "w", "data": "Q"},
               "slots": {"reset_kind": "sync", "reset_active": "high",
                         "reset_value": 0},
               "quote": "R resets the stage to zero, E shifts when high, L loads w."}
    return units.parse(payload, ports, STAGE)


def test_a_unit_needs_every_port_explained():
    ports = interface.parse(TIMER)
    payload = {"kind": "unit", "template": "counter",
               "roles": {"clock": "clk", "load": "load", "flag": "tc"},
               "slots": {"max": 999}, "quote": "at most 999"}
    unit, problems = units.parse(payload, ports, TIMER)
    assert unit is None
    assert any("cannot explain" in item for item in problems)


def test_the_model_may_name_the_template_in_kind():
    """The escape ``{"kind": "none"}`` teaches the model to read ``kind`` as the
    type field, so 066 answered ``kind: edge`` and was refused for it."""
    ports = interface.parse(EDGECAP)
    payload = {"kind": "edge",
               "roles": {"clock": "clk", "reset": "reset", "data_in": "in",
                         "data": "out"},
               "slots": {"polarity": "neg", "mode": "capture",
                         "reset_kind": "sync", "reset_active": "high",
                         "reset_value": 0},
               "quote": "capture when the input signal changes from 1 in one "
                        "clock cycle to 0 the next"}
    unit, problems = units.parse(payload, ports, EDGECAP)
    assert unit is not None, problems
    assert unit.template == "edge"


def test_a_template_that_is_not_one_of_the_four_is_refused():
    ports = interface.parse(TIMER)
    payload = {"kind": "lfsr",
               "roles": {"clock": "clk", "data_in": "data", "flag": "tc"},
               "slots": {}, "quote": "at most 999"}
    unit, problems = units.parse(payload, ports, TIMER)
    assert unit is None and any("template must be one of" in item for item in problems)


def test_a_role_pointing_at_the_wrong_direction_is_refused():
    """tc is an output; only an input can be the load port."""
    ports = interface.parse(TIMER)
    payload = {"kind": "unit", "template": "counter",
               "roles": {"clock": "clk", "load": "tc", "data_in": "data",
                         "flag": "tc"},
               "slots": {"max": 999}, "quote": "at most 999"}
    unit, problems = units.parse(payload, ports, TIMER)
    assert unit is None and any("needs a input port" in item for item in problems)


def test_a_number_the_problem_never_states_is_refused():
    ports = interface.parse(TIMER)
    payload = {"kind": "unit", "template": "counter",
               "roles": {"clock": "clk", "load": "load", "data_in": "data",
                         "flag": "tc"},
               "slots": {"max": 512}, "quote": "at most 999"}
    unit, problems = units.parse(payload, ports, TIMER)
    assert unit is None and any("does not appear" in item for item in problems)


def test_a_number_written_in_words_is_accepted():
    """060 says "four D flops"; a slot of 4 is stated, just not in digits."""
    prompt = """ - input  clk
 - input  resetn
 - input  in
 - output out

A shift register with four D flops, active-low synchronous reset.
"""
    ports = interface.parse(prompt)
    payload = {"kind": "unit", "template": "shift",
               "roles": {"clock": "clk", "reset": "resetn", "data_in": "in",
                         "data": "out"},
               "slots": {"stages": 4, "direction": "right", "reset_kind": "sync",
                         "reset_active": "low", "reset_value": 0},
               "quote": "A shift register with four D flops"}
    unit, problems = units.parse(payload, ports, prompt)
    assert problems == [] and unit is not None


def test_a_quote_that_is_not_in_the_problem_is_refused():
    ports = interface.parse(TIMER)
    payload = {"kind": "unit", "template": "counter",
               "roles": {"clock": "clk", "load": "load", "data_in": "data",
                         "flag": "tc"},
               "slots": {"max": 999}, "quote": "it counts up to a thousand"}
    unit, problems = units.parse(payload, ports, TIMER)
    assert unit is None and any("quote" in item for item in problems)


def test_the_prompt_can_be_formatted():
    """A literal { in a prompt is a KeyError at run time, not at import."""
    assert "Templates" in units.PROMPT.format(spec="SPEC")


def test_the_loop_sends_the_unit_notes_to_the_writer(monkeypatch, tmp_path):
    """A clocked prose problem: the fill names the unit, the model writes the RTL.

    The template used to emit the module itself. It no longer does — 031 came out
    with ``logic q`` beside ``output logic q`` and 045 had no "both edges" value
    to fill — so what a successful fill contributes is the bench and a few
    sentences naming each port, and those sentences ride along into the one call
    that writes the circuit.
    """
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.task import Budget, TaskState

    unit, _ = stage_unit()
    written = ("module TopModule(input clk, input w, input R, input E, input L,\n"
               "  output logic Q);\n"
               "  always_ff @(posedge clk) begin\n"
               "    if (R) Q <= 1'b0;\n"
               "    else if (L) Q <= w;\n"
               "    else if (E) Q <= w;\n"
               "  end\n"
               "endmodule\n")
    seen = {}

    def baseline(client, text, *, top="TopModule", timeout=None):
        seen["prompt"] = text
        return written, 0.0

    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(extract, "units", lambda *a, **k: (unit, "1 template"))
    monkeypatch.setattr(planner, "baseline_write", baseline)
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("a filled unit needs no plan")))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("plan-then-write is not the fallback any more")))
    monkeypatch.setattr(extract, "invariants", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))

    task = TaskState(task_id="t", prompt=STAGE)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert result.passed is True
    assert result.module == written
    assert "[What this problem's unit is]" in seen["prompt"]
    assert "Q is the value the block holds" in seen["prompt"]
    names = [stage.name for stage in task.attempts]
    assert "unit_spec" in names and "unit_notes" in names
    assert "testbench_table" in names
    assert "unit_synth" not in names
    assert "plan" not in names and "complete" not in names


def test_a_state_machine_is_not_sent_to_the_unit_expert():
    from verilogcoder import loop

    prompt = " - input clk\n - input a\n - output q\n\nA state machine that ...\n"
    ports = interface.parse(prompt)
    assert not loop._unit_hint(prompt, ports)
    assert loop._unit_hint(STAGE, interface.parse(STAGE))
