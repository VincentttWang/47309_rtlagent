"""Spec IR: literal deviation points must reach the generator as constraints."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

from fpga_agent.spec_ir import (  # noqa: E402
    build_spec_ir,
    extract_facts,
    extract_overrides,
    lint_against_overrides,
    render,
    render_overrides,
)

MUX = (
    "The module should implement a 2-1 multiplexer. When sel=0, choose b. When\n"
    "sel=1, choose a."
)
SHIFT = (
    "The module should implement a shift register with four D flops.\n"
    "Reset is active-low and synchronous, and initializes sr to 1."
)
TIMER = "When load, set count_value to one more than data."
COND = "When cpu_overheated is low, shut_off_computer is set to 1."
XNOR = "The module should implement an XNOR gate."
PLAIN = (
    "I would like you to implement a module named TopModule with the following\n"
    "interface.\n\n - input  a\n - input  b\n - output out\n"
)


def test_gate_override_is_quoted_from_the_prompt():
    ir = build_spec_ir(XNOR)
    gate = ir.get("logic_gate")
    assert gate is not None and gate.value == "xnor"
    assert gate.quote == XNOR
    assert gate.required_rtl


def test_reset_polarity_and_value_are_both_captured():
    ir = build_spec_ir(SHIFT)
    assert ir.get("reset_polarity").value == "low"
    assert ir.get("reset_value").value == "1"
    assert "initializes sr to 1" in ir.get("reset_value").quote


def test_active_high_is_distinguished_from_active_low():
    high = build_spec_ir("Resetn is an active high synchronous reset that resets into state A.")
    low = build_spec_ir(SHIFT)
    assert high.get("reset_polarity").value == "high"
    assert low.get("reset_polarity").value == "low"


def test_increment_override_detected():
    ir = build_spec_ir(TIMER)
    assert ir.get("increment") is not None
    assert "one more than" in ir.get("increment").value


def test_condition_level_override_detected():
    ir = build_spec_ir(COND)
    assert ir.get("condition_level").value == "cpu_overheated is low"


def test_wrapped_sentence_is_rejoined_not_truncated():
    # VerilogEval hard-wraps mid-sentence; the second half carries the flip.
    facts = extract_facts(MUX)
    quotes = " ".join(item.quote for item in facts)
    assert "choose b" in quotes
    assert "choose a" in quotes


def test_plain_prompt_yields_nothing_and_renders_nothing():
    ir = build_spec_ir(PLAIN)
    assert not ir.overrides and not ir.facts
    assert render_overrides(ir) == ""


def test_render_keeps_quotes_verbatim():
    rendered = render_overrides(build_spec_ir(XNOR))
    assert XNOR in rendered
    assert "PUBLIC OVERRIDES" in rendered


def test_lint_flags_missing_gate_construct_but_never_raises():
    ir = build_spec_ir(XNOR)
    good = "module TopModule(input a, input b, output out); assign out = ~(a ^ b); endmodule"
    bad = "module TopModule(input a, input b, output out); assign out = ~(a | b); endmodule"
    assert lint_against_overrides(good, ir) == []
    findings = lint_against_overrides(bad, ir)
    assert findings and "no matching construct" in findings[0]
    # Unknown/garbage input must not raise.
    assert lint_against_overrides("", ir) == findings


def test_table_rows_do_not_become_sentences():
    prompt = "| a | b | out |\n| 0 | 1 | 1 |\nout is set to a bitwise-XOR b."
    facts = extract_facts(prompt)
    assert any("bitwise-XOR" in item.quote for item in facts)
    assert not any(item.quote.strip().startswith("|") for item in facts)


def test_override_kinds_are_unique():
    ir = build_spec_ir(SHIFT + " " + XNOR)
    kinds = [item.kind for item in ir.overrides]
    assert len(kinds) == len(set(kinds))


# --- structured sections -----------------------------------------------------
#
# The IR carries the reader's tables and state machine so later stages can
# check a design or a plan against them. Everything below is about that
# hand-off: what is kept, at which grade, and what a rejected read contributes.


def _contract(*ports):
    from types import SimpleNamespace
    return SimpleNamespace(ports=tuple(
        SimpleNamespace(name=name, direction=direction, width=width, width_known=width is not None)
        for name, direction, width in ports))


def _reader(tables=(), fsm=None):
    from types import SimpleNamespace
    artifacts = {"_fsm_full": fsm} if fsm else {}
    return SimpleNamespace(tables=list(tables), artifacts=artifacts)


def _table(kind="truth", columns=("a", "b", "out"), rows=(("0", "0", "1"), ("1", "1", "0"))):
    from types import SimpleNamespace
    return SimpleNamespace(kind=kind, columns=list(columns),
                           rows=[list(row) for row in rows], stateful=False)


def test_ports_come_from_the_audited_contract():
    ir = build_spec_ir(PLAIN, contract=_contract(("a", "input", 1), ("y", "output", None)))
    assert [item.name for item in ir.ports] == ["a", "y"]
    assert ir.ports[0].width == 1
    # An unknown width stays None instead of being invented.
    assert ir.ports[1].width is None
    assert ir.ports[0].grade == "machine-verified"


def test_unverified_read_contributes_no_tables_or_fsm():
    """A rejected read must not reach generation through the IR either."""
    fsm = {"kind": "state_diagram", "states": ["A", "B"],
           "transitions": [{"from": "A", "input": "x", "to": "B", "output": None, "scope": None}]}
    ir = build_spec_ir(PLAIN, tool_context=_reader(tables=[_table()], fsm=fsm), verified=False)
    assert ir.tables == () and ir.fsm is None


def test_verified_tables_keep_rows_in_prompt_order():
    rows = (("0", "0", "1"), ("0", "1", "1"), ("1", "1", "0"))
    ir = build_spec_ir(PLAIN, tool_context=_reader(tables=[_table(rows=rows)]), verified=True)
    assert len(ir.tables) == 1
    table = ir.tables[0]
    assert table.rows == rows
    assert table.grade == "machine-verified"
    assert table.row_ids() == ("table:truth:row0", "table:truth:row1", "table:truth:row2")


def test_unparsed_table_is_not_recorded():
    from types import SimpleNamespace
    empty = SimpleNamespace(kind="unknown", columns=[], rows=[], stateful=False)
    ir = build_spec_ir(PLAIN, tool_context=_reader(tables=[empty, _table()]), verified=True)
    assert [table.kind for table in ir.tables] == ["truth"]


def test_fsm_transitions_are_structured_with_conditions():
    fsm = {"kind": "state_transition", "states": ["A", "B"], "output_style": "moore",
           "transitions": [
               {"from": "A", "input": "in=0", "to": "B", "output": "out=1", "scope": "state"},
               {"from": "B", "input": "", "to": "A", "output": None, "scope": None},
               {"from": "", "input": "x", "to": "A", "output": None, "scope": None}]}
    ir = build_spec_ir(PLAIN, tool_context=_reader(fsm=fsm), verified=True)
    assert ir.fsm is not None
    assert ir.fsm.output_style == "moore"
    # The malformed third transition is dropped, not carried as a blank state.
    assert [(item.from_state, item.to_state) for item in ir.fsm.transitions] == [("A", "B"), ("B", "A")]
    assert ir.fsm.transitions[0].condition == "in=0"


def test_render_includes_tables_and_caps_the_row_count():
    rows = tuple((str(i), "0", "1") for i in range(20))
    ir = build_spec_ir(PLAIN, tool_context=_reader(tables=[_table(rows=rows)]), verified=True)
    rendered = render(ir, max_table_rows=4)
    assert "PUBLIC TABLES" in rendered
    assert " 0 | 0 | 1" in rendered
    assert "16 more rows in spec_ir.json" in rendered


def test_render_can_skip_tables_but_keeps_overrides():
    ir = build_spec_ir(XNOR, tool_context=_reader(tables=[_table()]), verified=True)
    rendered = render(ir, include_tables=False)
    assert "PUBLIC OVERRIDES" in rendered and "PUBLIC TABLES" not in rendered


def test_statements_without_overrides_do_not_claim_an_override_section():
    """A prompt can state behaviour without naming a deviation point."""
    ir = build_spec_ir("The output q is set to a bitwise-OR b.")
    assert ir.facts and not ir.overrides
    rendered = render(ir)
    assert "PUBLIC OVERRIDES" not in rendered
    assert "PUBLIC STATEMENTS" in rendered


def test_node_ids_are_unique_and_ordered():
    fsm = {"kind": "state_diagram", "states": ["A", "B"], "output_style": "moore",
           "transitions": [{"from": "A", "input": "x", "to": "B", "output": None, "scope": None}]}
    ir = build_spec_ir(XNOR, contract=_contract(("a", "input", 1)),
                       tool_context=_reader(tables=[_table()], fsm=fsm), verified=True)
    ids = ir.node_ids()
    assert len(ids) == len(set(ids))
    assert ids[0] == "port:a"
    assert "table:truth:row0" in ids
    assert "fsm:A->B" in ids
    assert "override:logic_gate" in ids
    # Stable across calls: coverage labels depend on it.
    assert ir.node_ids() == ids
