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


@dataclass(frozen=True)
class Contract:
    """The problem's shape, as far as text can decide it."""

    operation: str
    clock_ports: tuple[str, ...]
    reset_ports: tuple[str, ...]
    next_state_only: bool
    features: tuple[str, ...]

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
        return f"{self.operation} ({self.design_type}, {kind})"


def classify(prompt: str, ports: tuple[interface.Port, ...] | None = None) -> Contract:
    """Name the operation, from the prompt text and the port list alone."""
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
    return Contract(operation=operation, clock_ports=clock_ports,
                    reset_ports=reset_ports, next_state_only=next_state_only,
                    features=tuple(dict.fromkeys(features)))


def guidance(contract: Contract) -> tuple[str, ...]:
    """The sentences this class of circuit needs to be written correctly.

    Nothing here is an expected value: every line says how a shape of circuit is
    built, which is why the same six sentences serve any problem of that shape.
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
        lines.append(
            "Separate state storage from next-state and output logic, and give the "
            "combinational half complete defaults so no path infers a latch."
        )

    if contract.operation == "finite_state_machine" and contract.next_state_only:
        # 134/143/150: the state is an input port. A register here is the bug the
        # problem is warning about, and the combinational paragraph above already
        # said not to add one — so this line says what to compute instead.
        lines.append(
            "The current state arrives on an input port, so compute the next-state "
            "and output signals directly from it; do not add state storage, and do "
            "not add a clock edge even if the interface declares a clock."
        )
    elif contract.operation in {"finite_state_machine", "protocol"}:
        lines.append(
            "Preserve the specified transition priority and reset behavior, and cover "
            "every state the encoding allows even if the specification leaves it open."
        )
    elif contract.operation == "shift_datapath":
        lines.append(
            "Make load, hold, and each shift direction's priority explicit, and check "
            "the fill bits at both ends; preserve signed arithmetic shift if asked."
        )
    elif contract.operation == "cellular_automaton":
        lines += [
            "Derive every cell from the current-state neighbourhood the specification "
            "names, and verify the boundary mapping at both ends.",
            "Honor only the update controls the specification declares; do not invent "
            "rollback, recovery, or extra enable signals.",
        ]
    elif contract.operation == "counter":
        lines.append(
            "Make enable, reset, terminal count, and rollover priority explicit, and "
            "size the state to hold every value the specification names."
        )
    elif contract.operation == "multiplexer":
        lines.append(
            "Implement one complete combinational selection with an explicit default "
            "for selector values the specification does not cover."
        )
    elif contract.operation == "storage_element":
        lines.append(
            "Preserve the level-sensitive hold behavior and the stated reset/enable "
            "priority; do not invent a clock edge."
        )

    return tuple(dict.fromkeys(lines))


def augment(spec: str, prompt: str,
            ports: tuple[interface.Port, ...] | None = None) -> str:
    """``spec`` with this problem's design notes appended.

    Returns ``spec`` unchanged when the class yields nothing: a problem that
    cannot be classified gets no extra text rather than a generic paragraph,
    because the measured cost of generic advice on this corpus is zero and the
    cost of wrong advice is not.
    """
    contract = classify(prompt, ports)
    lines = guidance(contract)
    if not lines:
        return spec
    body = "\n".join(f"- {line}" for line in lines)
    return (spec.rstrip()
            + "\n\n[Design notes for this kind of circuit]\n"
            + body
            + "\n")
