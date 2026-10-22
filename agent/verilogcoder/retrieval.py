"""Stage 2b: the task-and-code retrieval graph (TCRG).

VerilogCoder builds this graph with an LLM over langchain and queries it with an
LLM-driven BFS tool. The structure it needs is the same one the planner already
gives us — subtasks, the signals each subtask touches, and the notes the problem
states about them — so this port builds the graph deterministically and queries
it with plain BFS. Same retrieval, no extra model round trip, which matters
because a round trip is ~20s of a 900s budget.

The graph itself is thirty lines of adjacency sets rather than networkx +
langchain: only add_node, add_edge and neighbours are used, and a dependency that
is missing on the laptop is not worth carrying.
"""
from __future__ import annotations

import re
from collections import deque


def _mentions(text: str, name: str) -> bool:
    return bool(re.search(rf"\b{re.escape(name)}\b", text or ""))


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.adjacent: dict[str, set[str]] = {}

    def add_node(self, name: str, **data) -> None:
        self.nodes.setdefault(name, {}).update(data)
        self.adjacent.setdefault(name, set())

    def add_edge(self, source: str, target: str, **data) -> None:
        self.add_node(source)
        self.add_node(target)
        self.adjacent[source].add(target)
        self.adjacent[target].add(source)

    def neighbours(self, name: str) -> set[str]:
        return self.adjacent.get(name, set())

    def __contains__(self, name: object) -> bool:
        return name in self.nodes

    def __len__(self) -> int:
        return len(self.nodes)


def build(plan: list[dict], entities: dict) -> Graph:
    """Nodes: subtasks, signals, notes. Edges: subtask->signal, subtask->next."""
    graph = Graph()
    for index, item in enumerate(plan):
        node = f"task:{item['id']}"
        graph.add_node(node, kind="task", content=item.get("content", ""),
                       source=item.get("source", ""))
        if index:
            graph.add_edge(f"task:{plan[index - 1]['id']}", node, kind="next")
    for signal in entities.get("signals") or ():
        name = signal.get("name", "")
        if not name:
            continue
        graph.add_node(f"signal:{name}", kind="signal", role=signal.get("role", "wire"),
                       note=signal.get("note", ""))
        for item in plan:
            haystack = f"{item.get('content', '')} {item.get('source', '')}"
            if _mentions(haystack, name):
                graph.add_edge(f"task:{item['id']}", f"signal:{name}", kind="uses")
    if entities.get("state_transitions"):
        graph.add_node("note:states", kind="note", text=entities["state_transitions"])
        for item in plan:
            haystack = f"{item.get('content', '')} {item.get('source', '')}"
            if _mentions(haystack, "state") or _mentions(haystack, "seq"):
                graph.add_edge(f"task:{item['id']}", "note:states", kind="notes")
    if entities.get("examples"):
        graph.add_node("note:examples", kind="note", text=entities["examples"])
        for item in plan:
            graph.add_edge(f"task:{item['id']}", "note:examples", kind="notes")
    return graph


def _describe(node: str, data: dict) -> str:
    name = node.split(":", 1)[-1]
    if data.get("kind") == "signal":
        note = data.get("note") or ""
        return f"- `{name}` ({data.get('role', 'wire')})" + (f": {note}" if note else "")
    if data.get("kind") == "note":
        return "- " + str(data.get("text", ""))[:240]
    return f"- subtask {name}: {data.get('content', '')[:160]}"


def query(graph: Graph, subtask_id: str, *, k: int = 1) -> str:
    """BFS ``k`` hops from one subtask and render what it reaches.

    Returns an empty string when the subtask touches nothing else, so callers
    never print an empty section into the prompt.
    """
    start = f"task:{subtask_id}"
    if start not in graph:
        return ""
    seen = {start}
    frontier = deque([(start, 0)])
    found: list[str] = []
    while frontier:
        node, depth = frontier.popleft()
        if depth >= k:
            continue
        for neighbour in graph.neighbours(node):
            if neighbour in seen:
                continue
            seen.add(neighbour)
            frontier.append((neighbour, depth + 1))
            if graph.nodes[neighbour].get("kind") != "task":
                found.append(_describe(neighbour, graph.nodes[neighbour]))
    return "\n".join(dict.fromkeys(found))
