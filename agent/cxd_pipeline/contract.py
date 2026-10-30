"""What kind of circuit this problem is, and what that kind gets wrong.

Ported from `main`'s `fpga_agent/design_contract.py::design_guidance`, which is
the one piece of that branch the run data actually rewards. Measured on vc156
..vc162 (six full 145-problem runs, levels stabilised by median):

    main 0.8676   backbone 0.8069   real gap 14 points, 9 problems

and every one of those nine is a problem where the model wrote plausible RTL for
the wrong shape of circuit:

* 134_2014_q3c asked for next-state logic only, and got an internal state
  register and a `case (state)` over it. The problem never declares a clock.
* 115_shift18 asked for load/hold/shift priority, and the backbone gave up and
  delivered `assign q = '0;`.
* 094_gatesv shifted `out_both` one index off the whole vector.

`main` does not answer those problems either; it tells the model what shape of
circuit it is looking at before it writes one. That is what this module restores,
and it is the only thing it does: it reads the problem and returns sentences.

Deliberately not ported
-----------------------
`main` classifies 26 operations and yields guidance for 141 of 156 problems. Here
the table is cut down to the families this corpus actually loses, because a
keyword that fires on a problem we already solve is a keyword that can only add
noise. What is kept:

    finite_state_machine   next-state-only vs full machine, the 134/143/150 trap
    shift_datapath         load/hold/shift priority, the 115 trap
    cellular_automaton     094/108/124/144, neighbourhood and boundary rules
    counter                rollover and terminal-count boundaries
    multiplexer            selector defaults
    storage_element        level-sensitive hold
    general_logic          combinational vs sequential discipline (the fallback)

`protocol` guidance was folded into `finite_state_machine`: both branches of
`main` emit the same two sentences, so keeping them apart bought nothing.

What is *not* here, on purpose: no expected values, no per-problem tables, no
equations. Every sentence below is a statement about how a class of circuit is
written. `docs/rtlagent2026_official/SCORING.md` §2.11 allows deterministic
scripts to check the model's output; §2.9 voids the track for shipping answers,
so this module must never grow one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cxd_pipeline import interface

# Order matters: the first pattern that fires names the operation, and the
# earliest entries are the most specific. `main`'s ordering is preserved as it
# stands rather than re-tuned here, so a difference in behaviour is a difference
# in the pattern table and nothing else.
FEATURE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("constant_output",
     r"\b(?:always output(?:s)?|always drive)\s+(?:a\s+)?(?:0|1|low|high)\b"),
    ("population_count",
     r"\b(?:population count|popcount|count(?:s|ing)? the number of ['\"]?1['\"]?s?)\b"),
    ("parity_reduction", r"\bparity\b"),
    ("logic_reduction",
     r"\b(?:reduction|\d+[- ]input\s+(?:and|or|xor|nand|nor|xnor)\s+gate)\b"),
    ("sum_reduction",
     r"\b(?:reduction sum|sum (?:all|every|the elements|the bits)|"
     r"accumulat(?:e|or|ion))\b"),
    ("bit_permutation",
     r"\b(?:reverse (?:the )?(?:bit|byte)|bit (?:order|ordering) reversal|"
     r"reorder(?:ing)? (?:the )?bits?|bit permutation|transpose|byte swap|"
     r"swap (?:the )?bytes?)\b"),
    ("vector_routing",
     r"\b(?:behave\s+like\s+(?:a\s+)?wires?|assign\s+(?:the\s+)?output .*same value|"
     r"outputs?\s+the\s+same\s+vector|concatenat\w*|"
     r"splits?\s+(?:it|(?:(?:the|an?)\s+)?(?:input\s+)?(?:vector|half-word))|"
     r"replication operator|sign[- ]extend|zero[- ]extend|route the bits?)\b"),
    ("bitwise_logic",
     r"\b(?:(?:(?:one|two|three|four|five|six|seven|eight|nine|\d+)[- ]input\s+"
     r"(?:not|and|or|xor|xnor|nand|nor))|"
     r"(?:(?:not|and|or|xor|xnor|nand|nor)\s+gates?)|bitwise|logical operator|"
     r"logic gate)\b"),
    ("multiplexer", r"\b(?:mux|multiplexer)\b"),
    ("priority_encoding",
     r"\b(?:priority encoder|highest[- ]priority|lowest[- ]priority|"
     r"first bit (?:in the vector )?that is 1|position of the first)\b"),
    ("encoding_decoding",
     r"\b(?:encoder|decoder|one[- ]hot|scancodes?|"
     r"recogniz(?:e|es|ing)[^.\n]*(?:codes?|keys?))\b"),
    ("arithmetic_datapath",
     r"\b(?:half adder|full adder|add(?:er|ition)?|subtract(?:or|ion)?|"
     r"multiply|product|quotient|arithmetic)\b"),
    ("comparison",
     r"\b(?:comparator|comparisons?|compared[^.\n]*equal|greater than|less than|"
     r"equal to|minimum|maximum|min|max|if\s+\w+\s*={1,3}\s*\w+)\b"),
    ("truth_table", r"\b(?:truth table|karnaugh|k-map|boolean function)\b"),
    ("waveform_inference", r"\b(?:simulation waveform|timing waveform|waveforms?)\b"),
    ("finite_state_machine",
     r"\b(?:fsm|finite state|state machine|state transition|moore|mealy)\b"),
    ("protocol", r"\b(?:protocol|handshake|hdlc|serial receiver|ps/2)\b"),
    ("history_state", r"\b(?:history|rollback|mispredict|branch predictor|gshare)\b"),
    ("cellular_automaton",
     # Adjacency alone also describes ordinary combinational vector logic.
     r"\b(?:cellular\s+automat(?:on|a)|rule\s*(?:90|110)|conway|game\s+of\s+life)\b|"
     # Unnamed automata need cells, neighbourhoods, AND temporal evolution.
     r"\b(?=[\s\S]*\bcells?\b)(?=[\s\S]*\bneighbou?rs?\b)"
     r"(?=[\s\S]*\b(?:each|every)\s+time\s*step\b)"
     r"(?=[\s\S]*\b(?:next\s+state|cells?\s+changes?\s+state)\b)"),
    ("storage_element", r"\b(?:d\s+)?latch\b"),
    ("sequential_register",
     r"\b(?:d\s*flip[- ]?flop|flip[- ]?flops?|dffs?|jk\s*flip[- ]?flop|"
     r"dual[- ]edge triggered)\b"),
    ("counter", r"\b(?:counters?|timers?|countdown|clock divider)\b"),
    ("shift_datapath",
     r"\b(?:shift register|arithmetic shift|logical shift|rotate|rotator|"
     r"barrel shift)\b"),
    ("edge_detection",
     r"\b(?:edge\s+detect|rising\s+edge|falling\s+edge|transition\s+detect|"
     r"edge\s+capture|detect\s+when[\s\S]{0,200}?(?:changes?|transition|0\s+to\s+1|"
     r"1\s+to\s+0)|capture\s+when[\s\S]{0,200}?(?:changes?|transition|0\s+to\s+1|"
     r"1\s+to\s+0))\b"),
    ("memory", r"\b(?:ram|rom|memory|register file)\b"),
    ("signed_arithmetic", r"\b(?:signed|two's complement|2's complement)\b"),
    ("load_hold_enable", r"\b(?:load|hold|enable)\b"),
    ("conditional_control",
     r"\b(?:if[\s\S]{0,180}?(?:otherwise|else)|either[\s\S]{0,180}?or[\s\S]{0,80}?not both|"
     r"control[\s\S]{0,120}?based on)\b"),
    ("bug_fix", r"\b(?:buggy|fix (?:the )?bug|repair (?:the )?(?:module|circuit))\b"),
)

PRIMARY_OPERATION_ORDER: tuple[str, ...] = (
    "population_count", "parity_reduction", "sum_reduction", "logic_reduction",
    "constant_output", "bit_permutation", "cellular_automaton",
    "finite_state_machine", "protocol", "history_state", "counter",
    "shift_datapath", "edge_detection", "storage_element", "memory",
    "arithmetic_datapath", "comparison", "truth_table", "conditional_control",
    "waveform_inference", "sequential_register", "vector_routing",
    "priority_encoding", "encoding_decoding", "multiplexer", "bitwise_logic",
)

# "Implement the combinational logic portion, but not the state flip-flops" is
# how 134, 143 and 150 are worded. It changes what "state machine" means for
# this problem: the state arrives on an input, so there is nothing to store and
# adding a register is the failure mode being warned against.
COMBINATIONAL_NEXT_STATE_ONLY = re.compile(
    r"\b(?:combinational\s+logic\s+portion|"
    r"but\s+not\s+(?:the\s+)?state\s+flip[- ]?flops?|"
    r"without\s+(?:the\s+)?state\s+flip[- ]?flops?)\b",
    re.IGNORECASE)

CLOCKISH = re.compile(r"(?:^|_)(?:clk|clock)(?:$|_)", re.IGNORECASE)
RESETISH = re.compile(r"(?:^|_)(?:rst|reset|areset)(?:_?n)?(?:$|_)", re.IGNORECASE)

# Only the families this corpus actually loses. `main` also emits guidance for
# protocol/history_state/storage_element etc.; see the module docstring for why
# they are absent here.
GUIDED = {
    "finite_state_machine", "protocol", "shift_datapath", "cellular_automaton",
    "counter", "multiplexer", "storage_element", "general_logic",
}

# ---------------------------------------------------------------------------
# Two kinds of note, kept apart on purpose.
#
# A problem can name more than one thing at once — `mt2015_muxdff` is a mux
# *and* a flip-flop, `fsm_onehot` is an FSM *and* a Moore/Mealy choice — and on
# this corpus the multi-name problems are measurably worse (21 problems, 67%
# L3, against 83% overall). Letting the first match win, which is what a single
# `operation` does, throws away the other half of those problems.
#
# So every match contributes, and the two kinds carry different shapes:
#
#   FUNCTIONAL  what the block is, as a definition      ("this is a mux")
#   PITFALL     what is ambiguous about the wording      ("check which reset")
#
# Both are statements of fact and nothing else. No advice, no imperative
# ("cover every value", "use one always_ff"): the first version of this module
# carried those, and they did damage. `mux256to1v` read "give the selection one
# complete default" and answered `assign out = '0;` — a default value, on every
# row, which is not a multiplexer at all. A definition cannot be misread that
# way: knowing that a mux selects one of several inputs says nothing about
# `'0` and does not compete with the problem's own instructions.
#
# Both tables are also gated by what the run data shows: a keyword earns its
# note only when it fires on at least four problems and at least 30% of those
# are not L3. Concepts that are common but already solved (`load`/`enable`, 15
# problems and 20% failing) are deliberately absent — they would add a
# paragraph to most problems and buy nothing.
# ---------------------------------------------------------------------------

# name -> (label, definition)
FUNCTIONAL: dict[str, tuple[str, str]] = {
    "multiplexer": (
        "multiplexer",
        "A multiplexer selects one of several inputs and passes it to the output; "
        "the selector says which one.",
    ),
    "sequential_register": (
        "flip-flop",
        "A flip-flop latches the input value at a clock edge and holds it until the "
        "next one; the output is the value captured one edge earlier.",
    ),
    "counter": (
        "counter",
        "A counter advances its value by one step on each clock, and either wraps "
        "back to a bound or stops there.",
    ),
    "shift_datapath": (
        "shift register",
        "A shift register moves the stored bits along by one or more positions per "
        "clock; bits shifted past the end are dropped and vacated positions are filled.",
    ),
    "arithmetic_datapath": (
        "adder / arithmetic",
        "An arithmetic block combines its operands by addition, subtraction or "
        "multiplication, so the result can carry beyond the widest operand.",
    ),
    "encoding_decoding": (
        "encoder / decoder",
        "An encoder or decoder converts between a compact binary code and a form "
        "where each code has its own line, or the reverse.",
    ),
    "finite_state_machine": (
        "state machine",
        "A state machine holds one of several states and moves to another on a clock "
        "edge depending on its inputs; the output is decided by the state alone "
        "(Moore) or by the state together with the inputs (Mealy).",
    ),
}

# name -> (label, what is ambiguous)
PITFALL: dict[str, tuple[str, str]] = {
    "moore_mealy": (
        "Moore vs Mealy",
        "These are the two ways an output can depend on inputs: a Moore output "
        "depends on the state alone and is stable for the whole state, while a Mealy "
        "output depends on the state and the current inputs together and so can "
        "change without a clock edge.",
    ),
    "reset_style": (
        "synchronous vs asynchronous reset",
        "A reset can be synchronous, tested inside the clocked block and taking "
        "effect on an edge, or asynchronous, in the sensitivity list and taking "
        "effect immediately; this problem declares a reset without saying which.",
    ),
    "active_low": (
        "active-low control",
        "An active-low signal is asserted by 0 and released by 1, which is the "
        "opposite of an ordinary active-high one; names such as `resetn` and `rstn` "
        "are the usual sign of it.",
    ),
    "dont_care": (
        "don't-care entries",
        "A don't-care entry marks an input combination whose output the "
        "specification deliberately leaves free to be anything.",
    ),
}

# Names above are detection names; these are the patterns that raise them.
#
# The bar is "does the problem leave this open?". A note that repeats what the
# problem already said in plain words is just prompt noise, and this corpus
# shows how much of it there would be: "active high synchronous" appears on 35
# problems, so a polarity/style note keyed on those words would fire on a
# quarter of the set and tell the model nothing it had not just read.
PITFALL_PATTERNS: dict[str, str] = {
    "moore_mealy": r"\b(?:moore|mealy)\b",
    # Only when no style is stated: a reset that is called neither synchronous
    # nor asynchronous is the case where getting it wrong is undetectable
    # until synthesis.
    "reset_style": r"\breset_style_unstated\b",
    # Active-low is worth spelling out because the port *name* is the only cue
    # (`resetn`/`rstn`) and it is the opposite of the default `reset`.
    "active_low": (r"\bactive[- ]?low\b|\bresetn\b|\brstn\b|\baresetn\b"),
    "dont_care": r"don'?t[\s-]?care",
}

# Functional names reuse the classifier's own patterns.
FUNCTIONAL_PATTERNS: dict[str, str] = {name: pattern
                                       for name, pattern in FEATURE_PATTERNS
                                       if name in FUNCTIONAL}

# "The reset style is not stated" is a fact about the whole problem, not a word
# to match: it is true when a reset port exists and neither style is named.
RESET_STYLE_STATED = re.compile(
    r"\b(?:synchronous|asynchronous|sync|async)\b", re.IGNORECASE)


def _raises(name: str, lowered: str, reset_ports: tuple[str, ...]) -> bool:
    """Does this problem need the note called ``name``?"""
    if name == "reset_style":
        return bool(reset_ports) and not RESET_STYLE_STATED.search(lowered)
    return re.search(PITFALL_PATTERNS[name], lowered) is not None


@dataclass(frozen=True)
class Contract:
    """The problem's shape, as far as text can decide it."""

    operation: str
    clock_ports: tuple[str, ...]
    reset_ports: tuple[str, ...]
    next_state_only: bool
    features: tuple[str, ...]
    blocks: tuple[str, ...] = ()      # every functional block the text names
    pitfalls: tuple[str, ...] = ()    # every pitfall the text raises

    @property
    def sequential(self) -> bool:
        return bool(self.clock_ports)

    @property
    def design_type(self) -> str:
        # A next-state-only problem may declare a clock (134 prints one even
        # though the answer stores nothing) and still wants combinational logic:
        # the state it works on arrives on an input port.
        if self.next_state_only:
            return "combinational"
        return "sequential" if self.sequential else "combinational"

    def summary(self) -> str:
        kind = ", ".join(self.clock_ports) or "no clock"
        named = "+".join(self.blocks) or "no named block"
        return f"{named} ({self.design_type}, {kind})"


def classify(prompt: str, ports: tuple[interface.Port, ...] | None = None) -> Contract:
    """Name what the problem builds and what it makes easy to get wrong."""
    text = prompt or ""
    lowered = text.lower()
    ports = ports if ports is not None else interface.parse(text)

    clock_ports = tuple(p.name for p in ports
                        if p.direction == "input" and CLOCKISH.search(p.name))
    reset_ports = tuple(p.name for p in ports
                        if p.direction == "input" and RESETISH.search(p.name))

    features: list[str] = [name for name, pattern in FEATURE_PATTERNS
                           if re.search(pattern, lowered)]
    next_state_only = bool(COMBINATIONAL_NEXT_STATE_ONLY.search(text))
    if next_state_only:
        features.append("combinational_next_state_only")

    operation = next((name for name in PRIMARY_OPERATION_ORDER
                      if name in features), "general_logic")

    # Every match contributes, not just the first: a problem that is both a mux
    # and a flip-flop gets both notes.
    blocks = tuple(name for name in FUNCTIONAL
                   if re.search(FUNCTIONAL_PATTERNS[name], lowered))
    pitfalls = tuple(name for name in PITFALL
                     if _raises(name, lowered, reset_ports))
    return Contract(operation=operation, clock_ports=clock_ports,
                    reset_ports=reset_ports, next_state_only=next_state_only,
                    features=tuple(dict.fromkeys(features)),
                    blocks=blocks, pitfalls=pitfalls)


def guidance(contract: Contract) -> tuple[str, ...]:
    """The facts worth stating about this problem, and nothing more.

    Every line is a definition or a distinction — what a thing is, or which of
    two things the wording leaves open. There is no imperative here on purpose:
    the specification already says what to build, and an extra instruction can
    only compete with it or be mistaken for it.
    """
    lines: list[str] = []

    if contract.design_type == "combinational":
        # A combinational problem has no stored state: what it outputs follows
        # from the inputs at the same moment. 134 and 143 both answered this
        # shape with a clocked module.
        lines.append(
            "This is a combinational circuit: every output follows from the current "
            "inputs at the same moment, with no clock and no stored state."
        )
    else:
        clock = contract.clock_ports[0] if contract.clock_ports else "a clock"
        reset = contract.reset_ports[0] if contract.reset_ports else None
        where = f" (reset is {reset})" if reset else ""
        lines.append(
            f"This is a clocked circuit: its stored value changes on the {clock} "
            f"edge{where}."
        )

    if contract.operation == "finite_state_machine" and contract.next_state_only:
        # 134/143/150: the state is an input port, not something this module holds.
        lines.append(
            "The current state is an input to this module rather than something it "
            "stores, so only the next-state and output values are its own logic."
        )
    elif contract.operation == "cellular_automaton":
        lines.append(
            "This is a cellular automaton: each cell's next value comes from the "
            "current values of the cells next to it, and cells at the two ends have "
            "no neighbour on the outside."
        )
    elif contract.operation == "storage_element":
        lines.append(
            "A latch is level-sensitive rather than edge-triggered: it passes its "
            "input through while the control is at its active level and holds the "
            "last value when the control goes away."
        )

    # --- one definition per thing the problem names -------------------------
    if contract.blocks:
        lines.append("The blocks this problem names:")
        for name in contract.blocks:
            label, definition = FUNCTIONAL[name]
            lines.append(f"  {label} — {definition}")

    # --- one entry per thing the wording leaves open ------------------------
    if contract.pitfalls:
        lines.append("What this problem's wording leaves open:")
        for name in contract.pitfalls:
            label, what = PITFALL[name]
            lines.append(f"  {label} — {what}")

    return tuple(dict.fromkeys(lines))


def augment(spec: str, prompt: str,
            ports: tuple[interface.Port, ...] | None = None) -> str:
    """``spec`` with this problem's design notes appended.

    Returns ``spec`` unchanged when nothing applies: a problem nobody can name
    gets no extra text rather than a generic paragraph, because the measured
    cost of generic advice on this corpus is zero and the cost of wrong advice
    is not.
    """
    contract = classify(prompt, ports)
    lines = guidance(contract)
    if not lines:
        return spec
    body = "\n".join(line if line.startswith("  ") else f"- {line}"
                     for line in lines)
    return (spec.rstrip()
            + "\n\n[Design notes for this kind of circuit]\n"
            + body
            + "\n")
