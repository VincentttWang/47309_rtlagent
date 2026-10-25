"""Tests for the router: a decision is only as good as the text it carries."""
from verilogcoder import router


KARNaugh = """ - input  a
 - output out

Karnaugh map, with x for don't-care:

       ab
  cd   00 01 11 10
   00 | 1| 1| 0| 1|
   01 | 0| 1| 1| 0|
"""

WAVE = """ - input  clk
 - output q

  time  clk  q
  0ns   0    0
  5ns   1    0
"""

DIAGRAM = """ - input  clk
 - input  a
 - output q

State diagram:
   A --a=0--> A
   A --a=1--> B
"""

TABLE = """ - input  state (2 bits)
 - output next_state (2 bits)

  Present state | Next state in=0 | Next state in=1
"""

PROSE = """ - input  clk
 - input  a
 - output q

The module should implement a D flip-flop with a synchronous reset.
"""

PROTOCOL_TRACE = """ - input  clk
 - input  in
 - output out

Rule 90 is a cellular automaton. A trace:

  time  a  b  c  q
  0ns   1  0  0  1
"""


def test_a_karnaugh_map_is_the_cue():
    route = router.decide(KARNaugh)
    assert route.kind == "kmap" and route.verified
    assert "Karnaugh" in route.evidence
    assert route.source == "cue"


def test_a_time_column_is_the_cue():
    route = router.decide(WAVE)
    assert route.kind == "waveform" and "time" in route.evidence.lower()


def test_a_drawn_state_diagram_is_the_cue():
    assert router.decide(DIAGRAM).kind == "fsm"


def test_a_state_table_header_is_the_cue():
    route = router.decide(TABLE)
    assert route.kind == "fsm" and "Present state" in route.evidence


def test_prose_has_no_route_and_is_not_verified():
    route = router.decide(PROSE)
    assert route.kind == "prose" and not route.verified


def test_a_trace_that_illustrates_a_rule_is_not_the_spec():
    """108 and 124 print a time table; the rule is the spec, not the table."""
    route = router.decide(PROTOCOL_TRACE)
    assert route.kind == "prose" and not route.verified


def test_a_model_answer_without_a_quoted_line_is_not_a_route():
    assert router.from_model("fsm", "", "no quote").kind == "prose"
    assert router.from_model("nonsense", "A --> B").kind == "prose"
    good = router.from_model("fsm", "A --a=0--> A", "quoted")
    assert good.kind == "fsm" and good.verified and good.source == "model"


TRUTH_TABLE = """ - input  x3
 - input  x2
 - input  x1
 - output f

The module should implement a combinational circuit for the following
truth table:

  x3 | x2 | x1 | f
  0  | 0  | 0  | 0
  0  | 0  | 1  | 0
  0  | 1  | 0  | 1
"""


def test_a_truth_table_with_port_names_as_its_header_is_a_cue():
    """069 prints one; the karnaugh and state-table cues both miss it."""
    route = router.decide(TRUTH_TABLE)
    assert route.kind == "truthtable" and route.verified
    assert "x3 | x2 | x1 | f" == route.evidence


def test_a_table_whose_header_is_not_port_names_is_not_a_cue():
    """A Karnaugh axis, or a table in prose, must not be read as data."""
    route = router.decide(""" - input  a
 - output b

  year | price | count
  1990 |    12 |     3
""")
    assert route.kind == "prose" and not route.verified


def test_a_sentence_starting_with_timer_is_not_a_time_column():
    """156 opens with "timer delay, referred to as delay[3:0]" and the prefix
    test read it as a waveform header, spending an extraction call on prose."""
    timer = """ - input clk
 - input load
 - input [3:0] delay
 - output delay_done

timer delay, referred to as delay[3:0]. After that, the state machine waits.
"""
    assert router.decide(timer).kind != "waveform"


def test_a_real_time_header_still_routes_to_waveform():
    wave = """ - input a
 - input b
 - output q

time  a  b  q
0     0  0  0
10    0  1  1
20    1  0  1
"""
    decision = router.decide(wave)
    assert decision.kind == "waveform"
    assert decision.evidence.strip() == "time  a  b  q"


def test_a_bare_time_word_is_not_a_header():
    """A header names at least two signals; "time" on its own is prose."""
    prose = """ - input a
 - output q

time is not important here, the circuit settles within one cycle.
"""
    assert router.decide(prose).kind != "waveform"
