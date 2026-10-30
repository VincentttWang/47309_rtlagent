"""Shape checks a script can make without knowing what the circuit should do.

Every bench in this pipeline verifies the module against a transcription of the
problem. When the transcription itself is wrong, the bench is wrong with it and
passes: 085 declared an ``ena`` input and the unit template filled a slot that
never reads it, so the module shifted on every clock, the property bench shifted
with it, and the answer scored L1.

These checks look at the module alone. They cannot tell whether an expression is
right, but they can tell when a port the problem declared does nothing at all —
a fault no transcription of the problem can produce, because the transcription
names the port.
"""
from __future__ import annotations

import re

_PORT = re.compile(r"^\s*(?:input|output|inout)\b", re.IGNORECASE)
_BODY_END = re.compile(r"\bendmodule\b", re.IGNORECASE)
# 125 declares ``d`` and says "d is don't-care, which means you may choose to
# output whatever value is convenient": a correct answer never reads it, so an
# unused port is only a fault when the problem did not hand it away.
_DONT_CARE = re.compile(r"don'?t[\s-]?care|does not matter|either value",
                        re.IGNORECASE)


def _body(module: str) -> str:
    """The module between the port list and ``endmodule``.

    The port list is whatever sits before the first ``);``. Declarations inside
    it name the ports; counting those would make every port look used.
    """
    text = module or ""
    stop = _BODY_END.search(text)
    if stop:
        text = text[:stop.start()]
    head = re.search(r"\bmodule\b[^;]*;", text, re.IGNORECASE)
    return text[head.end():] if head else text


def _mentions(body: str, name: str) -> bool:
    """Does the body reference this identifier (``in`` must not match ``input``)?"""
    return re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", body) is not None


def _assigned(body: str, name: str) -> bool:
    """Is there a ``name <= ...`` or ``name = ...``, whole or bit-selected?

    ``assign name = ...`` counts, and so does ``name[3] <= ...``; a port that
    only ever appears on a right-hand side is read, not driven.
    """
    pattern = (rf"(?<![\w$]){re.escape(name)}\s*(?:\[[^\]]*\]\s*)?"
               rf"(?:<=|=(?!=))")
    return re.search(pattern, body) is not None


def _dont_care_inputs(prompt: str) -> set[str]:
    """Port names the problem explicitly hands away.

    Only the lines that say it: "d is don't-care" names ``d``, and a Karnaugh
    grid with ``d`` cells names nothing, because the cell is not a sentence.
    """
    handed: set[str] = set()
    for line in (prompt or "").splitlines():
        if _DONT_CARE.search(line):
            handed |= set(re.findall(r"[A-Za-z_]\w*", line))
    return handed


def unused_inputs(module: str, ports, prompt: str = "") -> list[str]:
    """Input ports the module never reads.

    A clock and a reset are read by the sensitivity list and the if-condition,
    so they are found like any other name. Ports the problem calls don't-care
    are skipped: not reading them is the answer, not a fault.
    """
    body = _body(module)
    if not body:
        return []
    handed = _dont_care_inputs(prompt)
    return [port.name for port in ports
            if port.direction == "input" and port.name not in handed
            and not _mentions(body, port.name)]


def undriven_outputs(module: str, ports) -> list[str]:
    """Output ports the module never assigns."""
    body = _body(module)
    if not body:
        return []
    return [port.name for port in ports
            if port.direction == "output" and not _assigned(body, port.name)]


def diagnose(module: str, ports, prompt: str = "") -> list[str]:
    """Problems worth refusing an expert's output over.

    Only the two shapes above: an unused input is a requirement the expert
    dropped, and an undriven output is one it forgot to produce. Both are
    decidable from the module, and neither can be produced by a correct reading
    of a problem that declares those ports — except when the problem says the
    port does not matter, which is why ``prompt`` is consulted.
    """
    if not module or not ports:
        return []
    problems = [f"input {name} is never read"
                for name in unused_inputs(module, ports, prompt)]
    problems += [f"output {name} is never driven"
                 for name in undriven_outputs(module, ports)]
    return problems
