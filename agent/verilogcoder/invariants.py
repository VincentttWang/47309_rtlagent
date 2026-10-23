"""Sentence-level invariants for problems written in prose.

The problem is that a prose problem has no data to check against. The model
writes the RTL and then writes the testbench, so the expected values are a
restatement of the same reading — a wrong reading passes its own test. That is
why 066, 086, 089 and 094 looked fine locally and failed in the grader.

This module takes a different route: ask for one assertion per sentence of the
problem, with the sentence quoted. An assertion is checkable against any RTL,
including a wrong one, so it does not inherit the implementation's mistakes.

    {"kind": "invariants",
     "rules": [
       {"id": "r1", "check": {"kind": "implies",
                              "when": "in[3] && in[2]", "then": "out_both[2]"},
        "quote": "out_both[2] should indicate if in[2] and in[3] are both 1"},
       {"id": "r2", "check": {"kind": "equals", "signal": "pos",
                              "expr": "in[0] ? 0 : 3'd0"},
        "quote": "Report zero if the input vector has no bits that are high"}],
     "ambiguities": []}

Only three kinds are accepted — ``implies``, ``equals`` and ``range`` — because
these are the ones that translate to one ``if`` in the testbench without needing
a reference model. Anything richer becomes a second implementation, which is the
thing being avoided.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from verilogcoder import interface

KINDS = {"implies", "equals", "range"}
MAX_BITS = 10

# Only operators, signal references and literals. A statement, a comment or a
# second ``if`` is not expressible in this alphabet, so nothing can be injected.
ALLOWED = re.compile(r"^[\w\[\]\s()&|^~!<>=+\-*/?:'hdb]+$", re.I)


@dataclass
class Rule:
    id: str
    kind: str
    text: str                      # the verilog predicate, already negated-safe
    quote: str
    detail: str = ""


@dataclass
class Invariants:
    rules: list[Rule] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)
    quote: str = ""

    def summary(self) -> str:
        return (f"{len(self.rules)} invariants"
                + (f", {len(self.ambiguities)} ambiguities" if self.ambiguities else ""))


def _predicate(check: dict) -> str | None:
    kind = str(check.get("kind") or "").strip().lower()
    if kind not in KINDS:
        return None
    if kind == "implies":
        when, then = check.get("when"), check.get("then")
        if not when or not then:
            return None
        return f"!({when}) || ({then})"
    if kind == "equals":
        signal, expr = check.get("signal"), check.get("expr")
        if not signal or not expr:
            return None
        return f"({signal}) == ({expr})"
    signal = check.get("signal")
    low, high = check.get("min"), check.get("max")
    if not signal or low is None or high is None:
        return None
    return f"({signal}) >= ({low}) && ({signal}) <= ({high})"


LITERAL = re.compile(r"\d*'[sS]?[hHbBdDoO][0-9a-fA-FxXzZ_]+")


def passage_appears(quote: str, prompt: str) -> bool:
    """Is this sentence really in the problem?

    The table path compares whole lines because a table row is a line. A
    sentence is not: the problem wraps at 70 columns, so the same sentence
    arrives split, and the model occasionally re-punctuates it on the way.
    Compare word by word and require most of them to be present.
    """
    body = " ".join((quote or "").split()).lower()
    if len(body) < 16:
        return False
    words = re.findall(r"[a-z0-9_]+", body)
    if not words:
        return False
    haystack = set(re.findall(r"[a-z0-9_]+",
                              " ".join((prompt or "").split()).lower()))
    present = sum(1 for word in words if word in haystack)
    return present / len(words) >= 0.85


def _balanced(text: str) -> bool:
    """Parentheses must pair, and every ? must have its :.

    The model produced ``(pos == (in[0] ? 3'd0 : (...))))`` with one closing
    parenthesis too few; the compiler then blamed the following ``begin`` and
    the error pointed at the wrong line. Checking here means the model is told
    about its own unbalanced expression instead.
    """
    depth = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
    if depth:
        return False
    return text.count("?") == text.count(":") - text.count("::")


def _signals(expression: str) -> set[str]:
    """Identifiers left once sized literals are removed (``8'd0`` is not a signal)."""
    body = LITERAL.sub(" ", expression)
    return {name for name in re.findall(r"[A-Za-z_]\w*", body)
            if name not in {"h", "b", "d", "o", "x", "z"}}


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[Invariants | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in {"invariants", ""}:
        return None, [f"kind is {payload.get('kind')!r}, not invariants"]
    if not kind and not payload.get("rules"):
        return None, [f"kind is {payload.get('kind')!r}, not invariants"]

    problems: list[str] = []
    known = {port.name for port in ports}
    outputs = {port.name for port in ports if port.direction == "output"}
    rules: list[Rule] = []
    touched: set[str] = set()

    for index, item in enumerate(payload.get("rules") or ()):
        if not isinstance(item, dict):
            problems.append(f"rule {index} is not an object")
            continue
        check = item.get("check")
        if not isinstance(check, dict):
            problems.append(f"rule {index} has no check")
            continue
        text = _predicate(check)
        if not text:
            problems.append(f"rule {index}: unsupported check {check.get('kind')!r}")
            continue
        if not ALLOWED.match(text):
            problems.append(f"rule {index}: expression has characters outside the alphabet")
            continue
        if not _balanced(text):
            problems.append(f"rule {index}: expression has unbalanced parentheses")
            continue
        names = _signals(text)
        unknown = names - known
        if unknown:
            problems.append(f"rule {index}: unknown signals {sorted(unknown)}")
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote or not passage_appears(quote, prompt):
            problems.append(f"rule {index}: the quote does not appear in the problem")
            continue
        touched |= names & outputs
        rules.append(Rule(id=str(item.get("id") or f"r{index + 1}"),
                          kind=str(check.get("kind")).lower(), text=text,
                          quote=quote, detail=str(item.get("invariant") or "")[:120]))

    if not rules:
        return None, problems[:6] or ["no usable rule"]
    missing = sorted(outputs - touched)
    if missing:
        problems.append(f"no invariant mentions {', '.join(missing)}")
    if problems:
        return None, problems[:6]

    ambiguities = [str(item)[:160] for item in (payload.get("ambiguities") or ())
                   if str(item).strip()]
    return Invariants(rules=rules, ambiguities=ambiguities,
                      quote=str(payload.get("quote") or "")), []


def _bits(ports: tuple[interface.Port, ...]) -> tuple[list[interface.Port], int]:
    inputs = [port for port in ports
              if port.direction == "input" and port.name.lower() not in
              {"clk", "clock", "reset", "rst", "areset"}]
    return inputs, sum(port.width for port in inputs)


def build(invariants: Invariants, ports: tuple[interface.Port, ...],
          top: str = "TopModule") -> str:
    """Exhaustive stimulus; every invariant is one ``if`` in the loop."""
    inputs, bits = _bits(ports)
    if not inputs or bits > MAX_BITS:
        return ""
    outputs = [port for port in ports if port.direction == "output"]

    lines = ["`timescale 1ps/1ps", "module tb();"]
    for port in inputs + outputs:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};"
                     if port.width > 1 else f"  logic {port.name};")
    lines.append("  integer errors;")
    lines.append("  integer k;")
    connections = [f".{port.name}({port.name})" for port in inputs + outputs]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append("  initial begin")
    lines.append("    errors = 0;")
    lines.append(f"    for (k = 0; k < {1 << bits}; k = k + 1) begin")
    cursor = bits
    for port in inputs:
        cursor -= port.width
        lines.append(f"      {port.name} = k[{cursor} +: {port.width}];")
    lines.append("      #1;")
    for rule in invariants.rules:
        tag = re.sub(r"[^\w]", "_", rule.id)[:20]
        lines.append(f"      if (!({rule.text})) begin")
        # The mismatch line has to carry the fields the simulator looks for,
        # otherwise a violated assertion is reported as a simulation error
        # and the repair stage never sees it.
        lines.append(f'        $display("MISMATCH t=%0t signal={tag} expected=holds '
                     f'actual=violated", $time);')
        lines.append(f'        $display("  invariant: '
                     f'{rule.detail[:60].replace(chr(34), chr(39))}");')
        lines.append(f'        $display("  quote: '
                     f'{rule.quote[:80].replace(chr(34), chr(39))}");')
        lines.append("        errors = errors + 1;")
        lines.append("      end")
    lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
