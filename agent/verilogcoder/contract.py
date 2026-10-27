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

from verilogcoder import interface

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
#   FUNCTIONAL  what the block is and how it is normally written   ("build this")
#   PITFALL     the mistake this wording invites, stated as a contrast
#                                                                  ("do not do that")
#
# Both tables are gated by what the run data shows: a keyword earns its note
# only when it fires on at least four problems and at least 30% of those are
# not L3. Concepts that are common but already solved (`load`/`enable`, 15
# problems and 20% failing) are deliberately absent — they would add a
# paragraph to most problems and buy nothing.
# ---------------------------------------------------------------------------

# name -> (label, "what it is" line, "how to write it" line)
FUNCTIONAL: dict[str, tuple[str, str, str]] = {
    "multiplexer": (
        "multiplexer",
        "It selects one of several inputs according to a selector.",
        "Cover every selector value the specification implies and give the "
        "selection one complete default; a mux is combinational, so no clock.",
    ),
    "sequential_register": (
        "flip-flop",
        "It holds a value across clock edges; the value it shows is the one "
        "stored on the previous edge.",
        "Use one `always_ff` for the storage, assign the whole vector there, "
        "and read the pre-edge value where the specification means the old one.",
    ),
    "counter": (
        "counter",
        "It steps through values on each clock, wrapping or stopping at a bound.",
        "Size the state to hold every value named, and make enable, reset, "
        "terminal count and wrap-around priority explicit rather than implied.",
    ),
    "shift_datapath": (
        "shift register",
        "It moves bits along the vector by one or more positions per clock.",
        "Make load, hold and each shift direction's priority explicit, and check "
        "the fill bits shifted in at both ends.",
    ),
    "arithmetic_datapath": (
        "adder / arithmetic",
        "It combines values arithmetically rather than bit by bit.",
        "Work out the result width the specification needs: an adder's carry "
        "makes the result wider than its operands unless the problem says wrap.",
    ),
    "encoding_decoding": (
        "encoder / decoder",
        "It maps a code word to a one-hot or binary form, or the reverse.",
        "Give every declared input code its own output assignment and a default "
        "for the codes the specification does not list.",
    ),
    "finite_state_machine": (
        "state machine",
        "It moves between named states on clock edges, with outputs decided by "
        "the state (Moore) or by the state and inputs together (Mealy).",
        "Separate state storage from next-state and output logic, and cover "
        "every state the encoding allows even where the specification is silent.",
    ),
}

# name -> (label, contrast line, consequence line)
PITFALL: dict[str, tuple[str, str, str]] = {
    "moore_mealy": (
        "Moore vs Mealy",
        "A Moore output depends on the state alone and is stable for the whole "
        "state; a Mealy output also depends on the current inputs and can change "
        "without a clock edge.",
        "Decide which one the specification asks for before writing the output "
        "logic: putting an input term in a Moore output, or a state-only term in "
        "a Mealy output, changes the timing even when the truth table agrees.",
    ),
    "reset_style": (
        "synchronous vs asynchronous reset",
        "A synchronous reset is tested inside the clocked block and only takes "
        "effect on an edge; an asynchronous reset is in the sensitivity list and "
        "takes effect immediately.",
        "This problem declares a reset but does not say which style it is: "
        "follow whatever the specification does say and do not add a reset edge "
        "to the sensitivity list on a guess. Putting the edge in for a "
        "synchronous reset passes simulation against a testbench that samples at "
        "the edge and then behaves differently in synthesis.",
    ),
    "active_low": (
        "active-low control",
        "A signal named `resetn`, `rstn` or described as active-low means 0 "
        "asserts it and 1 releases it — the opposite of the plain `reset` most "
        "problems use.",
        "Test the level the specification states, not the level the name "
        "suggests: writing `if (resetn)` for an active-low reset inverts the "
        "whole reset behavior, and the error only shows on the cycles around a "
        "reset event.",
    ),
    "dont_care": (
        "don't-care entries",
        "The specification explicitly permits any output for some inputs.",
        "Use those entries to simplify, but do not let them leave a signal "
        "undriven: an unassigned output becomes a latch in combinational logic "
        "and `x` in simulation. Assign a concrete value to every path.",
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
    """The sentences this problem needs, grouped by what they answer.

    Nothing here is an expected value: every line describes how a block is
    built or how a wording is misread, which is why the same lines serve any
    problem of that kind.
    """
    lines: list[str] = []

    if contract.design_type == "combinational":
        # The single most common failure in the run data: a problem whose whole
        # interface is combinational, answered with a clocked module. 134 and
        # 143 both did exactly this. A next-state-only problem lands here too,
        # even when its interface carries a clock port.
        lines += [
            "Keep the implementation purely combinational; do not introduce a clock, "
            "a reset, internal state, or latency the specification does not declare.",
            "Use explicit default assignments inside combinational procedural logic "
            "and give every output exactly one complete driver.",
        ]
    else:
        clock = contract.clock_ports[0] if contract.clock_ports else "the clock"
        reset = contract.reset_ports[0] if contract.reset_ports else "the reset"
        lines.append(
            f"Drive state from {clock} only; if {reset} is declared, give it priority "
            f"over normal updates and use the polarity the specification states."
        )

    if contract.operation == "finite_state_machine" and contract.next_state_only:
        # 134/143/150: the state is an input port. A register here is the bug the
        # problem is warning about.
        lines.append(
            "The current state arrives on an input port, so compute the next-state "
            "and output signals directly from it; do not add state storage, and do "
            "not add a clock edge even if the interface declares a clock."
        )
    elif contract.operation == "cellular_automaton":
        lines += [
            "Derive every cell from the current-state neighbourhood the specification "
            "names, and verify the boundary mapping at both ends.",
            "Honor only the update controls the specification declares; do not invent "
            "rollback, recovery, or extra enable signals.",
        ]
    elif contract.operation == "storage_element":
        lines.append(
            "Preserve the level-sensitive hold behavior and the stated reset/enable "
            "priority; do not invent a clock edge."
        )

    # --- one block per thing the problem names ------------------------------
    if contract.blocks:
        lines.append("The blocks this problem names:")
        for name in contract.blocks:
            label, what, how = FUNCTIONAL[name]
            lines.append(f"  {label} — {what} {how}")

    # --- one entry per wording trap -----------------------------------------
    if contract.pitfalls:
        lines.append("Wording in this problem that is easy to get wrong:")
        for name in contract.pitfalls:
            label, contrast, consequence = PITFALL[name]
            lines.append(f"  {label} — {contrast} {consequence}")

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
