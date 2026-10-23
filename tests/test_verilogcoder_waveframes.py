"""Waveform path: frames become a state machine, not a hard-coded sequence."""
from __future__ import annotations

from verilogcoder import interface, waveframes

PORTS = (interface.Port("input", "clk", 1), interface.Port("input", "a", 1),
         interface.Port("output", "q", 1))

TIME = list(range(0, 60, 5))
CLK = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
A = [0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
Q = ["x", "x", "x", 1, 1, 1, 1, 1, 1, 0, 0, 0]

PROMPT = """ - input  clk
 - input  a
 - output q

Read the simulation waveforms.

  time  clk a   q
  0ns   0   x   x
  5ns   1   0   x
  10ns  0   0   x
  15ns  1   0   1
  20ns  0   0   1
  25ns  1   0   1
  30ns  0   0   1
  35ns  1   1   1
  40ns  0   1   1
  45ns  1   1   0
  50ns  0   1   0
  55ns  1   1   0
"""

QUOTE = """  0ns   0   x   x
  5ns   1   0   x
  10ns  0   0   x
  15ns  1   0   1
  20ns  0   0   1
  25ns  1   0   1
  30ns  0   0   1
  35ns  1   1   1
  40ns  0   1   1
  45ns  1   1   0
  50ns  0   1   0
  55ns  1   1   0"""


def payload(**overrides):
    data = {"kind": "waveform", "quote": QUOTE, "time": TIME, "clock": "clk",
            "clk": CLK, "a": A, "q": Q}
    data.update(overrides)
    return data


def test_frames_are_read_and_validated():
    frames, problems = waveframes.parse(payload(), PORTS, PROMPT)
    assert problems == [] and frames is not None
    assert frames.step == 5 and len(frames.rising()) == 6


def test_a_ragged_time_step_is_refused():
    frames, problems = waveframes.parse(payload(time=[0, 5, 10, 20] + TIME[4:]), PORTS, PROMPT)
    assert frames is None


def test_the_trace_becomes_two_states_and_an_equation():
    frames, _ = waveframes.parse(payload(), PORTS, PROMPT)
    machine, problems = waveframes.derive(frames, PORTS)
    assert problems == [] and machine is not None
    assert len(machine.states) == 2 and machine.missing == 1
    table = waveframes.equations(machine, PORTS)
    assert table["q"] == "state[0]"
    assert table["next[0]"] == "state[0] & ~a"       # hold while a=0, drop on a=1


def test_the_module_and_the_bench_follow_the_trace():
    frames, _ = waveframes.parse(payload(), PORTS, PROMPT)
    machine, _ = waveframes.derive(frames, PORTS)
    text = waveframes.module(machine, PORTS)
    assert "always_ff @(posedge clk) state <= next;" in text
    assert "assign q = state[0];" in text
    bench = waveframes.bench(machine, frames, PORTS)
    assert bench.count("MISMATCH") == 5             # rows with a known output
    assert "@(posedge clk)" in bench


def test_conflicting_successors_are_refused():
    # q flips between two values for the same (q=1, a=0) pair: the output does
    # not hold the state.
    frames, _ = waveframes.parse(payload(q=["x", "x", "x", 1, 1, 1, 1, 0, 0, 1, 1, 1]),
                                 PORTS, PROMPT)
    machine, problems = waveframes.derive(frames, PORTS)
    assert machine is None and any("go different ways" in item for item in problems)
