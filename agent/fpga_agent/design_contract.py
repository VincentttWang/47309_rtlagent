from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from fpga_agent.rtl_checks import PortContract, extract_port_contract
from fpga_agent.public_vector_contracts import vector_behavior_evidence


@dataclass(frozen=True)
class DesignContract:
    """Dataset-independent semantic facts extracted from the public task only."""

    design_top: str
    design_type: str
    operation: str
    features: tuple[str, ...]
    ports: tuple[PortContract, ...]
    clock_ports: tuple[str, ...]
    reset_ports: tuple[str, ...]
    clock_edge: str | None
    reset_style: str | None
    reset_polarity: str | None
    reset_target: str | None
    state_required: bool
    fixed_width: bool
    latency_cycles: int | None
    behavioral_checks: tuple[str, ...]
    reasons: tuple[str, ...]
    classification_evidence: tuple[dict, ...] = ()

    @property
    def is_simple_combinational_reduction(self) -> bool:
        return (
            self.design_type == "combinational"
            and not self.state_required
            and self.operation
            in {"population_count", "sum_reduction", "parity_reduction"}
            and self.fixed_width
            and self.latency_cycles in {None, 0}
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def to_prompt(self) -> str:
        port_lines = [
            f"- {port.direction} {port.name}: {port.width if port.width_known else 'unresolved'} bit(s)"
            + (f", public range {port.packed_range}" if port.packed_range else "")
            + (f", signed={port.signed}" if port.signed is not None else "")
            for port in self.ports
        ]
        fields = [
            f"- design_top: {self.design_top}",
            f"- design_type: {self.design_type}",
            f"- operation: {self.operation}",
            "- features: " + (", ".join(self.features) or "none detected"),
            "- classification_scope: routing hints, not proof of behavior; public clauses override labels",
            f"- state_required: {str(self.state_required).lower()}",
            f"- latency_cycles: {self.latency_cycles if self.latency_cycles is not None else 'unspecified'}",
        ]
        if self.clock_edge:
            fields.append(f"- clock_edge: {self.clock_edge}")
        if self.reset_style:
            fields.append(f"- reset_style: {self.reset_style}")
        if self.reset_polarity:
            fields.append(f"- reset_polarity: {self.reset_polarity}")
        if self.reset_target:
            fields.append(f"- reset_target: {self.reset_target}")
        fields.extend(
            [
                "- ports:",
                *(f"  {line}" for line in port_lines),
                "- behavioral_checks:",
                *(f"  - {check}" for check in self.behavioral_checks),
            ]
        )
        return "\n".join(fields)


FEATURE_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        "constant_output",
        r"\b(?:always output(?:s)?|always drive)\s+(?:a\s+)?(?:0|1|low|high)\b",
    ),
    (
        "population_count",
        r"\b(?:population count|popcount|count(?:s|ing)? the number of ['\"]?1['\"]?s?)\b",
    ),
    ("parity_reduction", r"\bparity\b"),
    (
        "logic_reduction",
        r"\b(?:reduction|\d+[- ]input\s+(?:and|or|xor|nand|nor|xnor)\s+gate)\b",
    ),
    (
        "sum_reduction",
        r"\b(?:reduction sum|sum (?:all|every|the elements|the bits)|"
        r"accumulat(?:e|or|ion))\b",
    ),
    (
        "bit_permutation",
        r"\b(?:reverse (?:the )?(?:bit|byte)|bit (?:order|ordering) reversal|reorder(?:ing)? "
        r"(?:the )?bits?|bit permutation|transpose|byte swap|swap (?:the )?bytes?)\b",
    ),
    (
        "vector_routing",
        r"\b(?:behave\s+like\s+(?:a\s+)?wires?|assign\s+(?:the\s+)?output .*same value|"
        r"outputs?\s+the\s+same\s+vector|concatenat\w*|splits?\s+(?:it|(?:(?:the|an?)\s+)?(?:input\s+)?(?:vector|half-word))|replication operator|sign[- ]extend|"
        r"zero[- ]extend|route the bits?)\b",
    ),
    (
        "bitwise_logic",
        r"\b(?:(?:(?:one|two|three|four|five|six|seven|eight|nine|\d+)[- ]input\s+(?:not|and|or|xor|xnor|nand|nor))|"
        r"(?:(?:not|and|or|xor|xnor|nand|nor)\s+gates?)|bitwise|logical operator|"
        r"logic gate)\b",
    ),
    ("multiplexer", r"\b(?:mux|multiplexer)\b"),
    (
        "priority_encoding",
        r"\b(?:priority encoder|highest[- ]priority|lowest[- ]priority|first bit "
        r"(?:in the vector )?that is 1|position of the first)\b",
    ),
    (
        "encoding_decoding",
        r"\b(?:encoder|decoder|one[- ]hot|scancodes?|recogniz(?:e|es|ing)[^.\n]*(?:codes?|keys?))\b",
    ),
    (
        "arithmetic_datapath",
        r"\b(?:half adder|full adder|add(?:er|ition)?|subtract(?:or|ion)?|"
        r"multiply|product|quotient|arithmetic)\b",
    ),
    (
        "comparison",
        r"\b(?:comparator|comparisons?|compared[^.\n]*equal|greater than|less than|"
        r"equal to|minimum|maximum|min|max|if\s+\w+\s*={1,3}\s*\w+)\b",
    ),
    ("truth_table", r"\b(?:truth table|karnaugh|k-map|boolean function)\b"),
    ("waveform_inference", r"\b(?:simulation waveform|timing waveform|waveforms?)\b"),
    (
        "finite_state_machine",
        r"\b(?:fsm|finite state|state machine|state transition|moore|mealy)\b",
    ),
    ("protocol", r"\b(?:protocol|handshake|hdlc|serial receiver|ps/2)\b"),
    (
        "history_state",
        r"\b(?:history|rollback|mispredict|branch predictor|gshare)\b",
    ),
    (
        "cellular_automaton",
        # Adjacency alone also describes ordinary combinational vector logic.
        r"\b(?:cellular\s+automat(?:on|a)|rule\s*(?:90|110)|conway|game\s+of\s+life)\b|"
        # Unnamed automata need cells, neighbourhoods, AND temporal evolution.
        r"\b(?=[\s\S]*\bcells?\b)(?=[\s\S]*\bneighbou?rs?\b)"
        r"(?=[\s\S]*\b(?:each|every)\s+time\s*step\b)"
        r"(?=[\s\S]*\b(?:next\s+state|cells?\s+changes?\s+state)\b)",
    ),
    ("storage_element", r"\b(?:d\s+)?latch\b"),
    (
        "sequential_register",
        r"\b(?:d\s*flip[- ]?flop|flip[- ]?flops?|dffs?|jk\s*flip[- ]?flop|"
        r"dual[- ]edge triggered)\b",
    ),
    ("counter", r"\b(?:counters?|timers?|countdown|clock divider)\b"),
    (
        "shift_datapath",
        r"\b(?:shift register|arithmetic shift|logical shift|rotate|rotator|barrel shift)\b",
    ),
    (
        "edge_detection",
        r"\b(?:edge\s+detect|rising\s+edge|falling\s+edge|transition\s+detect|edge\s+capture|"
        r"detect\s+when[\s\S]{0,200}?(?:changes?|transition|0\s+to\s+1|1\s+to\s+0)|"
        r"capture\s+when[\s\S]{0,200}?(?:changes?|transition|0\s+to\s+1|1\s+to\s+0))\b",
    ),
    ("memory", r"\b(?:ram|rom|memory|register file)\b"),
    ("signed_arithmetic", r"\b(?:signed|two's complement|2's complement)\b"),
    ("load_hold_enable", r"\b(?:load|hold|enable)\b"),
    (
        "conditional_control",
        r"\b(?:if[\s\S]{0,180}?(?:otherwise|else)|either[\s\S]{0,180}?or[\s\S]{0,80}?not both|control[\s\S]{0,120}?based on)\b",
    ),
    ("bug_fix", r"\b(?:buggy|fix (?:the )?bug|repair (?:the )?(?:module|circuit))\b"),
)


PRIMARY_OPERATION_ORDER = (
    "population_count",
    "parity_reduction",
    "sum_reduction",
    "logic_reduction",
    "constant_output",
    "bit_permutation",
    "cellular_automaton",
    "finite_state_machine",
    "protocol",
    "history_state",
    "counter",
    "shift_datapath",
    "edge_detection",
    "storage_element",
    "memory",
    "arithmetic_datapath",
    "comparison",
    "truth_table",
    "conditional_control",
    "waveform_inference",
    "sequential_register",
    "vector_routing",
    "priority_encoding",
    "encoding_decoding",
    "multiplexer",
    "bitwise_logic",
)


COMBINATIONAL_NEXT_STATE_ONLY = re.compile(
    r"\b(?:combinational\s+logic\s+portion|"
    r"but\s+not\s+(?:the\s+)?state\s+flip[- ]?flops?|"
    r"without\s+(?:the\s+)?state\s+flip[- ]?flops?)\b",
    re.IGNORECASE,
)


def _extract_clock_edge(prompt: str, clock_ports: tuple[str, ...]) -> str | None:
    if not clock_ports:
        return None
    normalized = re.sub(r"\s+", " ", prompt)
    explicit = set()
    for name in clock_ports:
        for edge, words in [('posedge','positive|rising'),('negedge','negative|falling')]:
            if re.search(rf'\b{edge}\s+{re.escape(name)}\b|\b(?:{words})\s+edge\s+of\s+(?:the\s+)?{re.escape(name)}\b',normalized,re.I):
                explicit.add(edge)
    if explicit:
        return next(iter(explicit)) if len(explicit)==1 else None
    if re.search(
        r"\b(?:negedge\s+(?:clk|clock)|(?:negative|falling)\s+edge"
        r"[^.]{0,40}(?:clk|clock)|(?:clk|clock)[^.]{0,40}"
        r"(?:negative|falling)\s+edge)\b",
        normalized,
        re.IGNORECASE,
    ):
        return "negedge"
    if re.search(
        r"\b(?:posedge\s+(?:clk|clock)|(?:positive|rising)\s+edge"
        r"[^.]{0,40}(?:clk|clock)|(?:clk|clock)[^.]{0,40}"
        r"(?:positive|rising)\s+edge|positive[- ]edge triggered)\b",
        normalized,
        re.IGNORECASE,
    ):
        return "posedge"
    return None


def _extract_reset_contract(
    prompt: str, reset_ports: tuple[str, ...]
) -> tuple[str | None, str | None, str | None]:
    if not reset_ports:
        return None, None, None

    normalized = re.sub(r"\s+", " ", prompt)

    asynchronous = bool(
        re.search(
            r"\b(?:asynchronous(?:ly)?|async)\b[^.]{0,50}\b(?:a?reset(?:ting)?)\b|"
            r"\b(?:a?reset(?:ting)?)\b[^.]{0,50}\b(?:asynchronous(?:ly)?|async)\b",
            normalized,
            re.IGNORECASE,
        )
    )
    synchronous = bool(
        re.search(
            r"\b(?:synchronous(?:ly)?|sync)\b[^.]{0,50}\breset(?:ting)?\b|"
            r"\breset(?:ting)?\b[^.]{0,50}\b(?:synchronous(?:ly)?|sync)\b",
            normalized,
            re.IGNORECASE,
        )
    )
    reset_style = "asynchronous" if asynchronous else "synchronous" if synchronous else None

    active_low = bool(
        re.search(r"\bactive[- ]?low\b", normalized, re.IGNORECASE)
        or any(re.search(r"(?:_n|resetn|rstn)$", name, re.IGNORECASE) for name in reset_ports)
        or any(
            re.search(rf"\bnegedge\s+{re.escape(name)}\b", normalized, re.IGNORECASE)
            for name in reset_ports
        )
    )
    active_high = bool(
        re.search(r"\bactive[- ]?high\b", normalized, re.IGNORECASE)
        or re.search(r"\breset\s+(?:is|if)\s+high\b", normalized, re.IGNORECASE)
        or any(
            re.search(rf"\bposedge\s+{re.escape(name)}\b", normalized, re.IGNORECASE)
            for name in reset_ports
        )
        or any(
            re.search(
                rf"(?:\bpositive[- ]edge\s+triggered\b[^.]{{0,50}}\b{re.escape(name)}\b|"
                rf"\b{re.escape(name)}\b[^.]{{0,50}}\bpositive[- ]edge\s+triggered\b)",
                normalized,
                re.IGNORECASE,
            )
            for name in reset_ports
        )
        or bool(
            asynchronous
            and re.search(
                r"\bpositive[- ]edge\s+triggered\s+asynchronous\s+reset\b",
                normalized,
                re.IGNORECASE,
            )
        )
    )
    # Explicit public levels dominate a naming hint such as *_n. Conflicting
    # explicit levels remain unknown; a suffix must not resolve a contradiction.
    levels=set()
    for name in set(reset_ports)|{'reset'}:
        token=re.escape(name)
        before=rf'\b{token}\b\s*(?:input\s+)?(?:is\s+)?(?:an?\s+)?(?:(?:synchronous|asynchronous)[ ,\-]+)?active[- ]?(high|low)\b'
        after=rf'\bactive[- ]?(high|low)\s+(?:(?:synchronous|asynchronous)\s+)?{token}\b'
        levels.update(x.lower() for pattern in (before,after) for x in re.findall(pattern,normalized,re.I))
    explicit_low='low' in levels or any(re.search(rf'\bnegedge\s+{re.escape(name)}\b',normalized,re.I) for name in reset_ports)
    explicit_high='high' in levels or any(re.search(rf'\bposedge\s+{re.escape(name)}\b',normalized,re.I) for name in reset_ports)
    reset_polarity = (None if explicit_low and explicit_high else 'active_low' if explicit_low
        else 'active_high' if explicit_high else "active_low" if active_low else "active_high" if active_high else None)

    reset_target = _extract_explicit_reset_target(prompt)
    return reset_style, reset_polarity, reset_target


def _extract_explicit_reset_target(prompt: str) -> str | None:
    """Extract only syntactically explicit reset values or state names.

    Free-form phrases such as ``reset to look for...`` are intentionally not
    interpreted as state names.  Missing an ambiguous target is safer than
    adding an incorrect behavioral requirement to the model prompt.
    """

    hdl_literal = re.compile(r"\b\d+'[bdho][0-9a-f_xz]+\b", re.IGNORECASE)
    value_token = r"\d+'[bdho][0-9a-f_xz]+|0x[0-9a-f_]+|\d+|zero|one|[A-Z][A-Z0-9_]*"
    explicit_state = re.compile(
        r"(?i:\b(?:to|into|setting(?:\s+the)?\s+state\s+to)\s+(?:the\s+)?state\s+)"
        rf"(?P<target>{value_token})\b"
    )
    named_reset_state = re.compile(
        r"(?i:\breset\s+state\s+(?:is|to|=)\s+)"
        rf"(?P<target>{value_token})\b"
    )
    direct_value = re.compile(
        r"(?i:\b(?:to|setting(?:\s+\w+){0,4}\s+to)\s+)"
        rf"(?P<target>{value_token})\b"
    )

    for reset_match in re.finditer(r"\bresets?\b", prompt, re.IGNORECASE):
        sentence = prompt[reset_match.start() : reset_match.start() + 240]
        sentence = re.split(r"[.!?]", sentence, maxsplit=1)[0]
        if not re.search(r"\b(?:to|into|setting|state\s+(?:is|=))\b", sentence, re.IGNORECASE):
            continue
        literal_match = hdl_literal.search(sentence)
        if literal_match:
            return literal_match.group(0)
        state_match = explicit_state.search(sentence)
        if state_match:
            return state_match.group("target")
        named_state_match = named_reset_state.search(sentence)
        if named_state_match:
            return named_state_match.group("target")
        direct_match = direct_value.search(sentence)
        if direct_match:
            return direct_match.group("target")
    return None


def _event_behavioral_checks(
    *,
    clock_ports: tuple[str, ...],
    reset_ports: tuple[str, ...],
    clock_edge: str | None,
    reset_style: str | None,
    reset_polarity: str | None,
    reset_target: str | None,
) -> tuple[str, ...]:
    checks: list[str] = []
    clock_name = clock_ports[0] if clock_ports else "the clock"
    reset_name = reset_ports[0] if reset_ports else "the reset"
    if clock_edge:
        checks.append(f"Update state storage only on the {clock_edge} of {clock_name}.")
    if reset_style == "asynchronous":
        checks.append(
            f"Implement {reset_name} as asynchronous: include its assertion edge in the state-storage event control alongside {clock_name}, with reset priority."
        )
    elif reset_style == "synchronous":
        checks.append(
            f"Implement {reset_name} as synchronous: the state-storage event control contains only the {clock_edge or 'specified edge'} of {clock_name}; test reset inside that clocked block."
        )
    if reset_polarity:
        checks.append(
            f"Treat {reset_name} as {reset_polarity.replace('_', ' ')} exactly as specified."
        )
    if reset_target:
        checks.append(f"On reset, set the state or storage target to {reset_target}.")
    return tuple(checks)


def _behavioral_checks(
    *, operation: str, features: tuple[str, ...], design_type: str
) -> tuple[str, ...]:
    """Build prompt-only obligations that generalize across unseen tasks."""

    checks: list[str] = []
    if design_type == "combinational":
        checks.append(
            "Every output must be fully defined for every input combination with zero added latency."
        )
    elif design_type == "sequential":
        checks.append(
            "Derive next state only from the specified old state and inputs; commit it on the specified event."
        )

    if operation == "bit_permutation":
        checks.extend(
            [
                "Write the destination-to-source index equation before RTL and verify both endpoint mappings and one interior mapping.",
                "Remember that the leftmost concatenation item drives the destination MSB; do not infer reversal from the textual order alone.",
                "For a pure permutation, every required source element must reach exactly one destination element unless duplication is explicitly requested.",
            ]
        )
    elif operation == "vector_routing":
        checks.extend(
            [
                "Write each destination slice's source range and direction before concatenating or splitting vectors.",
                "Check destination coverage, source coverage, and both endpoint bits; make extension fill and signedness explicit.",
            ]
        )
    elif operation == "bitwise_logic":
        checks.append(
            "Distinguish bitwise from logical operators and verify representative 0/1 combinations for every output."
        )
    elif operation == "constant_output":
        checks.append(
            "Use a single continuous constant driver with the exact required width and value."
        )
    elif operation in {
        "population_count",
        "parity_reduction",
        "sum_reduction",
        "logic_reduction",
    }:
        checks.extend(
            [
                "Verify all-zero, all-one, and single-active-element cases.",
                "Cover every declared input element exactly once and size the result for the full mathematical range.",
            ]
        )
    elif operation == "multiplexer":
        checks.extend(
            [
                "Verify selector zero, the highest valid selector, and every specified invalid/default selector behavior.",
                "Check packed-vector slice direction and width before using a variable indexed part-select.",
            ]
        )
    elif operation in {"priority_encoding", "encoding_decoding"}:
        checks.extend(
            [
                "Make priority direction explicit and test simultaneous active inputs.",
                "Define the no-active-input/default result and any valid indication exactly as specified.",
            ]
        )
    elif operation == "arithmetic_datapath":
        checks.extend(
            [
                "Check operand extension, signedness, carry/borrow, overflow, and result truncation at boundary values.",
                "Ensure every intermediate expression is wide enough before assigning to the required output width.",
            ]
        )
    elif operation == "comparison":
        checks.append(
            "Check equality and both ordering directions, including signedness and extreme values."
        )
    elif operation == "truth_table":
        checks.append(
            "Cover every specified row and give all outputs defaults so unspecified paths cannot infer latches."
        )
    elif operation == "conditional_control":
        checks.append(
            "Enumerate every control combination, make mutual exclusion and priority explicit, and define safe defaults."
        )
    elif operation == "waveform_inference":
        checks.extend(
            [
                "Translate the public waveform into an explicit truth table or state/update rule before coding.",
                "Check every visible transition and distinguish combinational response from clocked latency."
            ]
        )
    elif operation == "cellular_automaton":
        checks.extend(
            [
                (
                    "Compute every cell from the supplied current-state inputs; do not add storage or clocking to the requested combinational logic."
                    if design_type == "combinational"
                    else "Compute every cell from the same pre-clock state rather than partially updated neighbours."
                ),
                "Verify both boundaries, any wraparound rule, and at least one interior-cell mapping.",
            ]
        )
    elif operation in {"finite_state_machine", "protocol"}:
        if design_type == "combinational":
            checks.extend(
                [
                    "Implement only the requested next-state and output equations from the supplied current state and inputs; do not add state storage, clocking, reset, or latency outside the public interface.",
                    "Enumerate every legal transition, output value, and unspecified/default state behavior with complete combinational defaults.",
                ]
            )
        else:
            checks.extend(
                [
                    "Enumerate reset state, every legal transition, output timing, and unspecified/default recovery behavior.",
                    "Keep state storage separate from complete next-state/output logic and preserve transition priority.",
                ]
            )
    elif operation == "counter":
        checks.append(
            "Verify reset, disabled hold, first increment, terminal value, rollover, and simultaneous-control priority."
        )
    elif operation == "shift_datapath":
        checks.append(
            "Verify load/hold/direction priority plus both endpoint fill or wrap mappings."
        )
    elif operation == "edge_detection":
        checks.append(
            "Distinguish current and previous samples, verify reset history, and check both transition directions."
        )
    elif operation == "sequential_register":
        checks.append(
            "Verify triggering edge, reset polarity/timing, enable priority, disabled hold, and first post-reset update."
        )
    elif operation == "memory":
        checks.append(
            "Make read/write timing, address bounds, byte enables, and same-address collision behavior explicit."
        )
    elif operation == "history_state":
        checks.append(
            "Preserve specified history update, rollback/recovery, enable, and reset priority using only the prior state at the active event."
        )

    if "history_state" in features and operation != "history_state":
        checks.append(
            "Preserve specified history update, rollback/recovery, enable, and reset priority using only the prior state at the active event."
        )
    if "shift_datapath" in features and operation != "shift_datapath":
        checks.append(
            "Verify shift direction, feedback/fill source, and both endpoint mappings from the pre-update vector."
        )

    if "signed_arithmetic" in features and operation != "arithmetic_datapath":
        checks.append(
            "Propagate signedness explicitly through comparisons, shifts, and intermediate expressions."
        )
    return tuple(dict.fromkeys(checks))


def extract_design_contract(
    prompt: str, *, design_top: str = "TopModule"
) -> DesignContract:
    lowered = prompt.lower()
    ports = tuple(extract_port_contract(prompt))
    clock_ports = tuple(
        port.name
        for port in ports
        if re.search(r"(?:^|_)(?:clk|clock)(?:$|_)", port.name, re.IGNORECASE)
    )
    reset_ports = tuple(
        port.name
        for port in ports
        if re.search(
            r"(?:^|_)(?:rst|reset|areset)(?:_?n)?(?:$|_)",
            port.name,
            re.IGNORECASE,
        )
    )
    # Public event-role statements can bind arbitrary declared INPUT names.
    # These are explicit subject/event relations, not an alias list or task tag.
    event_text=re.sub(r'\s+',' ',prompt)
    for port in ports:
        if port.direction!='input' or port.width!=1:continue
        name=re.escape(port.name)
        if re.search(rf'\b(?:posedge|negedge)\s+{name}\b|\b(?:positive|negative|rising|falling)\s+edge\s+of\s+(?:the\s+)?{name}\b',event_text,re.I):
            if port.name not in clock_ports and port.name not in reset_ports:
                # Explicit reset descriptions take precedence over edge syntax.
                if not re.search(rf'\b{name}\b[^.]{{0,100}}\b(?:asynchronous|synchronous)\b[^.]{{0,60}}\breset\b',event_text,re.I):
                    clock_ports+= (port.name,)
        role=re.search(rf'\b{name}\s+(?:input\s+)?(?:is|serves as|acts as)\s+([^.]{{0,100}})\breset\b',event_text,re.I)
        explicit_reset=(role and not re.search(r'\b(?:when|if|while|unless|during|by)\b',role[1],re.I)
            and re.search(r'\b(?:synchronous|asynchronous)\b',role[1],re.I)
            and (re.search(r'\bactive[- ](?:high|low)\b',role[1],re.I)
                 or re.fullmatch(r'(?:an?\s+)?(?:synchronous|asynchronous)\s+',role[1],re.I)))
        if explicit_reset and port.name not in reset_ports:
            reset_ports+=(port.name,)
            clock_ports=tuple(n for n in clock_ports if n!=port.name)
    clock_edge = _extract_clock_edge(prompt, clock_ports)
    reset_style, reset_polarity, reset_target = _extract_reset_contract(
        prompt, reset_ports
    )

    detected_features = [
        name for name, pattern in FEATURE_PATTERNS if re.search(pattern, lowered)
    ]
    behavior_evidence = vector_behavior_evidence(prompt)
    behavior_features = {item['feature'] for item in behavior_evidence}
    if 'feedback_shift' in behavior_features:
        detected_features.extend(('feedback_shift', 'shift_datapath'))
    if 'local_state_update' in behavior_features:
        detected_features.extend(('local_state_update', 'cellular_automaton'))
    classification_evidence = tuple(
        {'feature': name, 'source': 'keyword_hint', 'text': match[0]}
        for name, pattern in FEATURE_PATTERNS
        if (match := re.search(pattern, lowered))
    ) + behavior_evidence
    combinational_next_state_only = bool(
        COMBINATIONAL_NEXT_STATE_ONLY.search(prompt)
    )
    if combinational_next_state_only:
        detected_features.append("combinational_next_state_only")
    features = tuple(dict.fromkeys(detected_features))
    # Concrete behavior outranks a family name or an incidental operator word.
    # Other existing families retain their heuristic routing until their own
    # behavioral recognizers are validated; labels never authorize an oracle.
    operation = ('cellular_automaton' if 'local_state_update' in behavior_features else
                 'shift_datapath' if 'feedback_shift' in behavior_features else next(
        (name for name in PRIMARY_OPERATION_ORDER if name in features),
        "general_logic",
    ))

    clock_cues = bool(
        clock_ports
        or re.search(
            r"\b(?:posedge|negedge|each clock|every clock|on the clock|rising edge|falling edge)\b",
            lowered,
        )
    )
    sequential_cues = bool(
        clock_cues
        and (
            clock_ports
            or reset_ports
            or re.search(
                r"\b(?:posedge|negedge|clocked|each clock|every clock|on the clock|"
                r"flip-flop|sequential|state transition)\b",
                lowered,
            )
        )
    )
    if operation == "storage_element":
        sequential_cues = True
    state_required = (
        not combinational_next_state_only
        and (
            sequential_cues
            or operation
            in {
                "finite_state_machine",
                "counter",
                "history_state",
                "cellular_automaton",
                "edge_detection",
                "memory",
                "sequential_register",
            }
        )
    )
    if combinational_next_state_only:
        design_type = "combinational"
    elif state_required:
        design_type = "sequential"
    elif ports or operation != "general_logic" or re.search(
        r"\b(?:combinational|combinatorial|truth table|boolean)\b|"
        r"\balways\s*@\s*\(\s*\*\s*\)",
        lowered,
    ):
        design_type = "combinational"
    else:
        design_type = "unknown"

    latency_cycles = None
    latency_match = re.search(
        r"\b(?:latency|delay)\s*(?:of|=|:)?\s*(\d+)\s*(?:clock\s*)?cycles?\b",
        lowered,
    )
    if latency_match:
        latency_cycles = int(latency_match.group(1))
    elif design_type == "combinational":
        latency_cycles = 0

    fixed_width = bool(ports) and all(port.width_known and port.width >= 1 for port in ports)
    reasons: list[str] = []
    reasons.extend(f"public behavior supports {item['feature']} (not inferred from a family name)"
                   for item in behavior_evidence)
    if operation != "general_logic":
        reasons.append(f"public specification describes {operation}")
    if combinational_next_state_only:
        reasons.append(
            "public specification explicitly limits the task to combinational next-state/output logic"
        )
    if design_type == "combinational":
        reasons.append("no public clocked-state requirement was found")
    elif design_type == "sequential":
        reasons.append("public specification contains clock, reset, or state behavior")
    if fixed_width:
        reasons.append("all parsed public ports have fixed widths")

    behavioral_checks = tuple(
        dict.fromkeys(
            _behavioral_checks(
                operation=operation, features=features, design_type=design_type
            )
            + _event_behavioral_checks(
                clock_ports=clock_ports,
                reset_ports=reset_ports,
                clock_edge=clock_edge,
                reset_style=reset_style,
                reset_polarity=reset_polarity,
                reset_target=reset_target,
            )
        )
    )

    return DesignContract(
        design_top=design_top,
        design_type=design_type,
        operation=operation,
        features=features,
        classification_evidence=classification_evidence,
        ports=ports,
        clock_ports=clock_ports,
        reset_ports=reset_ports,
        clock_edge=clock_edge,
        reset_style=reset_style,
        reset_polarity=reset_polarity,
        reset_target=reset_target,
        state_required=state_required,
        fixed_width=fixed_width,
        latency_cycles=latency_cycles,
        behavioral_checks=behavioral_checks,
        reasons=tuple(reasons),
    )


def design_guidance(contract: DesignContract) -> tuple[str, ...]:
    """Return conditional, general RTL guidance without dataset-specific answers."""

    guidance: list[str] = []
    if contract.design_type == "combinational" or not contract.clock_ports:
        guidance.extend(
            [
                "The public specification defines a purely combinational circuit with zero clock latency.",
                "Implement only direct combinational logic (using 'assign' or 'always_comb').",
                "Do NOT add any clock ports (clk/clock), reset ports, sequential storage (always_ff), or cycle delays.",
                "Use explicit default assignments inside combinational procedural logic and ensure every output has one complete driver.",
            ]
        )
    elif contract.design_type == "sequential":
        clock_name = contract.clock_ports[0] if contract.clock_ports else "the clock"
        reset_name = contract.reset_ports[0] if contract.reset_ports else "the reset"
        if contract.reset_style == "asynchronous":
            reset_edge = (
                "negedge" if contract.reset_polarity == "active_low" else "posedge"
            )
            guidance.append(
                f"Use a state-storage event control containing {contract.clock_edge or 'the specified edge'} {clock_name} and {reset_edge} {reset_name}; give reset priority before normal state updates."
            )
        elif contract.reset_style == "synchronous":
            guidance.append(
                f"Use a state-storage event control containing only {contract.clock_edge or 'the specified edge'} {clock_name}; check {reset_name} inside the clocked block and do not add a reset edge to the sensitivity list."
            )
    if contract.is_simple_combinational_reduction:
        input_widths = [
            port.width for port in contract.ports if port.direction == "input"
        ]
        width_text = str(max(input_widths)) if input_widths else "fixed"
        guidance.extend(
            [
                f"This is a fixed-width ({width_text}-bit input) combinational reduction; prefer the simplest constant-bound reduction structure that covers every input element exactly once.",
                "Use one combinational process with a single explicitly initialized accumulator, blocking assignments, and one synthesizable constant-bound procedural loop unless the public specification requires another architecture.",
                "Do not use a generate loop, multiple always blocks, or continuous assign statements to update the same accumulator; every signal must have exactly one driver.",
                "Do not introduce a runtime lookup table, ROM, memory, or initial block when the same behavior is a direct reduction.",
                "Derive the loop limit from the declared input width so every valid element is covered exactly once without an out-of-range index.",
                "Check that every intermediate contribution reaches the required output and that the accumulator width covers the full result range.",
            ]
        )
    elif contract.operation in {"finite_state_machine", "protocol"}:
        if contract.design_type == "combinational":
            guidance.extend(
                [
                    "The public interface supplies the current state, so implement only complete next-state/output combinational logic; do not add state storage or a clock.",
                    "Give every next-state/output signal complete defaults to avoid latches and cover unspecified encodings as required.",
                ]
            )
        else:
            guidance.extend(
                [
                    "Separate state storage from next-state/output logic and preserve the specified reset polarity and transition priority.",
                    "Give combinational next-state/output logic complete defaults to avoid latches.",
                ]
            )
    elif contract.operation == "counter":
        guidance.extend(
            [
                "Make enable, reset, terminal-count, and rollover priority explicit.",
                "Size counter state for every specified value and verify boundary transitions.",
            ]
        )
    elif contract.operation == "shift_datapath":
        guidance.extend(
            [
                "Make load, hold, and each shift-direction priority explicit.",
                "Check boundary fill bits and preserve signed arithmetic-shift behavior when required.",
            ]
        )
    elif contract.operation == "cellular_automaton":
        guidance.extend(
            [
                "Derive every cell result from the specified current-state neighbourhood and verify the boundary mapping.",
                "Honor only the load, enable, reset, or other update controls specified by the public interface and behavior; do not invent recovery or rollback."
            ]
        )
    elif contract.operation == "history_state":
        guidance.extend(
            [
                "Make normal update, recovery/rollback, enable, and reset priority explicit.",
                "Derive every next-state bit from the specified old-state semantics and verify boundary cells or taps.",
            ]
        )
    elif contract.operation == "storage_element":
        guidance.append(
            "Preserve the specified level-sensitive hold behavior and reset/enable priority without inventing a clock edge."
        )
    elif contract.operation == "multiplexer":
        guidance.append(
            "Use one complete combinational selection with an explicit default for unspecified selector values."
        )
    return tuple(dict.fromkeys(guidance))


def format_design_context(contract: DesignContract) -> str:
    guidance = design_guidance(contract)
    guidance_text = "\n".join(f"- {item}" for item in guidance) or "- none"
    return (
        "DERIVED PUBLIC DESIGN CONTRACT:\n"
        + contract.to_prompt()
        + "\n\nAPPLICABLE GENERAL RTL GUIDANCE:\n"
        + guidance_text
    )
