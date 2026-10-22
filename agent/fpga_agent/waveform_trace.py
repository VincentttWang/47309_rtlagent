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
from dataclasses import asdict, dataclass, field

__all__ = [
    "Assignment",
    "Finding",
    "VcdSignal",
    "assignments",
    "base_name",
    "changed_between",
    "cone",
    "Observation",
    "hint",
    "localise",
    "parse_observations",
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
    right: str = ""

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
    """A localisation result: the statements that could have produced a value.

    ``cone`` is the dependency cone of the mismatched signal, closest statement
    first. Without a specification nothing in the waveform can say which of
    them is *wrong*; what it can say is which of them read an input that
    actually changed in the error window, and those come first.
    """

    signal: str
    statement: str = ""
    line: int = 0
    time: int | None = None
    expected: str | None = None
    actual: str | None = None
    inputs: dict = field(default_factory=dict)
    depth: int = 0
    reason: str = ""
    cone: tuple = ()
    changed: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"signal": self.signal, "statement": self.statement, "line": self.line,
                "time": self.time, "expected": self.expected, "actual": self.actual,
                "inputs": dict(self.inputs), "depth": self.depth, "reason": self.reason,
                "cone": [item.to_dict() for item in self.cone],
                "changed": list(self.changed)}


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
            kind="procedural" if node.kind.name.startswith("Nonblocking") else "continuous",
            right=" ".join(str(right).split())[:240]))
    return tuple(found)


# --- tracing -----------------------------------------------------------------

def changed_between(signals: dict[str, VcdSignal], start: int | None,
                    end: int | None) -> tuple[str, ...]:
    """Signals that took a new value inside ``(start, end]``.

    Used to rank the cone: a statement whose inputs all held steady across the
    error window cannot be the reason the value appeared.
    """
    if end is None:
        return ()
    low = -(1 << 62) if start is None else start
    names = []
    for name, signal in signals.items():
        if any(low < stamp <= end for stamp, _ in signal.changes):
            names.append(name)
    return tuple(sorted(names))


def cone(signal: str, graph: tuple[Assignment, ...] = (),
         max_depth: int = 3) -> tuple[tuple[Assignment, int], ...]:
    """Statements upstream of ``signal``, closest first, each with its distance.

    Breadth-first so distance is honest, and deduplicated by target line: a
    signal assigned in three branches is three statements, but a target seen at
    a shallower depth is not repeated deeper.
    """
    found: list[tuple[Assignment, int]] = []
    seen: set[tuple[str, int]] = set()
    frontier = [(base_name(signal), 0)]
    visited_names = {base_name(signal)}
    while frontier:
        name, depth = frontier.pop(0)
        if depth >= max_depth:
            continue
        for item in graph:
            if item.target != name:
                continue
            key = (item.target, item.line)
            if key in seen:
                continue
            seen.add(key)
            found.append((item, depth))
            for source in item.sources:
                source_name = base_name(source)
                if source_name not in visited_names:
                    visited_names.add(source_name)
                    frontier.append((source_name, depth + 1))
    return tuple(found)


def trace(signal: str, *, graph: tuple[Assignment, ...] = (),
          signals: dict[str, VcdSignal] | None = None,
          time: int | None = None, expected: str | None = None,
          actual: str | None = None, max_depth: int = 3,
          window_start: int | None = None) -> Finding | None:
    """Build the localisation for one mismatched observation.

    The cone is ranked so that statements reading an input that changed in
    ``(window_start, time]`` come before statements whose inputs held steady.
    Ordering only: every entry is a real driver of the signal, and none of them
    is declared wrong here.
    """
    target = base_name(signal)
    signals = signals or {}
    changed = changed_between(signals, window_start, time)
    upstream = cone(target, graph, max_depth=max_depth)
    if not upstream:
        return Finding(signal=target, time=time, expected=expected, actual=actual,
                       changed=changed, reason="no_driving_statement")
    owner = upstream[0][0]
    values: dict[str, str | None] = {}
    for name in owner.sources:
        found = _lookup(signals, name)
        values[name] = found.value_at(time) if found else None

    def rank(item: tuple[Assignment, int]) -> tuple[int, int]:
        assignment, distance = item
        touched = sum(1 for name in assignment.sources if base_name(name) in changed)
        return (0 if touched else 1, distance)

    ranked = tuple(item for item in sorted(upstream, key=rank))
    return Finding(signal=target, statement=owner.statement, line=owner.line,
                   time=time, expected=expected, actual=actual, inputs=values,
                   depth=0, reason="driving_statement",
                   cone=tuple(assignment for assignment, _ in ranked), changed=changed)


def render_for_diagnostics(finding: Finding | None, *, max_statements: int = 4) -> str:
    """Alias kept explicit at call sites: this text goes into repair diagnostics."""
    return hint(finding, max_statements=max_statements)


# --- from a simulation transcript -------------------------------------------

_OBSERVATION = re.compile(
    r"output=(?P<signal>[A-Za-z_]\w*(?:\[[^\]]*\])?)\s+"
    r"expected=(?P<expected>[01xXzZ]+)\s+actual=(?P<actual>[01xXzZ]+)")
_STEP = re.compile(r"\bstep=(?P<step>\d+)")


@dataclass(frozen=True)
class Observation:
    """One mismatched value as a testbench reported it."""

    signal: str
    expected: str | None = None
    actual: str | None = None
    step: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def parse_observations(text: str, *, limit: int = 8) -> tuple[Observation, ...]:
    """Pull ``output=.. expected=.. actual=..`` records out of a testbench log.

    The frameworks' testbenches print one line per mismatch in this shape. A log
    that does not contain it yields nothing, which callers must read as "no
    localisation available" and keep the previous, transcript-only behaviour.
    """
    found: list[Observation] = []
    for line in (text or "").splitlines():
        match = _OBSERVATION.search(line)
        if not match:
            continue
        step = _STEP.search(line)
        found.append(Observation(
            signal=match.group("signal"),
            expected=match.group("expected"),
            actual=match.group("actual"),
            step=int(step.group("step")) if step else None))
        if len(found) >= limit:
            break
    return tuple(found)


def localise(text: str, source: str, *, vcd: str = "", time: int | None = None,
             window_start: int | None = None, max_depth: int = 3) -> Finding | None:
    """Turn a testbench transcript into a localisation against ``source``.

    ``time`` is the waveform timestamp of the first reported mismatch. Callers
    that only know a testbench step must pass ``None``: a guess would attach the
    wrong values to the wrong cycle, which is worse than a hint without values.
    """
    observations = parse_observations(text)
    if not observations:
        return None
    first = observations[0]
    signals = parse_vcd(vcd) if vcd else {}
    return trace(first.signal, graph=assignments(source), signals=signals, time=time,
                 expected=first.expected, actual=first.actual, max_depth=max_depth,
                 window_start=window_start)


def hint(finding: Finding | None, *, max_statements: int = 4) -> str:
    """Render a localisation as a short block for a repair prompt.

    Replaces the raw transcript. Every line names a source line in the
    candidate, so the model looks at exactly the statements that feed the
    mismatched signal instead of re-reading the whole file.
    """
    if finding is None or not finding.cone:
        return ""
    head = f"WAVEFORM LOCALISATION for {finding.signal}"
    if finding.time is not None:
        head += f" at t={finding.time}"
    if finding.expected is not None or finding.actual is not None:
        head += f": expected {finding.expected} actual {finding.actual}"
    lines = [head + ". Statements that drive it, closest first:"]
    for index, assignment in enumerate(finding.cone[:max_statements]):
        text = f"- line {assignment.line}: {assignment.statement}"
        if index == 0 and finding.inputs:
            inputs = ", ".join(f"{name}={value}"
                               for name, value in sorted(finding.inputs.items()))
            text += f"   [{inputs}]"
        lines.append(text)
    return "\n".join(lines)
