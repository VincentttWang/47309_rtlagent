"""Dependency graph over SystemVerilog, and the k-level backtrace.

Ported from VerilogCoder's ``debug_graph_analyzer.get_k_control_signals`` and
``pyverilog`` dataflow edges. pyverilog cannot parse SystemVerilog, so the graph
is read from the same offline slang frontend the rest of the agent uses.

Edges: source signal -> target signal, plus condition signal -> target for the
assignments a conditional guards. That is what the repair stage needs: "which
signals could have made this output wrong".
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

_ASSIGN = {"AssignmentExpression", "NonblockingAssignmentExpression",
           "ContinuousAssignAssignment"}
_CONDITION = {"ConditionalStatement", "ConditionalPredicate"}
_LITERAL = re.compile(r"\d*\s*'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ_]+")
_KEYWORDS = {"if", "else", "case", "casez", "casex", "endcase", "begin", "end",
             "for", "while", "repeat", "always", "always_ff", "always_comb",
             "always_latch", "assign", "logic", "wire", "reg", "bit", "signed",
             "unsigned", "posedge", "negedge", "default", "unique", "priority"}


def base_name(reference: str) -> str:
    text = re.sub(r"\[[^\]]*\]", "", str(reference or "").strip())
    return text.split(".")[-1].strip()


def identifiers(text: str) -> tuple[str, ...]:
    cleaned = _LITERAL.sub(" ", str(text or ""))
    cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
    found: list[str] = []
    for token in re.findall(r"[A-Za-z_]\w*", cleaned):
        if token not in _KEYWORDS and token not in found:
            found.append(token)
    return tuple(found)


@dataclass
class Graph:
    edges: dict[str, dict[str, tuple[int, int]]] = field(default_factory=dict)
    lines: dict[str, tuple[int, int]] = field(default_factory=dict)

    def add(self, source: str, target: str, line: int) -> None:
        if not source or not target or source == target:
            return
        spans = self.edges.setdefault(source, {})
        low, high = spans.get(target, (line, line))
        spans[target] = (min(low, line), max(high, line))
        self._touch(source, line)
        self._touch(target, line)

    def _touch(self, name: str, line: int) -> None:
        low, high = self.lines.get(name, (line, line))
        self.lines[name] = (min(low, line), max(high, line))

    def predecessors(self, name: str) -> dict[str, tuple[int, int]]:
        return {source: spans[name] for source, spans in self.edges.items() if name in spans}

    def k_control_signals(self, targets: list[str], k: int
                          ) -> tuple[dict[str, tuple[int, int]], list[list[str]]]:
        """BFS ``k`` levels upstream. Mirrors DebugGraph.get_k_control_signals."""
        control: dict[str, tuple[int, int]] = {}
        levels: list[list[str]] = []
        frontier: deque[tuple[str, str]] = deque()
        for name in targets:
            name = base_name(name)
            frontier.append((name, name))
            control[name] = self.lines.get(name, (0, 0))
        for _ in range(max(0, k)):
            relations: list[str] = []
            next_frontier: deque[tuple[str, str]] = deque()
            while frontier:
                source, target = frontier.popleft()
                relations.append(f"{source}->{target}")
                if source not in control and target in self.edges.get(source, {}):
                    control[source] = self.edges[source][target]
                for parent in self.predecessors(source):
                    if parent in control or parent in _KEYWORDS:
                        continue
                    next_frontier.append((parent, source))
            frontier = next_frontier
            levels.append(relations)
            if not frontier:
                break
        return control, levels


def build(source: str) -> Graph:
    """Read assignments and guarded-assignment edges with the slang frontend."""
    graph = Graph()
    try:
        import pyslang as slang
    except ImportError:
        return graph
    if not source or len(source) > 65536 or "`" in source:
        return graph
    try:
        tree = slang.syntax.SyntaxTree.fromText(source)
    except Exception:  # noqa: BLE001 - an unparsable module has no graph
        return graph
    nodes: list = []
    try:
        tree.root.visit(lambda node: nodes.append(node))
    except Exception:  # noqa: BLE001
        return graph

    def span(node) -> tuple[int, int]:
        start = getattr(getattr(node, "sourceRange", None), "start", None)
        offset = getattr(start, "offset", 0)
        low = source.count("\n", 0, offset) + 1
        # The statement spans one line in the shapes we generate; keep it exact
        # by counting newlines in the printed text.
        return low, low + str(node).count("\n")

    assignments: list[tuple[object, str, tuple[str, ...], int]] = []
    for node in nodes:
        if node.kind.name not in _ASSIGN:
            continue
        left, right = getattr(node, "left", None), getattr(node, "right", None)
        if left is None or right is None:
            continue
        target = base_name(str(left))
        if not target:
            continue
        line, _ = span(node)
        assignments.append((node, target, identifiers(str(right)), line))
        for name in identifiers(str(right)):
            graph.add(name, target, line)

    # A conditional guards the assignments inside it: add the predicate as a
    # control source so the backtrace can reach the branch that chose the value.
    for node in nodes:
        if node.kind.name not in _CONDITION:
            continue
        predicate = getattr(node, "predicate", None) or getattr(node, "conditions", None)
        if predicate is None:
            continue
        names = identifiers(str(predicate))
        if not names:
            continue
        start = getattr(getattr(node, "sourceRange", None), "start", None)
        end = getattr(getattr(node, "sourceRange", None), "end", None)
        low, high = getattr(start, "offset", -1), getattr(end, "offset", -1)
        if low < 0 or high < low:
            continue
        for inner, target, _, line in assignments:
            inner_start = getattr(getattr(inner, "sourceRange", None), "start", None)
            offset = getattr(inner_start, "offset", -1)
            if low <= offset <= high:
                for name in names:
                    graph.add(name, target, line)
    return graph


def source_excerpt(source: str, start: int, end: int, *, pad: int = 4) -> str:
    """Lines ``start..end`` with ``pad`` lines of context, numbered."""
    rows = source.splitlines()
    low = max(1, start - pad)
    high = min(len(rows), end + pad)
    return "\n".join(f"{number:>4}: {rows[number - 1]}"
                     for number in range(low, high + 1))
