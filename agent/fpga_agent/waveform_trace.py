"""AST + waveform tracing: turn a mismatch into the statement that owns it.

Why this exists
---------------
The repair loop used to hand the model a whole failing transcript. On the
2026-10-22 mutant set that produced confident edits to the wrong signal: 0059
and 0079 were rewritten from a mismatch whose expected value was itself wrong.
VerilogCoder (arXiv 2408.08927) instead walks the design's dependency graph
from the mismatched output back to the statement that produced it, and repairs
that statement.

Two inputs are needed, and both already exist in this repository:

* the assignment graph of the RTL, read from the offline slang frontend;
* per-cycle values, read from the VCD the simulation writes.

This module localises; it does not judge. A finding says "this line produced
this value from these inputs at this time". It never says "the RTL is wrong" —
that stays with the evidence gate in ``controller``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = [
    "Assignment",
    "Finding",
    "VcdSignal",
    "assignments",
    "base_name",
    "parse_vcd",
    "trace",
]

_ASSIGN_KINDS = {"AssignmentExpression", "NonblockingAssignmentExpression",
                 "ContinuousAssignAssignment"}
_LITERAL = re.compile(r"\d*\s*'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ_]+")
_KEYWORDS = {
    "if", "else", "case", "casez", "casex", "endcase", "begin", "end", "for",
    "while", "repeat", "always", "always_ff", "always_comb", "always_latch",
    "assign", "logic", "wire", "reg", "bit", "signed", "unsigned", "posedge",
    "negedge", "default", "unique", "priority", "return", "input", "output",
    "inout", "module", "endmodule", "parameter", "localparam", "int", "integer",
}


def base_name(reference: str) -> str:
    """``tb.dut.min[3]`` -> ``min``. The last scope component without a select."""
    text = str(reference or "").strip()
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = text.split(".")[-1]
    return text.strip()


@dataclass(frozen=True)
class Assignment:
    """One statement that drives ``target`` from ``sources``."""

    target: str
    sources: tuple[str, ...] = ()
    statement: str = ""
    line: int = 0
    kind: str = "continuous"

    def to_dict(self) -> dict:
        return {"target": self.target, "sources": list(self.sources),
                "statement": self.statement, "line": self.line, "kind": self.kind}


@dataclass(frozen=True)
class VcdSignal:
    name: str
    width: int = 1
    changes: tuple[tuple[int, str], ...] = ()

    def value_at(self, time: int | None) -> str | None:
        """Last value written at or before ``time``. ``None`` before any change."""
        if time is None:
            return self.changes[-1][1] if self.changes else None
        value = None
        for stamp, text in self.changes:
            if stamp > time:
                break
            value = text
        return value

    def is_undetermined(self, time: int | None) -> bool:
        value = self.value_at(time)
        return bool(value) and any(ch in value.lower() for ch in "xz")


@dataclass(frozen=True)
class Finding:
    """A localisation result: the statement behind one mismatched observation."""

    signal: str
    statement: str = ""
    line: int = 0
    time: int | None = None
    expected: str | None = None
    actual: str | None = None
    inputs: dict = field(default_factory=dict)
    depth: int = 0
    reason: str = ""

    def to_dict(self) -> dict:
        return {"signal": self.signal, "statement": self.statement, "line": self.line,
                "time": self.time, "expected": self.expected, "actual": self.actual,
                "inputs": dict(self.inputs), "depth": self.depth, "reason": self.reason}


# --- VCD ---------------------------------------------------------------------

_VAR = re.compile(r"\$var\s+\S+\s+(\d+)\s+(\S+)\s+([^$]+?)\s*\$end")
_SCALAR = re.compile(r"^([01xXzZ])(\S+)$")
_VECTOR = re.compile(r"^[bB]([01xXzZ]+)\s+(\S+)$")


def parse_vcd(text: str) -> dict[str, VcdSignal]:
    """Parse the subset of VCD that xsim actually emits for our testbenches.

    Unknown sections are skipped rather than rejected: a trace built from a
    partial dump is still a useful localisation, and failing the whole run
    because of an unparsed ``$comment`` would help nobody.
    """
    declared: dict[str, tuple[str, int]] = {}
    changes: dict[str, list[tuple[int, str]]] = {}
    now = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("$var"):
            match = _VAR.search(line)
            if match:
                width, ident, name = match.groups()
                declared[ident] = (name.split()[-1], int(width))
            continue
        if line.startswith("#"):
            digits = line[1:].strip()
            now = int(digits) if digits.isdigit() else now
            continue
        if line.startswith("$"):
            continue
        scalar = _SCALAR.match(line)
        if scalar and scalar.group(2) in declared:
            ident = scalar.group(2)
            changes.setdefault(ident, []).append((now, scalar.group(1)))
            continue
        vector = _VECTOR.match(line)
        if vector and vector.group(2) in declared:
            ident = vector.group(2)
            changes.setdefault(ident, []).append((now, vector.group(1)))
    return {declared[ident][0]: VcdSignal(name=declared[ident][0], width=declared[ident][1],
                                          changes=tuple(changes.get(ident, ())))
            for ident in declared}


def _lookup(signals: dict[str, VcdSignal], reference: str) -> VcdSignal | None:
    name = base_name(reference)
    if name in signals:
        return signals[name]
    for key, signal in signals.items():
        if base_name(key) == name:
            return signal
    return None


# --- assignment graph --------------------------------------------------------

def _identifiers(text: str) -> tuple[str, ...]:
    """Identifiers on the right-hand side, without literals or keywords.

    The statement text comes from the syntax tree; splitting the expression
    into identifiers is done textually because the trace only needs "which
    signals feed this line", not their widths or types.
    """
    cleaned = _LITERAL.sub(" ", str(text or ""))
    cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
    found: list[str] = []
    for token in re.findall(r"[A-Za-z_]\w*", cleaned):
        if token in _KEYWORDS or token in found:
            continue
        found.append(token)
    return tuple(found)


def assignments(source: str, *, limit: int = 20000) -> tuple[Assignment, ...]:
    """Every assignment in ``source``, with the line that carries it.

    Returns an empty tuple when the offline frontend is unavailable or the
    source is out of its supported envelope. Callers must treat an empty graph
    as "cannot localise", never as "no assignments exist".
    """
    try:
        import pyslang as slang
    except ImportError:
        return ()
    if not source or len(source) > 65536 or "`" in source:
        return ()
    try:
        tree = slang.syntax.SyntaxTree.fromText(source)
    except Exception:
        return ()
    nodes: list = []
    try:
        tree.root.visit(lambda node: nodes.append(node)
                        if node.kind.name in _ASSIGN_KINDS else None)
    except Exception:
        return ()
    found: list[Assignment] = []
    for node in nodes[:limit]:
        left = getattr(node, "left", None)
        right = getattr(node, "right", None)
        if left is None or right is None:
            continue
        target = base_name(str(left))
        if not target:
            continue
        offset = getattr(getattr(node.sourceRange, "start", None), "offset", None)
        line = source.count("\n", 0, offset) + 1 if isinstance(offset, int) and offset >= 0 else 0
        found.append(Assignment(
            target=target,
            sources=tuple(name for name in _identifiers(str(right)) if name != target),
            statement=" ".join(str(node).split())[:240],
            line=line,
            kind="procedural" if node.kind.name.startswith("Nonblocking") else "continuous"))
    return tuple(found)


# --- tracing -----------------------------------------------------------------

def trace(signal: str, *, graph: tuple[Assignment, ...] = (),
          signals: dict[str, VcdSignal] | None = None,
          time: int | None = None, expected: str | None = None,
          actual: str | None = None, max_depth: int = 3) -> Finding | None:
    """Walk from a mismatched signal to the statement that owns it.

    Depth is bounded and only followed when an input is genuinely undetermined
    (x/z) at that time: descending into every input would turn a localisation
    into the same wall of values this module exists to replace.
    """
    target = base_name(signal)
    owners = [item for item in graph if item.target == target]
    if not owners:
        return Finding(signal=target, time=time, expected=expected, actual=actual,
                       reason="no_driving_statement")
    owner = owners[0]
    signals = signals or {}
    values: dict[str, str | None] = {}
    for name in owner.sources:
        found = _lookup(signals, name)
        values[name] = found.value_at(time) if found else None
    finding = Finding(signal=target, statement=owner.statement, line=owner.line,
                      time=time, expected=expected, actual=actual, inputs=values,
                      depth=0, reason="driving_statement")
    if max_depth <= 1:
        return finding
    for name in owner.sources:
        found = _lookup(signals, name)
        if found is None or not found.is_undetermined(time):
            continue
        deeper = trace(name, graph=graph, signals=signals, time=time,
                       expected=None, actual=found.value_at(time), max_depth=max_depth - 1)
        if deeper is not None and deeper.reason == "driving_statement":
            return Finding(**{**deeper.to_dict(), "depth": deeper.depth + 1})
    return finding
