"""A described logic function, drawn as a graph, then computed instead of written.

A prose problem that describes pure combinational logic — "the heater is on when
mode is 1 and it is too cold; the fan runs whenever the heater or the aircon
runs, or when it is switched on manually" — is a boolean network written in
English. The model can read it but writes the RTL wrong in ways that are hard to
see: a reversed priority, a missing term, a width that silently truncates.

So the model does not write RTL here. It draws the network: one node per
operation, each carrying the sentence it came from. The script then evaluates the
network over every input combination, minimises each output, and emits the module
and the bench from that one truth table. The model never has a chance to make an
RTL mistake, and the artefact it does produce is small enough to read.

The graph is the same shape as the K-map path: model supplies data, script does
the algebra. What is different is where the data comes from — a K-map is printed,
a sentence is not, so every node has to point at the sentence it encodes and
every sentence has to be accounted for. A sentence nobody accounted for is a
refusal, not a guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from cxd_pipeline import boolmin, interface

# The operator table is the contract, and it is written the way the language is
# written rather than the way one problem happened to be worded. Every entry maps
# to an operator that exists in Verilog, plus the three shapes that come up in
# these problems all the time and are not single operators: a sum of minterms, a
# product of maxterms, and a priority encode. Nothing here is matched by string
# pattern on the model's answer — the model reads the table and picks one.
BITWISE = {"and", "or", "xor", "not", "nand", "nor", "xnor", "buf"}
REDUCE = {"and_reduce", "or_reduce", "xor_reduce",
          "nand_reduce", "nor_reduce", "xnor_reduce"}
LOGICAL = {"land", "lor", "lnot"}
ARITH = {"add", "sub", "mul", "div", "mod"}
SHIFT = {"shl", "shr", "sar"}
COMPARE = {"eq", "ne", "lt", "le", "gt", "ge"}
SELECT = {"mux"}
BUILD = {"sop", "pos"}            # sum of minterms, product of maxterms
ENCODE = {"prio"}
# Bit assembly changes the width of its result, which is why it cannot take part
# in the truth-table pass below: the minimiser asks "for this input combination,
# is this output bit 1", and a concatenation's output bit is somebody's input
# bit. These are emitted as themselves, like arithmetic and shifts are. 042 and
# 044 fell out of this path entirely for the lack of them — both went back to the
# model, which wrote `{24{in[7]}, in}` and `(a | b)` for a logical OR.
ASSEMBLY = {"concat", "replicate", "slice"}

OPS = (BITWISE | REDUCE | LOGICAL | ARITH | SHIFT | COMPARE | SELECT
       | BUILD | ENCODE | ASSEMBLY)
UNARY = ({"not", "buf", "lnot", "and_reduce", "or_reduce", "xor_reduce",
          "nand_reduce", "nor_reduce", "xnor_reduce", "prio"})
# Only these keep a truth table small enough to minimise into an expression. A
# shift or an addition is emitted as itself: its sum of products is unreadable.
TABLEABLE = BITWISE | BUILD | LOGICAL | REDUCE

MAX_BITS = 12          # 4096 rows: exhaustive, and small enough to minimise

LOGIC_PROMPT = """The problem below describes a combinational circuit in words. Do not
write SystemVerilog. Draw the circuit as a graph instead: one node per operation,
each node pointing at the sentence it comes from.

[Problem]
{spec}

[Output]
{{"kind": "logic",
  "nodes": [
    {{"id": "n1", "op": "and", "args": ["mode", "too_cold"], "quote": "<sentence>"}},
    {{"id": "n2", "op": "or", "args": ["n1", "fan_on"], "quote": "<sentence>"}}],
  "outputs": {{"heater": "n1", "fan": "n2"}},
  "sentences": [{{"text": "<a sentence of the problem>", "used_by": ["n1"]}}]}}

[Operators]
Pick the one that means what the sentence means. The bracket is the Verilog
operator it turns into; do not invent a name that is not here.
- whole value: and [&]  or [|]  xor [^]  not [~]  nand [~&]  nor [~|]  xnor [~^]  buf
- reduce to one bit: and_reduce [&a]  or_reduce [|a]  xor_reduce [^a]
  nand_reduce [~&a]  nor_reduce [~|a]  xnor_reduce [~^a]
- truthiness to one bit: land [&&]  lor [||]  lnot [!]
- arithmetic: add [+]  sub [-]  mul [*]  div [/]  mod [%]
- shift: shl [<<]  shr [>>]  sar [>>>]
- compare, one bit: eq [==]  ne [!=]  lt [<]  le [<=]  gt [>]  ge [>=]
- choose: mux [sel ? then : else], args are sel, then-value, else-value
- how these problems are usually written: sop [sum of minterms: OR of AND terms]
  pos [product of maxterms: AND of OR clauses]
- locate a bit: prio [index of the highest set bit]
- join values: concat [{{a, b}}] takes two or more parts, most significant first,
  and its width is their widths added up; replicate [{{n{{a}}}}] repeats one value
  n times; slice [a[hi:lo]] takes a bit range out of a value. The count and the
  two bounds are plain numbers in args, not signals.

[Rules]
- args are input port names or node ids. A whole port is used as one value; for a
  single bit write port[3]. A negation is its own node with op not — a', ~a and !a
  are not arguments.
- outputs maps every output port to a node id. A port may not be left out.
- Every sentence of the problem must appear in "sentences" with the ids of the nodes
  it produced, or with [] and a reason in "note" when it states no logic (an
  example, a hint, a restatement). Copy the sentence verbatim.
- quote must be copied from the problem word for word.
- If the circuit needs an operation that is not in the table above, do not rename
  one: answer {{"kind": "none", "why": "<what it needs>"}}.
- One JSON object and nothing else.
"""


@dataclass
class Node:
    id: str
    op: str
    args: tuple[str, ...]
    quote: str = ""
    width: int = 0            # filled in by _annotate_widths, before evaluation


@dataclass
class Logic:
    nodes: dict[str, Node]
    order: tuple[str, ...]              # topological order
    outputs: dict[str, str]             # port -> node id
    sentences: tuple[dict, ...] = ()
    assumed: tuple[str, ...] = ()

    def summary(self) -> str:
        return (f"{len(self.nodes)} nodes, {len(self.outputs)} outputs: "
                + ", ".join(self.outputs))


def _flat(text: str) -> str:
    return " ".join((text or "").split()).lower()


def quote_appears(quote: str, prompt: str) -> bool:
    body = _flat(quote)
    if len(body) < 12:
        return False
    return body in _flat(prompt)


def sentences_of(prompt: str) -> list[str]:
    """The problem's sentences, as the coverage check counts them.

    Wrapped prose is split at full stops rather than at line ends, because the
    problems wrap at 70 columns and a sentence routinely spans three lines.
    """
    # The preamble and the port list are not requirements. "I would like you to
    # implement a module named TopModule with the following interface" is the
    # same sentence in every problem, and asking the model to copy it back is
    # noise: 005 spent a whole retry on exactly that.
    lines = (prompt or "").splitlines()
    last_port = max((index for index, line in enumerate(lines)
                     if re.match(r"\s*-\s*(input|output|inout)\b", line)), default=-1)
    kept = [line for line in lines[last_port + 1:]
            if not re.match(r"\s*-\s*(input|output|inout)\b", line)]
    body = " ".join(" ".join(kept).split())
    parts = [part.strip() for part in re.split(r"(?<=[.:;])\s+", body) if part.strip()]
    return [part for part in parts if len(part) >= 24]


def _width(name: str, ports: tuple[interface.Port, ...]) -> int:
    for port in ports:
        if port.name == name:
            return port.width
    return 0


def parse(payload, ports: tuple[interface.Port, ...], prompt: str
          ) -> tuple[Logic | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["the reply is not a JSON object"]
    if str(payload.get("kind") or "").strip().lower() != "logic":
        return None, [f"kind is {payload.get('kind')!r}, not logic"]

    inputs = {port.name: port.width for port in ports if port.direction == "input"}
    outputs = {port.name: port.width for port in ports if port.direction == "output"}
    problems: list[str] = []

    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return None, ["nodes are missing"]

    nodes: dict[str, Node] = {}
    for index, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            problems.append(f"node {index} is not an object")
            continue
        node_id = str(item.get("id") or "").strip()
        op = str(item.get("op") or "").strip().lower()
        args = item.get("args")
        quote = str(item.get("quote") or "").strip()
        if not node_id or node_id in nodes:
            problems.append(f"node {index} has no id or repeats one")
            continue
        if op not in OPS:
            problems.append(f"node {node_id}: op {op!r} is not one of "
                            f"{' '.join(sorted(OPS))}")
            continue
        if not isinstance(args, list) or not args:
            problems.append(f"node {node_id}: args are missing")
            continue
        names = tuple(str(arg).strip() for arg in args)
        if op in UNARY and len(names) != 1:
            problems.append(f"node {node_id}: {op} takes one argument")
            continue
        if op == "mux" and len(names) != 3:
            problems.append(f"node {node_id}: mux takes sel, then, else")
            continue
        if op in {"and", "or", "xor", "nand", "nor", "xnor"} and len(names) < 2:
            problems.append(f"node {node_id}: {op} takes at least two arguments")
            continue
        if op == "concat" and len(names) < 2:
            problems.append(f"node {node_id}: concat takes at least two parts")
            continue
        if op == "replicate" and (len(names) != 2 or not names[1].isdigit()
                                  or int(names[1]) < 1):
            problems.append(f"node {node_id}: replicate takes a value and a count")
            continue
        if op == "slice" and (len(names) != 3 or not names[1].isdigit()
                              or not names[2].isdigit()
                              or int(names[2]) > int(names[1])):
            problems.append(f"node {node_id}: slice takes a value, then hi and lo")
            continue
        if not quote or not quote_appears(quote, prompt):
            problems.append(f"node {node_id}: the quote does not appear in the problem")
            continue
        nodes[node_id] = Node(id=node_id, op=op, args=names, quote=quote)

    if not nodes:
        return None, problems[:6] or ["no usable node"]

    _expand_negations(nodes, inputs)

    # Resolve operands: a port, a bit select, or another node.
    for node in nodes.values():
        for arg in node.args:
            base = arg.split("[", 1)[0]
            if base in nodes:
                continue
            if base.isdigit() and node.op in ASSEMBLY:
                continue          # a replicate count or a slice bound, not a signal
            if base in inputs:
                if "[" in arg:
                    bit = re.findall(r"\[(\d+)\]", arg)
                    if not bit or not 0 <= int(bit[0]) < inputs[base]:
                        problems.append(f"node {node.id}: {arg} is out of range")
                continue
            problems.append(f"node {node.id}: {arg} is neither a port nor a node")

    order = _topological(nodes)
    if order is None:
        problems.append("the graph has a cycle")
    else:
        # Every node gets the width of the value it produces. Concatenation and
        # replication are the only ways a width grows, and the evaluator has to
        # know before it can assemble anything.
        _annotate_widths(nodes, order, {**inputs, **outputs})

    raw_out = payload.get("outputs")
    mapping: dict[str, str] = {}
    if not isinstance(raw_out, dict):
        problems.append("outputs are missing")
    else:
        for name in outputs:
            target = str(raw_out.get(name) or "").strip()
            if not target:
                problems.append(f"output {name} is not driven by any node")
            elif target not in nodes:
                problems.append(f"output {name} points at {target!r}, which is not a node")
            else:
                mapping[name] = target
        for extra in set(raw_out) - set(outputs):
            problems.append(f"outputs mention {extra!r}, which is not an output port")

    sentences = payload.get("sentences")
    if not isinstance(sentences, list):
        problems.append("sentences are missing: every sentence has to be accounted for")
        sentences = []
    else:
        required = sentences_of(prompt)
        seen = " ".join(_flat(str(item.get("text") or ""))
                        for item in sentences if isinstance(item, dict))
        missing = [text for text in required if _flat(text)[:60] not in seen]
        if missing:
            problems.append(f"{len(missing)} sentence(s) were not accounted for, "
                            f"first: {missing[0][:60]!r}")

    if problems:
        return None, problems[:6]
    return Logic(nodes=nodes, order=order, outputs=mapping,
                 sentences=tuple(sentences)), []


def _expand_negations(nodes: dict[str, Node], inputs: dict[str, int]) -> None:
    """Rewrite ``a'``, ``~a`` and ``!a`` as a ``not`` node.

    The first real attempt at a problem wrote ``["a'", "b'", "c", "d'"]``: correct
    logic, wrong notation. Refusing that costs a whole retry, and the retry is
    where the model started improvising, so the notation is accepted here instead.
    The implicit node borrows the quote of the node that used it — the sentence is
    already accounted for by its parent.
    """
    for node in list(nodes.values()):
        expanded = []
        for arg in node.args:
            base_text, negated = arg, False
            if arg.endswith("'") and len(arg) > 1:
                base_text, negated = arg[:-1], True
            elif arg[:1] in {"~", "!"}:
                base_text, negated = arg[1:], True
            if not negated:
                expanded.append(arg)
                continue
            base = base_text.split("[", 1)[0]
            if base not in inputs and base not in nodes:
                expanded.append(arg)          # left for the error message
                continue
            created = "not@" + base_text
            if created not in nodes:
                nodes[created] = Node(id=created, op="not", args=(base_text,),
                                      quote=node.quote)
            expanded.append(created)
        node.args = tuple(expanded)


def _topological(nodes: dict[str, Node]) -> tuple[str, ...] | None:
    """Node ids in dependency order, or ``None`` when the graph is cyclic."""
    seen: dict[str, int] = {}

    def visit(node_id: str, trail: set[str]) -> bool:
        if seen.get(node_id) == 2:
            return True
        if node_id in trail:
            return False
        trail.add(node_id)
        for arg in nodes[node_id].args:
            base = arg.split("[", 1)[0]
            if base in nodes and not visit(base, trail):
                return False
        trail.discard(node_id)
        seen[node_id] = 2
        order.append(node_id)
        return True

    order: list[str] = []
    for node_id in nodes:
        if not visit(node_id, set()):
            return None
    return tuple(order)


# --- widths -----------------------------------------------------------------


_ONE_BIT = {"eq", "ne", "lt", "le", "gt", "ge", "land", "lor", "lnot",
            "and_reduce", "or_reduce", "xor_reduce",
            "nand_reduce", "nor_reduce", "xnor_reduce"}

# One-bit results that read their operand as a whole value rather than bit by
# bit. They are evaluated at the operand's width, not the result's.
TRUTHY = {"land", "lor", "lnot"}


def _arg_width(arg: str, widths: dict[str, int]) -> int:
    if "[" in arg:
        return 1                  # a single bit select
    return widths.get(arg.split("[", 1)[0], 1)


def _width_of(node: Node, widths: dict[str, int]) -> int:
    """The width of the value this node produces, from its operands' widths."""
    if node.op == "concat":
        return sum(_arg_width(arg, widths) for arg in node.args if not arg.isdigit())
    if node.op == "replicate":
        return int(node.args[1]) * _arg_width(node.args[0], widths)
    if node.op == "slice":
        return int(node.args[1]) - int(node.args[2]) + 1
    if node.op in _ONE_BIT:
        return 1
    if node.op == "prio":
        widest = max((_arg_width(arg, widths) for arg in node.args), default=1)
        return max(1, (widest - 1).bit_length())
    if node.op == "mux":
        return max((_arg_width(arg, widths) for arg in node.args[1:]), default=1)
    return max((_arg_width(arg, widths) for arg in node.args), default=1)


def _annotate_widths(nodes: dict[str, Node], order: tuple[str, ...],
                     widths: dict[str, int]) -> None:
    for node_id in order:
        node = nodes[node_id]
        node.width = _width_of(node, widths)
        widths[node_id] = node.width


# --- evaluation -------------------------------------------------------------


def _mask(width: int) -> int:
    return (1 << width) - 1


def _arg_value(arg: str, values: dict[str, int], stimulus: dict[str, int]) -> int:
    if "[" in arg:
        base, rest = arg.split("[", 1)
        bit = int(re.findall(r"\d+", rest)[0])
        source = values[base] if base in values else stimulus[base]
        return (source >> bit) & 1
    if arg in values:
        return values[arg]
    return stimulus[arg]


def _operand_width(node: Node, widths: dict[str, int], local: dict[str, int]) -> int:
    """The width of the widest operand, ignoring the width of the result.

    ``_node_width`` answers "how wide is the value this node produces", which is
    one bit for a reduction and comparisons. That is the right answer for the
    result and the wrong one for the operand: ``and_reduce`` of an 8-bit port has
    to see all eight bits, and masking the operand down to a single bit turned
    every reduction into "keep bit 0". 025 (even parity = XOR of 8 bits) shipped
    ``assign parity = in[0];`` and 051 shipped ``assign out_and = in[0];`` from
    exactly this, each passing its own bench because the bench came from the same
    wrong evaluation.
    """
    width = 1
    for arg in node.args:
        if "[" in arg:
            continue
        base = arg.split("[", 1)[0]
        if base in widths:
            width = max(width, widths[base])
        elif base in local:
            width = max(width, local[base])
    return max(1, width)


def _assemble(node: Node, values: dict[str, int], stimulus: dict[str, int],
              widths: dict[str, int], local_width: dict[str, int]) -> int:
    """Concatenation, replication and slicing: width arithmetic on whole values.

    These are the only nodes whose width is not their widest operand's, so the
    evaluator reads the annotated width instead of deriving one.
    """

    def value(arg: str) -> int:
        return _arg_value(arg, values, stimulus)

    def span(arg: str) -> int:
        if "[" in arg:
            return 1
        base = arg.split("[", 1)[0]
        return local_width.get(base) or widths.get(base, 1)

    if node.op == "concat":
        out = 0
        for arg in node.args:
            if arg.isdigit():
                continue
            piece = span(arg)
            out = (out << piece) | (value(arg) & _mask(piece))
        return out
    if node.op == "replicate":
        count, source = int(node.args[1]), node.args[0]
        piece = span(source)
        value_of = value(source) & _mask(piece)
        out = 0
        for _ in range(count):
            out = (out << piece) | value_of
        return out
    if node.op == "slice":
        hi, lo = int(node.args[1]), int(node.args[2])
        return (value(node.args[0]) >> lo) & _mask(hi - lo + 1)
    raise ValueError(node.op)


def _apply(op: str, args: list[int], width: int) -> int:
    mask = _mask(width)
    if op in {"and", "nand"}:
        out = args[0]
        for value in args[1:]:
            out &= value
        return ~out & mask if op == "nand" else out & mask
    if op in {"or", "nor"}:
        out = args[0]
        for value in args[1:]:
            out |= value
        return ~out & mask if op == "nor" else out & mask
    if op in {"xor", "xnor"}:
        out = args[0]
        for value in args[1:]:
            out ^= value
        return ~out & mask if op == "xnor" else out & mask
    if op in {"sop", "pos"}:
        # A sum of minterms is an OR of terms; a product of maxterms is an AND of
        # clauses. Named for the shape the problem is written in, not a new gate.
        out = args[0]
        for value in args[1:]:
            out = (out | value) if op == "sop" else (out & value)
        return out & mask
    if op == "not":
        return ~args[0] & mask
    if op == "buf":
        return args[0] & mask
    if op == "add":
        return (args[0] + args[1]) & mask
    if op == "sub":
        return (args[0] - args[1]) & mask
    if op == "mul":
        return (args[0] * args[1]) & mask
    if op == "shl":
        return (args[0] << args[1]) & mask
    if op == "shr":
        return (args[0] >> args[1]) & mask
    if op == "eq":
        return int(args[0] == args[1])
    if op == "ne":
        return int(args[0] != args[1])
    if op in {"lt", "le", "gt", "ge"}:
        return int({"lt": args[0] < args[1], "le": args[0] <= args[1],
                    "gt": args[0] > args[1], "ge": args[0] >= args[1]}[op])
    if op == "and_reduce":
        return int((args[0] & mask) == mask)
    if op == "or_reduce":
        return int((args[0] & mask) != 0)
    if op == "xor_reduce":
        return bin(args[0] & mask).count("1") & 1
    if op == "mux":
        return args[1] if args[0] else args[2]
    if op in {"land", "lor"}:
        values = [bool(arg & mask) for arg in args]
        return int(all(values) if op == "land" else any(values))
    if op == "lnot":
        return int(not (args[0] & mask))
    if op == "div":
        return (args[0] // args[1]) & mask if args[1] else 0
    if op == "mod":
        return (args[0] % args[1]) & mask if args[1] else 0
    if op == "sar":
        signed = args[0] - (1 << width) if args[0] >> (width - 1) else args[0]
        return (signed >> args[1]) & mask
    if op == "nand_reduce":
        return int((args[0] & mask) != mask)
    if op == "nor_reduce":
        return int((args[0] & mask) == 0)
    if op == "xnor_reduce":
        return int(bin(args[0] & mask).count("1") % 2 == 0)
    if op == "prio":
        # The mask belongs to the result, not the operand: prio(8) on a 4-bit
        # input is 3 even though 3 fits in two bits.
        value = args[0]
        return value.bit_length() - 1 if value else 0
    raise ValueError(op)


def _node_width(node: Node, widths: dict[str, int], local: dict[str, int]) -> int:
    """The width of the widest operand: a bitwise op does not widen a value."""
    width = _operand_width(node, widths, local)
    if node.op in {"eq", "ne", "lt", "le", "gt", "ge", "land", "lor", "lnot",
                   "and_reduce", "or_reduce", "xor_reduce",
                   "nand_reduce", "nor_reduce", "xnor_reduce"}:
        return 1
    if node.op == "prio":
        return max(1, (width - 1).bit_length())
    if node.op == "mux":
        # sel, then, else: the width comes from the two data arms
        width = 1
        for arg in node.args[1:]:
            base = arg.split("[", 1)[0]
            if "[" not in arg and base in widths:
                width = max(width, widths[base])
        return width
    if node.op in {"add", "sub", "mul", "div", "mod", "shl", "shr", "sar"}:
        # Arithmetic keeps the width the problem declared. A 4-bit adder that
        # wraps is what "truncated to four bits on overflow" asks for, so the
        # truth table must wrap too. 009 still needs more room than its operands
        # give it — three 1-bit terms summing to 0..3 — and gets it from the
        # output port width, applied when the value is read out.
        return width
    return width


def _carry_width(node: Node, node_id: str, graph: Logic,
                 widths: dict[str, int], local: dict[str, int]) -> int:
    """How wide a reduction or an arithmetic node must be evaluated.

    Two shapes need more room than their own result width:

    * a reduction has to see every bit it reduces — ``and_reduce`` of an 8-bit
      port is one bit wide and must still be handed all eight bits;
    * an arithmetic chain has to carry: 009's popcount is ``out[0] + out[1] +
      out[2]`` over three 1-bit inputs, whose result is 3 and needs two bits,
      and the problem gave it a two-bit output port for exactly that reason.

    Both take the wider of the operand widths and the width of the output port
    the node feeds. A 4-bit adder keeps its 4-bit operand width, so the wrap the
    problem asks for still happens.
    """
    width = _operand_width(node, widths, local)
    for name, target in graph.outputs.items():
        if target == node_id:
            width = max(width, widths.get(name, 1))
    return width


def evaluate(graph: Logic, ports: tuple[interface.Port, ...]
             ) -> tuple[list[dict], list[dict]]:
    """Every input combination -> every output. ``(stimuli, values)``."""
    inputs = [port for port in ports if port.direction == "input"]
    widths = {port.name: port.width for port in ports}
    total = sum(port.width for port in inputs)
    if total > MAX_BITS:
        return [], []
    stimuli, values = [], []
    for index in range(1 << total):
        cursor = total
        stimulus = {}
        for port in inputs:
            cursor -= port.width
            stimulus[port.name] = (index >> cursor) & _mask(port.width)
        local: dict[str, int] = {}
        local_width: dict[str, int] = {}
        for node_id in graph.order:
            node = graph.nodes[node_id]
            if node.op in ASSEMBLY:
                # Its args include plain numbers, so it cannot go through
                # _arg_value; and its width grows, so _node_width does not
                # describe it either. Both answers are known from the annotation.
                local[node_id] = _assemble(node, local, stimulus, widths, local_width)
                local_width[node_id] = node.width
                continue
            width = _node_width(node, widths, local)
            args = [_arg_value(arg, local, stimulus) for arg in node.args]
            if node.op in REDUCE or node.op in ARITH or node.op in TRUTHY:
                # All three must see every bit of their operand even though
                # their own result is one bit. `lor` masked with the result
                # width turned `a || b` into `a[0] || b[0]`: 044's truth table
                # said out_or_logical was 0 for a=0, b=2 and the module said 1.
                local[node_id] = _apply(node.op, args,
                                        _carry_width(node, node_id, graph, widths, local))
            else:
                local[node_id] = _apply(node.op, args, width)
            local_width[node_id] = width
        values.append({name: local[target] & _mask(widths.get(name, 1))
                       for name, target in graph.outputs.items()})
        stimuli.append(stimulus)
    return stimuli, values


def all_tableable(graph: Logic) -> bool:
    """Can the whole network be written as a sum of products a person can read?"""
    return all(node.op in TABLEABLE for node in graph.nodes.values())


def _minimised_sop(graph: Logic, ports: tuple[interface.Port, ...],
                   values: list[dict]) -> dict[str, str]:
    """Each output bit as a minimised sum of products over the input bit names."""
    inputs = [port for port in ports if port.direction == "input"]
    names, widths = [], []
    for port in inputs:
        for bit in range(port.width - 1, -1, -1):
            names.append(port.name if port.width == 1 else f"{port.name}[{bit}]")
        widths.append(port.width)
    total = sum(widths)
    widths_by_name = {port.name: port.width for port in ports}
    result = {}
    for name, _target in graph.outputs.items():
        width = widths_by_name.get(name, 1)
        lanes = []
        for bit in range(width - 1, -1, -1):
            ones = {index for index, row in enumerate(values) if (row[name] >> bit) & 1}
            if not ones:
                lanes.append("1'b0")
                continue
            if len(ones) == (1 << total):
                lanes.append("1'b1")
                continue
            primes = boolmin.prime_implicants(ones, set(), total)
            cover = boolmin.minimum_cover(primes, ones, total)
            lanes.append(" | ".join(boolmin.render(item, names) for item in cover))
        result[name] = lanes[0] if width == 1 else "{" + ", ".join(lanes) + "}"
    return result


def expressions(graph: Logic, ports: tuple[interface.Port, ...],
                stimuli: list[dict], values: list[dict]) -> dict[str, str]:
    """One expression per output port: the shorter of the SOP and the operator chain.

    Both describe the same function, so the choice is readability and nothing
    else. The minimised sum of products is what the problem usually asks for and
    wins whenever it is compact. It is not compact for a reduction: ``and_reduce``
    over an 8-bit port minimises to a 128-term SOP where the drawn network was
    one operator, and 025 lost its whole line to a 4000-character expression. The
    chain is the same function written as it was drawn, so the shorter text is
    taken and the bench — which comes from the truth table, not from the text —
    still decides whether either is right.
    """
    chain = {name: _render_node(graph, target, ports) for name, target in graph.outputs.items()}
    if not all_tableable(graph):
        return chain
    sop = _minimised_sop(graph, ports, values)
    return {name: sop.get(name, chain[name])
            if len(sop.get(name, "")) <= len(chain[name]) else chain[name]
            for name in chain}


_GATE = {"and": "&", "or": "|", "xor": "^", "nand": "&", "nor": "|", "xnor": "^"}


def _render_node(graph: Logic, node_id: str, ports: tuple[interface.Port, ...]) -> str:
    node = graph.nodes[node_id]
    args = []
    for arg in node.args:
        base = arg.split("[", 1)[0]
        args.append(_render_node(graph, base, ports) if base in graph.nodes else arg)
    if node.op in _GATE:
        # ``a xor b`` and ``~(a xno b)`` are what the operator table is called in
        # prose, not what Verilog calls them. The chain is only used when it is
        # shorter than the minimised sum of products, so a word spelling here
        # reached the delivered file: 012 shipped ``~(a xno b)``.
        symbol = _GATE[node.op]
        joined = f" {symbol} ".join(args)
        if node.op in {"nand", "nor", "xnor"}:
            return f"~({joined})"
        return f"({joined})"
    if node.op in {"sop", "pos"}:
        sign = " | " if node.op == "sop" else " & "
        return "(" + sign.join(args) + ")"
    if node.op == "concat":
        return "{" + ", ".join(args) + "}"
    if node.op == "replicate":
        return "{" + node.args[1] + "{" + args[0] + "}}"
    if node.op == "slice":
        return f"{args[0]}[{node.args[1]}:{node.args[2]}]"
    if node.op == "not":
        return f"~{args[0]}"
    if node.op == "buf":
        return args[0]
    if node.op == "mux":
        return f"({args[0]} ? {args[1]} : {args[2]})"
    if node.op in {"add", "sub", "mul"}:
        sign = {"add": "+", "sub": "-", "mul": "*"}[node.op]
        return f"({args[0]} {sign} {args[1]})"
    if node.op in {"shl", "shr"}:
        sign = "<<" if node.op == "shl" else ">>"
        return f"({args[0]} {sign} {args[1]})"
    if node.op in {"eq", "ne", "lt", "le", "gt", "ge"}:
        sign = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}[node.op]
        return f"({args[0]} {sign} {args[1]})"
    if node.op == "and_reduce":
        return f"(&{args[0]})"
    if node.op == "or_reduce":
        return f"(|{args[0]})"
    if node.op == "xor_reduce":
        return f"(^{args[0]})"
    if node.op == "nand_reduce":
        return f"(~&{args[0]})"
    if node.op == "nor_reduce":
        return f"(~|{args[0]})"
    if node.op == "xnor_reduce":
        return f"(~^{args[0]})"
    if node.op == "land":
        return "(" + " && ".join(args) + ")"
    if node.op == "lor":
        return "(" + " || ".join(args) + ")"
    if node.op == "lnot":
        return f"(!{args[0]})"
    if node.op in {"div", "mod"}:
        sign = "/" if node.op == "div" else "%"
        return f"({args[0]} {sign} {args[1]})"
    if node.op == "sar":
        return f"($signed({args[0]}) >>> {args[1]})"
    if node.op == "prio":
        name = args[0]
        width = next(port.width for port in ports if port.name == name)
        out = max(1, (width - 1).bit_length())
        chain = f"{out}'d0"
        for bit in range(1, width):
            chain = f"{name}[{bit}] ? {out}'d{bit} : {chain}"
        return f"({chain})"
    raise ValueError(node.op)


def module(graph: Logic, ports: tuple[interface.Port, ...],
           stimuli: list[dict], values: list[dict], top: str = "TopModule") -> str:
    """The design, written from the computed expressions — no model in the loop."""
    exprs = expressions(graph, ports, stimuli, values)
    if not exprs:
        return ""
    lines = [interface.canonical(ports, top)]
    for port in ports:
        if port.direction != "output":
            continue
        expression = exprs.get(port.name)
        if not expression:
            return ""
        lines.append(f"  assign {port.name} = {expression};")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def bench(graph: Logic, ports: tuple[interface.Port, ...],
          stimuli: list[dict], values: list[dict], top: str = "TopModule") -> str:
    from cxd_pipeline import tablebench

    inputs = [port for port in ports if port.direction == "input"]
    outputs = [port for port in ports if port.direction == "output"]
    return tablebench.render_cases(list(zip(stimuli, values)), inputs, outputs, top)


def reduced_spec(graph: Logic, prompt: str, ports: tuple[interface.Port, ...],
                 stimuli: list[dict], values: list[dict]) -> str:
    """The problem with the sentences that were drawn replaced by the result.

    This is what the writer would be given if the graph were used as a hint
    rather than as the design: three sentences of English become one line of
    logic, and the sentences nobody drew stay exactly as they were.
    """
    exprs = expressions(graph, ports, stimuli, values)
    covered = [_flat(node.quote) for node in graph.nodes.values()]
    kept = []
    for sentence in re.split(r"(?<=\.)\s+", " ".join(prompt.split())):
        body = _flat(sentence)
        if any(body and (body in quote or quote in body) for quote in covered):
            continue
        kept.append(sentence)
    body = " ".join(kept).strip()
    lines = [body, "", "[Logic extracted from the description]"]
    lines += [f"{name} = {exprs[name]}" for name in exprs]
    return "\n".join(lines)
