"""One assertion per sentence: checkable against any implementation."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from verilogcoder import interface, invariants

# Prob071_always_casez
PROMPT = """ - input  in  (8 bits)
 - output pos (3 bits)

The module should implement a priority encoder for an 8-bit input. Given an
8-bit vector, the output should report the first (least significant) bit in
the vector that is 1. Report zero if the input vector has no bits that are high.
"""

PORTS = interface.parse(PROMPT)


def payload(rules, ambiguities=None):
    return {"kind": "invariants", "quote": "- output pos (3 bits)",
            "rules": rules, "ambiguities": ambiguities or []}


def rule(identifier, check, quote="Report zero if the input vector has no bits that are high."):
    return {"id": identifier, "check": check, "quote": quote,
            "invariant": "priority encoder"}


def test_the_two_sentences_become_two_checkable_rules():
    rules = [rule("r1", {"kind": "implies", "when": "(in != 8'd0)", "then": "in[pos]"}),
             rule("r2", {"kind": "equals", "signal": "pos", "expr": "3'd0"},
                  quote="Report zero if the input vector has no bits that are high.")]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert problems == [] and spec is not None
    assert len(spec.rules) == 2
    assert spec.rules[1].text == "(pos) == (3'd0)"


def test_the_bench_drives_the_whole_space():
    rules = [rule("r1", {"kind": "implies", "when": "(in != 8'd0)", "then": "in[pos]"})]
    spec, _ = invariants.parse(payload(rules), PORTS, PROMPT)
    bench = invariants.build(spec, PORTS)
    assert "k < 256" in bench                     # 8 input bits
    assert "if (!(!((in != 8'd0)) || (in[pos])))" in bench
    assert "TEST PASSED" in bench


def test_an_output_no_rule_mentions_is_refused():
    rules = [rule("r1", {"kind": "implies", "when": "in[0]", "then": "1'b1"})]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert spec is None and any("pos" in item for item in problems)


def test_an_expression_outside_the_alphabet_is_refused():
    rules = [rule("r1", {"kind": "equals", "signal": "pos",
                         "expr": "3'd0; assign pos = 3'd7"})]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert spec is None and any("alphabet" in item for item in problems)


def test_an_unknown_signal_is_refused():
    rules = [rule("r1", {"kind": "equals", "signal": "priority", "expr": "3'd0"})]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert spec is None and any("unknown signals" in item for item in problems)


def test_a_quote_that_is_not_in_the_problem_is_refused():
    rules = [rule("r1", {"kind": "equals", "signal": "pos", "expr": "3'd0"},
                  quote="the output reports the number of ones")]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert spec is None and any("quote" in item for item in problems)


def test_ambiguities_are_kept_for_the_trace():
    rules = [rule("r1", {"kind": "equals", "signal": "pos", "expr": "3'd0"})]
    spec, _ = invariants.parse(payload(rules, ["what pos is when in == 0"]), PORTS, PROMPT)
    assert spec.ambiguities == ["what pos is when in == 0"]
    assert "1 ambiguities" in spec.summary()


def test_an_unbalanced_expression_is_refused():
    """071 produced one closing parenthesis too few; the compiler blamed ``begin``."""
    rules = [rule("r1", {"kind": "implies", "when": "(in != 8'd0)",
                         "then": "(pos == (in[0] ? 3'd0 : 3'd1)"})]
    spec, problems = invariants.parse(payload(rules), PORTS, PROMPT)
    assert spec is None and any("unbalanced" in item for item in problems)


def test_the_bench_drives_every_input_bit():
    rules = [rule("r1", {"kind": "equals", "signal": "pos", "expr": "3'd0"})]
    spec, _ = invariants.parse(payload(rules), PORTS, PROMPT)
    bench = invariants.build(spec, PORTS)
    assert "in = k[0 +: 8];" in bench


SEQ_PROMPT = """ - input  clk
 - input  reset
 - input  in  (8 bits)
 - output pedge (8 bits)

The output bit should be set the cycle after a 0 to 1 transition occurs.
It stays set until the register is reset with the active high synchronous reset.
"""


def seq_ports():
    return interface.parse(SEQ_PROMPT)


def test_an_after_rule_needs_a_trigger_and_a_hold():
    payload = {"kind": "invariants", "quote": "- output pedge (8 bits)",
               "rules": [{"id": "r1", "quote": "stays set until the register is reset",
                          "check": {"kind": "after", "trigger": "prev_in & ~in"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, seq_ports(), SEQ_PROMPT)
    assert spec is None and any("trigger and hold" in item for item in problems)


def test_a_clocked_problem_gets_a_cycle_bench_not_a_sweep():
    payload = {"kind": "invariants", "quote": "- output pedge (8 bits)",
               "rules": [{"id": "hold", "quote": "stays set until the register is reset",
                          "invariant": "pedge holds until reset",
                          "check": {"kind": "after",
                                    "trigger": "prev_in & ~in", "hold": "pedge"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, seq_ports(), SEQ_PROMPT)
    assert problems == [] and spec is not None
    bench = invariants.build(spec, seq_ports())
    assert "forever #5 clk" in bench or "forever #5" in bench
    assert "always_ff @(posedge clk)" in bench and "armed_hold" in bench
    assert "@(posedge clk); #1;" in bench
    assert "reset = 1;" in bench


def test_an_after_rule_without_a_clock_is_refused():
    prompt = " - input  in\n - output out\n\nThe output stays high until reset.\n"
    ports = interface.parse(prompt)
    payload = {"kind": "invariants", "quote": "- output out",
               "rules": [{"id": "r1", "quote": "the output stays high until reset",
                          "check": {"kind": "after", "trigger": "in", "hold": "out"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, ports, prompt)
    # parse accepts it; build is where the missing clock shows up
    assert spec is not None
    assert invariants.build(spec, ports) == ""


def test_a_rule_that_mentions_prev_forces_the_cycle_bench():
    """054 wrote implies rules over prev_in; the sweep bench had no such signal."""
    payload = {"kind": "invariants", "quote": "- output pedge (8 bits)",
               "rules": [{"id": "r1", "quote": "set the cycle after a 0 to 1 transition occurs",
                          "invariant": "pedge marks a 0->1",
                          "check": {"kind": "implies",
                                    "when": "prev_in[0]==0 && in[0]==1", "then": "pedge"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, seq_ports(), SEQ_PROMPT)
    assert problems == []
    bench = invariants.build(spec, seq_ports())
    assert "prev_in" in bench and "@(posedge clk)" in bench


def test_the_prompts_survive_formatting():
    """A literal {"kind": ...} in the prompt is a KeyError at run time, not at import."""
    from verilogcoder import extract

    assert "equals" in extract.INVARIANT_PROMPT.format(spec="x")
    assert "quote" in extract.INVARIANT_RETRY.format(problems="p", spec="x", evidence="e")


VEC_PROMPT = """ - input  clk
 - input  reset
 - input  in  (4 bits)
 - output pedge (4 bits)

The output bit should be set the cycle after a 0 to 1 transition occurs.
"""


def test_a_vector_output_must_be_covered_bit_by_bit():
    """054 named pedge[0] and left the other bits unchecked; the sweep passed."""
    ports = interface.parse(VEC_PROMPT)
    payload = {"kind": "invariants", "quote": "- output pedge (4 bits)",
               "rules": [{"id": "b0", "quote": "set the cycle after a 0 to 1 transition occurs",
                          "check": {"kind": "equals", "signal": "pedge[0]",
                                    "expr": "(prev_in[0]==0 && in[0]==1) ? 1'b1 : 1'b0"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, ports, VEC_PROMPT)
    assert spec is None
    assert any("covers bits" in item for item in problems)


def test_naming_the_whole_port_covers_every_bit():
    ports = interface.parse(VEC_PROMPT)
    payload = {"kind": "invariants", "quote": "- output pedge (4 bits)",
               "rules": [{"id": "all", "quote": "set the cycle after a 0 to 1 transition occurs",
                          "check": {"kind": "equals", "signal": "pedge",
                                    "expr": "in & ~prev_in"}}],
               "ambiguities": []}
    spec, problems = invariants.parse(payload, ports, VEC_PROMPT)
    assert problems == [] and spec is not None


def test_every_prompt_template_formats():
    """A literal {"kind": ...} in a prompt is a KeyError at run time, not at import.

    This has now happened twice (INVARIANT_PROMPT, then FSM_LOGIC_PROMPT), both
    times in a rule that shows a JSON example, so the check covers every template
    in the module rather than the two that broke.
    """
    from string import Formatter

    from verilogcoder import extract, logicast

    values = {"spec": "x", "problems": "p", "evidence": "e", "equations": "q",
              "error": "err", "module": "m", "top": "T", "max_subtasks": 2,
              "previous": "p", "task": "t", "source": "s", "examples": "e",
              "header": "h", "notes": "n"}
    for module in (extract, logicast):
        for name in dir(module):
            text = getattr(module, name)
            if not isinstance(text, str) or "{" not in text:
                continue
            fields = {field for _, field, _, _ in Formatter().parse(text) if field}
            missing = fields - set(values)
            assert not missing, (module.__name__, name, sorted(missing))
            text.format(**{field: values[field] for field in fields})


# Prob074_ece241_2014_q4: the one-bit ports are literally named x and z.
XZ_PROMPT = """ - input  clk
 - input  x
 - output z

Input x goes to three different two-input gates: an XOR, an AND, and a OR gate.
Each of the three gates is connected to the input of a D flip-flop and then the
flip-flop outputs all go to a three-input NOR gate, whose output is Z.
"""


def test_single_letter_port_names_are_not_mistaken_for_radix_letters():
    """Filtering bare x/z as radix letters dropped both ports of 074.

    Every rule then failed with "no invariant mentions z" although it ended in
    ``z == 1'b0``, and the problem shipped with no bench at all.
    """
    ports = interface.parse(XZ_PROMPT)
    assert [port.name for port in ports] == ["clk", "x", "z"]
    got, problems = invariants.parse(payload([
        {"id": "r1", "invariant": "z is 0 when x is 1",
         "check": {"kind": "implies", "when": "x==1'b1", "then": "z==1'b0"},
         "quote": "Input x goes to three different two-input gates: an XOR, an AND, and a OR gate."}],
        ), ports, XZ_PROMPT)
    assert got is not None, problems
    assert "(z==1'b0)" in got.rules[0].text


def test_sized_literals_are_still_stripped_from_the_signal_set():
    """The radix letters only live inside a sized literal, which is removed whole."""
    got, problems = invariants.parse(payload([
        {"id": "r1", "check": {"kind": "equals", "signal": "pos",
         "expr": "8'd0 ? 3'd1 : 3'd2"},
         "quote": "Report zero if the input vector has no bits that are high."}]), PORTS, PROMPT)
    assert got is not None, problems
    assert invariants._signals("(pos) == (8'd0 ? 3'd1 : 3'd2)") == {"pos"}
