"""What the problem builds, and what wording it makes easy to get wrong.

Ported from `main`'s `design_guidance`. The assertions below are measured
failure modes, not invented cases: each prompt is a real problem from
tasks_veval whose RTL came out the wrong shape.

The design of this module answers one observation: 21 problems name more than
one concept (a mux *and* a flip-flop, an FSM *and* a Moore/Mealy choice), and
those problems are worse than the corpus average — 67% L3 against 83%. A single
`operation` label can only keep one of the names, so every match contributes its
own note instead.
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

# Prob104_mt2015_muxdff — names two blocks at once, which is the case a single
# label loses.
MUXDFF = """ - input clk
 - input w
 - input r
 - input sel
 - output q

Implement a multiplexer feeding a D flip-flop.
"""

# Prob094_gatesv
GATESV = """ - input  in (4 bits)
 - output out_and
 - output out_or
 - output out_xor

The module should implement a combinational circuit with four inputs, in[3:0].
  (1) out_and : output of a 4-input AND gate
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
portion, but not the state flip-flops.
"""

# Prob143_fsm_onehot — an FSM that also pins the reset style and the polarity.
FSM_ONEHOT = """ - input clk
 - input areset
 - input in
 - output out

The module should implement the Moore state machine shown below. Reset is an
asynchronous active-low reset to state A.
"""

# Prob125_kmap3 — "d is don't-care".
DONT_CARE = """ - input a
 - input b
 - output out

Implement the Karnaugh map below. d is don't-care, which means you may choose to
output whatever value is convenient.
"""


def _shape(prompt):
    return contract.classify(prompt, interface.parse(prompt))


def test_a_multiplexer_is_described_as_selecting_one_input():
    shape = _shape(MUX)
    assert "multiplexer" in shape.blocks
    assert shape.design_type == "combinational"
    text = "\n".join(contract.guidance(shape))
    assert "selects one of several inputs" in text


def test_a_combinational_problem_is_stated_to_have_no_stored_state():
    shape = _shape(GATESV)
    assert shape.design_type == "combinational"
    assert any("no clock and no stored state" in line
               for line in contract.guidance(shape))


def test_a_shift_register_is_described_as_moving_bits():
    shape = _shape(SHIFT18)
    assert "shift_datapath" in shape.blocks
    text = "\n".join(contract.guidance(shape))
    assert "moves the stored bits along" in text


def test_two_named_blocks_both_get_a_note():
    """104 is a mux *and* a flip-flop; a single label would drop one of them.

    This is the whole point of keeping `blocks` a list: under one `operation`,
    `sequential_register` outranks `multiplexer` and the mux half disappears.
    """
    shape = _shape(MUXDFF)
    assert set(shape.blocks) == {"multiplexer", "sequential_register"}
    text = "\n".join(contract.guidance(shape))
    assert "multiplexer" in text and "flip-flop" in text


def test_a_pitfall_is_reported_alongside_the_block():
    """143 is a state machine *and* a way to get the wording wrong."""
    shape = _shape(FSM_ONEHOT)
    assert "finite_state_machine" in shape.blocks
    assert {"moore_mealy", "active_low"} <= set(shape.pitfalls)
    text = "\n".join(contract.guidance(shape))
    assert "Moore vs Mealy" in text
    assert "active-low" in text


def test_no_note_gives_an_instruction():
    """Every note states a fact; none of them tells the model what to write.

    The first version carried lines like "cover every selector value and give
    the selection one complete default". `mux256to1v` read that as an
    instruction and answered `assign out = '0;`, a default value on every row.
    A definition cannot be acted on that way, so this test pins the style:
    no imperative verbs, no "use", "make", "give", "do not".
    """
    banned = ("use ", "make ", "give ", "do not ", "ensure ", "keep ",
              "separate ", "cover every", "work out ", "size the", "check ")
    for prompt in (MUX, MUXDFF, GATESV, SHIFT18, FSM_ONEHOT, DONT_CARE):
        shape = _shape(prompt)
        for line in contract.guidance(shape):
            body = line.split("—", 1)[-1].lower()
            for phrase in banned:
                assert phrase not in body, (prompt[:20], phrase, line[:80])


def test_a_stated_reset_style_gets_no_note():
    """143 says "asynchronous active-low", so the style note would repeat it.

    Measured: keying that note on the words alone fires on 36 of 156 problems,
    a quarter of the set, and the problems say the style in plain English.
    """
    stated = _shape(FSM_ONEHOT)
    assert "reset_style" not in stated.pitfalls

    unstated = _shape(""" - input clk
 - input reset
 - output q

A counter with a reset input.
""")
    assert "reset_style" in unstated.pitfalls


def test_plain_active_high_gets_no_polarity_note():
    """"active high synchronous" appears on 35 problems and needs no lecture."""
    shape = _shape(""" - input clk
 - input reset
 - output [3:0] q

The reset input is active high synchronous, and should reset the counter to 0.
""")
    assert "active_low" not in shape.pitfalls


def test_functional_and_pitfall_notes_are_separated():
    """Two different questions, two different headings."""
    lines = contract.guidance(_shape(FSM_ONEHOT))
    blocks_at = lines.index("The blocks this problem names:")
    pitfalls_at = lines.index("What this problem's wording leaves open:")
    assert blocks_at < pitfalls_at


def test_next_state_only_outranks_the_clock_port():
    """134 declares a clock and still wants no storage."""
    ports = interface.parse(NEXT_STATE_ONLY)
    assert any(port.name == "clk" for port in ports)      # the trap
    shape = contract.classify(NEXT_STATE_ONLY, ports)
    assert shape.next_state_only is True
    assert shape.design_type == "combinational"
    text = "\n".join(contract.guidance(shape))
    assert "current state is an input" in text
    assert "clocked circuit" not in text


def test_a_dont_care_problem_is_described_as_free():
    shape = _shape(DONT_CARE)
    assert "dont_care" in shape.pitfalls
    text = "\n".join(contract.guidance(shape))
    assert "leaves free to be anything" in text


def test_a_common_but_solved_concept_adds_nothing():
    """`load`/`enable` fire on 15 problems and only 20% of those fail.

    A note there would appear on most sequential problems and buy nothing, so
    neither table has an entry for it.
    """
    shape = _shape(SHIFT18)
    assert "load_hold_enable" not in shape.blocks
    assert "load_hold_enable" not in shape.pitfalls


def test_guidance_is_stable_and_deduplicated():
    shape = _shape(FSM_ONEHOT)
    lines = contract.guidance(shape)
    assert len(lines) == len(set(lines))
    assert contract.guidance(shape) == lines


def test_the_problem_text_is_never_rewritten():
    """Only prose is appended: the prompt keeps every original word in place."""
    written = contract.augment(MUX, MUX, interface.parse(MUX))
    assert written.startswith(MUX.rstrip())
    assert "[Design notes for this kind of circuit]" in written
    assert "2-to-1 multiplexer" in written
    assert written.index("2-to-1 multiplexer") < written.index("[Design notes")


def test_the_tables_only_hold_measured_concepts():
    """Every entry earned its place by firing on >=4 problems with >=30% failing."""
    assert set(contract.FUNCTIONAL) == {
        "multiplexer", "sequential_register", "counter", "shift_datapath",
        "arithmetic_datapath", "encoding_decoding", "finite_state_machine",
    }
    assert set(contract.PITFALL) == {
        "moore_mealy", "reset_style", "active_low", "dont_care",
    }
    # Every table entry needs a pattern to raise it, or it can never fire.
    for name in contract.FUNCTIONAL:
        assert name in contract.FUNCTIONAL_PATTERNS
    for name in contract.PITFALL:
        assert name in contract.PITFALL_PATTERNS
