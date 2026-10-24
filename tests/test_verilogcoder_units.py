"""Tests for the unit expert: slots, refusals, and a bench that catches mutants.

The iverilog cases are skipped when no simulator is on the machine, but when one
is present they are the real check: the generated circuit must pass its own
property bench, and a mutated circuit must not.
"""
import shutil
import subprocess

import pytest

from verilogcoder import interface, units

IVERILOG = next((path for path in ("iverilog",
                                   "D:/work_office/tools/iverilog/bin/iverilog")
                 if shutil.which(path)), "")
VVP = next((path for path in ("vvp", "D:/work_office/tools/iverilog/bin/vvp.exe")
            if shutil.which(path)), "")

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


def timer_unit():
    ports = interface.parse(TIMER)
    payload = {"kind": "unit", "template": "counter",
               "roles": {"clock": "clk", "load": "load", "data_in": "data",
                         "flag": "tc"},
               "slots": {"min": 0, "max": 999, "wrap_to": 0, "at_end": "stop",
                         "direction": "down", "reset_kind": "none",
                         "reset_value": 0},
               "quote": "The timer counts down from the loaded value, which is "
                        "at most 999"}
    return units.parse(payload, ports, TIMER)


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


def _run(module: str, bench: str, tmp_path) -> str:
    if not IVERILOG or not VVP:
        pytest.skip("no iverilog on this machine")
    (tmp_path / "dut.v").write_text(module, encoding="utf-8", newline="\n")
    (tmp_path / "tb.sv").write_text(bench, encoding="utf-8", newline="\n")
    build = subprocess.run([IVERILOG, "-g2012", "-o", str(tmp_path / "a.sim"),
                            str(tmp_path / "dut.v"), str(tmp_path / "tb.sv")],
                           capture_output=True, text=True)
    assert build.returncode == 0, build.stderr[-800:]
    out = subprocess.run([VVP, str(tmp_path / "a.sim")], capture_output=True,
                         text=True, timeout=60)
    return out.stdout


@pytest.mark.parametrize("case", ["timer", "stage"])
def test_the_generated_circuit_passes_its_own_bench(case, tmp_path):
    unit, problems = timer_unit() if case == "timer" else stage_unit()
    assert problems == [] and unit is not None
    ports = interface.parse(TIMER if case == "timer" else STAGE)
    assert "TEST PASSED" in _run(units.module(unit, ports),
                                 units.bench(unit, ports), tmp_path)


def test_a_counter_that_counts_the_wrong_way_is_caught(tmp_path):
    unit, _ = timer_unit()
    ports = interface.parse(TIMER)
    module = units.module(unit, ports)
    wrong = module.replace("q <= (q == 0) ? q : q - 1'b1;",
                           "q <= (q == 999) ? q : q + 1'b1;")
    assert wrong != module
    assert "MISMATCH" in _run(wrong, units.bench(unit, ports), tmp_path)


def test_a_register_that_ignores_its_enable_is_caught(tmp_path):
    unit, _ = stage_unit()
    ports = interface.parse(STAGE)
    module = units.module(unit, ports)
    wrong = module.replace("    else if (E) q <= w;\n", "")
    assert wrong != module
    assert "MISMATCH" in _run(wrong, units.bench(unit, ports), tmp_path)


def test_the_prompt_can_be_formatted():
    """A literal { in a prompt is a KeyError at run time, not at import."""
    assert "Templates" in units.PROMPT.format(spec="SPEC")


def test_the_loop_fills_slots_instead_of_asking_for_rtl(monkeypatch, tmp_path):
    """A clocked prose problem: the template writes the circuit, not the model."""
    from verilogcoder import extract, loop, planner, simulate, toolchoice
    from verilogcoder.task import Budget, TaskState

    unit, _ = stage_unit()
    ports = interface.parse(STAGE)
    monkeypatch.setattr(toolchoice, "choose", lambda *a, **k: (
        toolchoice.Choice(tool="none", why="stub"), "stub"))
    monkeypatch.setattr(extract, "units", lambda *a, **k: (unit, "1 template"))
    monkeypatch.setattr(planner, "make_plan", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("a templated unit needs no plan")))
    monkeypatch.setattr(planner, "write_module", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the model must not write RTL for a templated unit")))
    monkeypatch.setattr(extract, "invariants", lambda *a, **k: (None, "unused here"))
    monkeypatch.setattr(simulate, "run", lambda *a, **k: simulate.SimResult(kind="passed"))

    task = TaskState(task_id="t", prompt=STAGE)
    result = loop.solve(task, object(), Budget(total_seconds=300), tmp_path, max_debug=0)

    assert result.passed is True
    assert "assign Q = q;" in result.module
    names = [stage.name for stage in task.attempts]
    assert "unit_synth" in names and "testbench_table" in names
    assert "plan" not in names and "complete" not in names


def test_a_state_machine_is_not_sent_to_the_unit_expert():
    from verilogcoder import loop

    prompt = " - input clk\n - input a\n - output q\n\nA state machine that ...\n"
    ports = interface.parse(prompt)
    assert not loop._unit_hint(prompt, ports)
    assert loop._unit_hint(STAGE, interface.parse(STAGE))
