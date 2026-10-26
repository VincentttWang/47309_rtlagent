"""What shape of circuit the problem asks for, and what that shape gets wrong.

Ported from `main`'s `design_guidance`. The assertions below are the measured
failure modes, not invented cases: each constant is a real problem prompt from
tasks_veval whose RTL came out the wrong shape.
"""
from __future__ import annotations

from verilogcoder import contract, interface

# Prob022_mux2to1
MUX = """I would like you to implement a module named TopModule with the following
interface. All input and output ports are one bit unless otherwise specified.

 - input  a
 - input  b
 - input  sel
 - output out

The module should implement a one-bit wide, 2-to-1 multiplexer. When
sel=0, choose a. When sel=1, choose b.
"""

# Prob094_gatesv — three 4-input reductions over one vector.
GATESV = """ - input  in (4 bits)
 - output out_and
 - output out_or
 - output out_xor

The module should implement a combinational circuit with four inputs, in[3:0].
  (1) out_and : output of a 4-input AND gate
  (2) out_or  : output of a 4-input OR  gate
  (3) out_xor : output of a 4-input XOR gate
"""

# Prob115_shift18 — the backbone delivered `assign q = '0;` for this one.
SHIFT18 = """ - input clk
 - input load
 - input ena
 - input [1:0] amount
 - input [63:0] data
 - output [63:0] q

The module implements a 64-bit shift register: load loads data, ena shifts by amount.
"""

# Prob134_2014_q3c — "just the next-state logic", answered with a state register.
NEXT_STATE_ONLY = """ - input clk
 - input x
 - input [2:0] y
 - output Y0
 - output z

The module should implement the state machine shown below.

  A (0) --0--> B

The FSM should be implemented using three flip-flops and state codes
y = 000, 001, ... for states A, B, .... Implement just the combinational logic
portion, but not the state flip-flops. The output Y1 is y[1].
"""

# Prob144_conwaylife
CONWAY = """ - input clk
 - input load
 - input [15:0] data
 - output [15:0] q

The module should implement Conway's Game of Life, a two-dimensional cellular
automaton. Each cell's next state is decided by its eight neighbours.
"""


def test_a_multiplexer_is_named_and_gets_a_selector_default():
    ports = interface.parse(MUX)
    shape = contract.classify(MUX, ports)
    assert shape.operation == "multiplexer"
    assert shape.design_type == "combinational"
    lines = contract.guidance(shape)
    assert any("default" in line and "selector" in line for line in lines)


def test_a_combinational_problem_is_told_not_to_add_a_clock():
    """094 shipped index-shifted logic, but the shape warning is what generalises."""
    shape = contract.classify(GATESV, interface.parse(GATESV))
    assert shape.design_type == "combinational"
    assert shape.operation == "logic_reduction"
    assert any("purely combinational" in line for line in contract.guidance(shape))


def test_a_shift_register_is_told_about_load_hold_priority():
    """115 gave up and delivered `assign q = '0;` — priority was the missing part."""
    shape = contract.classify(SHIFT18, interface.parse(SHIFT18))
    assert shape.operation == "shift_datapath"
    assert shape.design_type == "sequential"
    lines = contract.guidance(shape)
    assert any("load, hold" in line and "priority" in line for line in lines)


def test_next_state_only_outranks_the_clock_port():
    """134 declares a clock and still wants no storage.

    Reading the port list alone classifies it as sequential, which is how the
    backbone ended up emitting `case (state)` over a register the problem never
    asked for. The sentence "but not the state flip-flops" is what settles it.
    """
    ports = interface.parse(NEXT_STATE_ONLY)
    assert any(port.name == "clk" for port in ports)      # the trap
    shape = contract.classify(NEXT_STATE_ONLY, ports)
    assert shape.next_state_only is True
    assert shape.design_type == "combinational"
    lines = contract.guidance(shape)
    assert any("arrives on an input port" in line for line in lines)
    assert not any("Drive state from" in line for line in lines)


def test_a_cellular_automaton_is_told_about_the_boundary():
    shape = contract.classify(CONWAY, interface.parse(CONWAY))
    assert shape.operation == "cellular_automaton"
    assert any("boundary" in line for line in contract.guidance(shape))


def test_guidance_is_stable_and_deduplicated():
    shape = contract.classify(NEXT_STATE_ONLY, interface.parse(NEXT_STATE_ONLY))
    lines = contract.guidance(shape)
    assert len(lines) == len(set(lines))
    assert contract.guidance(shape) == lines


def test_the_problem_text_is_never_rewritten():
    """Only prose is appended: the prompt keeps every original word in place."""
    written = contract.augment(MUX, MUX, interface.parse(MUX))
    assert written.startswith(MUX.rstrip())
    assert "[Design notes for this kind of circuit]" in written
    assert "2-to-1 multiplexer" in written          # the original sentence survives
    # The notes come after the problem, never interleaved with it.
    assert written.index("2-to-1 multiplexer") < written.index("[Design notes")


def test_a_problem_with_no_operation_still_gets_the_shape_warning():
    """`general_logic` has no branch of its own, but combinational advice applies.

    This is the 71-problems-with-no-oracle case: nothing in the text names a
    family, so the only thing worth saying is "do not invent a clock".
    """
    prompt = " - input  a\n - output b\n\nDo whatever the diagram shows.\n"
    shape = contract.classify(prompt, interface.parse(prompt))
    assert shape.operation == "general_logic"
    assert contract.guidance(shape)                      # still says something
    assert contract.augment("x", prompt, interface.parse(prompt)) != "x"


def test_the_family_whitelist_matches_what_is_measured_to_lose():
    """Only the families this corpus actually loses get a guidance branch."""
    assert contract.GUIDED == {
        "finite_state_machine", "protocol", "shift_datapath", "cellular_automaton",
        "counter", "multiplexer", "storage_element", "general_logic",
    }
