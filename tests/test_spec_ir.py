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
