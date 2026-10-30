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

from cxd_pipeline import interface

KINDS = {"implies", "equals", "range", "after"}
MAX_BITS = 10

# Only operators, signal references and literals. A statement, a comment or a
# second ``if`` is not expressible in this alphabet, so nothing can be injected.
ALLOWED = re.compile(r"^[\w\[\]\s(){},&|^~!<>=+\-*/?:'hdb]+$", re.I)


@dataclass
class Rule:
    id: str
    kind: str
    text: str                      # the verilog predicate, already negated-safe
    quote: str
    detail: str = ""
    trigger: str = ""              # ``after`` only
    hold: str = ""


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
    if kind not in KINDS or kind == "after":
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

    A colon inside ``out[7:0]`` is a bit select, not the second half of a
    conditional. Counting it as one rejected every rule that named a bit range
    — 042's ``out[7:0] == in`` and 063's ``{data, prev_q[3:1]}`` among them —
    and told the model its parentheses were unbalanced, which they were not.
    """
    depth = brackets = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
        elif char == "[":
            brackets += 1
        elif char == "]":
            brackets -= 1
            if brackets < 0:
                return False
    if depth or brackets:
        return False
    return text.count("?") == _ternary_colons(text)


def _ternary_colons(text: str) -> int:
    """Colons outside brackets, ignoring the ``::`` scope separator."""
    depth = count = index = 0
    while index < len(text):
        char = text[index]
        if char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            if text[index + 1:index + 2] == ":":
                index += 1          # a scope separator, not a ternary colon
            else:
                count += 1
        index += 1
    return count


def _signals(expression: str) -> set[str]:
    """Identifiers left once sized literals are removed (``8'd0`` is not a signal).

    074 has ports called ``x`` and ``z``, and filtering bare ``h``/``b``/``d``/
    ``o``/``x``/``z`` as if they were radix letters dropped every output the
    rule mentioned: the parse then said "no invariant mentions z" although both
    rules ended in ``z == 1'b0``. The radix letters only appear inside a sized
    literal, and ``LITERAL`` removes those whole, so nothing needs filtering.
    """
    body = LITERAL.sub(" ", expression)
    return set(re.findall(r"[A-Za-z_]\w*", body))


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
    # "changes from 1 in one clock cycle to 0 the next" can only be said with the
    # previous sample in hand, and the bench provides it as ``prev_<port>``.
    # Outputs get one too: a shift register's rule is about ``prev_q``, and 063
    # and 115 were both refused for naming it.
    known |= {f"prev_{port.name}" for port in ports}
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
        quote = str(item.get("quote") or "").strip()
        kind = str(check.get("kind") or "").strip().lower()

        if kind == "after":
            # "after the trigger, the hold must stay true until reset" — the one
            # shape that needs a cycle, not an expression.
            trigger = str(check.get("trigger") or "").strip()
            hold = str(check.get("hold") or "").strip()
            if not trigger or not hold:
                problems.append(f"rule {index}: after needs both trigger and hold")
                continue
            bad = ""
            for label, expr in (("trigger", trigger), ("hold", hold)):
                if not ALLOWED.match(expr):
                    bad = f"rule {index}: {label} has characters outside the alphabet"
                elif not _balanced(expr):
                    bad = f"rule {index}: {label} has unbalanced parentheses"
                elif _signals(expr) - known:
                    bad = f"rule {index}: {label} uses unknown signals {sorted(_signals(expr) - known)}"
                if bad:
                    break
            if bad:
                problems.append(bad)
                continue
            resets = {port.name for port in ports if port.direction == "input"
                      and any(key in port.name.lower() for key in ("reset", "rst"))}
            if _signals(trigger) & resets:
                # The armed flag is cleared by reset, so a rule that also fires on
                # it can never be checked. "reset clears the output" belongs in an
                # implies rule, where it is one condition on one cycle.
                problems.append(f"rule {index}: after must not trigger on the reset signal")
                continue
            if not quote or not passage_appears(quote, prompt):
                problems.append(f"rule {index}: the quote does not appear in the problem")
                continue
            touched |= _signals(hold) & outputs
            rules.append(Rule(id=str(item.get("id") or f"r{index + 1}"), kind="after",
                              text="", quote=quote,
                              detail=str(item.get("invariant") or "")[:120],
                              trigger=trigger, hold=hold))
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

    # "pedge is mentioned" is too weak: 054 wrote one rule about pedge[0] and the
    # other seven bits went unchecked, so a design that only got bit 0 right
    # passed. A vector output has to be covered bit by bit, or as a whole.
    for port in ports:
        if port.direction != "output" or port.width == 1:
            continue
        whole, seen = False, set()
        for rule in rules:
            text = " ".join((rule.text, rule.trigger, rule.hold))
            if re.search(rf"\b{re.escape(port.name)}\b(?!\[)", text):
                whole = True
            seen |= {int(bit) for bit in
                     re.findall(rf"\b{re.escape(port.name)}\[(\d+)\]", text)}
            # ``out[31:8]`` covers eight bits, not two: without this a rule per
            # range looked like it covered nothing, and 042's pair for a 32-bit
            # output was refused as "no rule covers bits [1, 2, 3, ...]".
            for low, high in re.findall(
                    rf"\b{re.escape(port.name)}\[(\d+):(\d+)\]", text):
                start, stop = sorted((int(low), int(high)))
                seen |= set(range(start, stop + 1))
        if whole:
            continue
        if seen != set(range(port.width)):
            gaps = sorted(set(range(port.width)) - seen)
            problems.append(f"{port.name}: no rule covers bits {gaps[:6]}")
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


def _tag(name: str) -> str:
    return re.sub(r"[^\w]", "_", str(name))[:20]


def _clock_port(ports: tuple[interface.Port, ...]) -> str:
    for port in ports:
        if port.direction == "input" and port.name.lower() in {"clk", "clock", "clk_i"}:
            return port.name
    return ""


def _reset_port(ports: tuple[interface.Port, ...]) -> str:
    for port in ports:
        if port.direction == "input" and any(key in port.name.lower()
                                            for key in ("reset", "rst")):
            return port.name
    return ""


def _mismatch(rule: Rule) -> list[str]:
    tag = _tag(rule.id)
    clean = lambda text: text.replace(chr(34), chr(39))
    return [
        f"        $display(\"MISMATCH t=%0t signal={tag} expected=holds "
        f"actual=violated\", $time);",
        f'        $display("  invariant: {clean(rule.detail)[:60]}");',
        f'        $display("  quote: {clean(rule.quote)[:80]}");',
        "        errors = errors + 1;",
    ]


def build(invariants: Invariants, ports: tuple[interface.Port, ...],
          top: str = "TopModule") -> str:
    """The bench that fits the rules: a sweep for combinational, cycles otherwise.

    A rule that mentions ``prev_<port>`` needs a clock even when it is written as
    an implies: the shadow register only exists in the cycle bench. 054 produced
    exactly that and the sweep bench failed to compile on an undeclared prev_in.
    """
    needs_cycle = any(rule.kind == "after" or "prev_" in (rule.text + rule.trigger + rule.hold)
                      for rule in invariants.rules)
    if needs_cycle:
        clock = _clock_port(ports)
        if not clock:
            return ""                 # nothing here can be observed over cycles
        return _sequential(invariants, ports, clock, top)
    return _combinational(invariants, ports, top)


def _combinational(invariants: Invariants, ports: tuple[interface.Port, ...],
                   top: str) -> str:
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
        lines.append(f"      if (!({rule.text})) begin")
        lines.extend(_mismatch(rule))
        lines.append("      end")
    lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def _sequential(invariants: Invariants, ports: tuple[interface.Port, ...],
                clock: str, top: str) -> str:
    """Cycles, not vectors: ``after`` needs a trigger to be seen, then held.

    The armed flag is set on the clock edge that sees the trigger, so the hold
    is first checked one cycle later — the design gets a cycle to react, and a
    rule that needs two would be written as a later trigger.
    """
    inputs, bits = _bits(ports)
    outputs = [port for port in ports if port.direction == "output"]
    reset = _reset_port(ports)
    after = [rule for rule in invariants.rules if rule.kind == "after"]
    combo = [rule for rule in invariants.rules if rule.kind != "after"]
    steps = max(64, 4 * (1 << min(bits, 5))) if bits else 64

    lines = ["`timescale 1ps/1ps", "module tb();", f"  logic {clock};"]
    for port in inputs + outputs:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};"
                     if port.width > 1 else f"  logic {port.name};")
    if reset:
        lines.append(f"  logic {reset};")
    lines.append("  integer errors;")
    lines.append("  integer k;")
    for port in inputs + outputs:
        lines.append(f"  logic [{port.width - 1}:0] prev_{port.name};")
    for rule in after:
        lines.append(f"  logic armed_{_tag(rule.id)};")
    connections = [f".{port.name}({port.name})" for port in ports
                   if port.direction in {"input", "output"}]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append(f"  initial begin {clock} = 0; forever #5 {clock} = ~{clock}; end")
    for port in inputs + outputs:
        lines.append(f"  always_ff @(posedge {clock}) prev_{port.name} <= {port.name};")
    for rule in after:
        tag = _tag(rule.id)
        lines.append(f"  always_ff @(posedge {clock}) begin")
        head_line = (f"    if ({reset}) armed_{tag} <= 1'b0;\n    else if "
                     if reset else "    if ")
        lines.append(head_line + f"({rule.trigger}) armed_{tag} <= 1'b1;")
        lines.append("  end")
    lines.append("  initial begin")
    lines.append("    errors = 0;")
    if reset:
        lines.append(f"    {reset} = 1; #12; {reset} = 0;")
    for port in inputs:
        lines.append(f"    {port.name} = '0;")
    lines.append(f"    for (k = 0; k < {steps}; k = k + 1) begin")
    # Counting up covers every value with no width arithmetic; a bit slice of
    # ``k`` would run off the end as soon as the input is wider than the counter.
    for port in inputs:
        lines.append(f"      {port.name} = {port.name} + 1'b1;")
    lines.append(f"      @(posedge {clock}); #1;")
    for rule in after:
        tag = _tag(rule.id)
        lines.append(f"      if (armed_{tag} && !({rule.hold})) begin")
        lines.extend(_mismatch(rule))
        lines.append("      end")
    for rule in combo:
        lines.append(f"      if (!({rule.text})) begin")
        lines.extend(_mismatch(rule))
        lines.append("      end")
    lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
