from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from fpga_agent.design_contract import DesignContract
from fpga_agent.fsm_table import extract_explicit_moore_table


MODULE_SCOPE_GUIDANCE = """
Derive the responsibility of THIS module from the complete public interface
and the specific behavior clauses. System/application introductions may
describe upstream detection or downstream work; do not require this module to
implement those components without public support. Do not silently discard a
requirement just because it is hard: explain the scope using the actual ports
and the more specific clauses. Never invent a port, trigger, clock or reset.
Count temporal requirements with a concrete cycle trace from the specified
trigger, including the terminal hold behavior, rather than a counter label.
"""


@dataclass(frozen=True)
class SemanticContract:
    """Planning obligations derived only from the public natural-language task.

    This contract deliberately records evidence and coverage requirements rather
    than inventing a task-specific state machine.  The planning model must still
    derive the actual states and transitions from the complete public prompt.
    """

    enabled: bool
    profile: str
    output_model: str | None
    requires_temporal_accounting: bool
    requires_priority_resolution: bool
    requires_history: bool
    requires_auxiliary_storage: bool
    semantic_inputs: tuple[str, ...]
    semantic_outputs: tuple[str, ...]
    exact_anchors: tuple[str, ...]
    priority_rules: tuple[str, ...]
    evidence: tuple[str, ...]
    required_plan_sections: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)

    def to_prompt(self, *, include_legacy_sections: bool = True) -> str:
        if not self.enabled:
            return ""
        fields = [
            "SEMANTIC CONTROL PLANNING CONTRACT:",
            f"- profile: {self.profile}",
            f"- output_model: {self.output_model or 'derive from the public specification'}",
            "- semantic_inputs: " + (", ".join(self.semantic_inputs) or "none"),
            "- semantic_outputs: " + (", ".join(self.semantic_outputs) or "none"),
            "- exact_anchors_to_preserve: "
            + (", ".join(self.exact_anchors) or "none explicitly extracted"),
            "- explicit_event_priority_rules: "
            + (
                "; ".join(self.priority_rules)
                or "none mechanically extracted; derive any remaining priorities from the public specification"
            ),
            "- mandatory_planning_rules:",
            "  - Describe required storage/state meanings from the public specification; do not force a datapath into an FSM.",
            "  - Represent transition/control conditions and preserve simultaneous-event priority only where specified.",
            "  - Treat every explicit_event_priority_rule as mandatory. A lower-priority event must not overwrite the higher-priority transition later in the same combinational block.",
            "  - State whether each output is state-based or transition/input-based and on which cycle it changes.",
            "  - Account for specified counts, cycle boundaries and history; do not invent recovery behavior or extra cycles.",
        ]
        if include_legacy_sections:
            fields.insert(fields.index("- mandatory_planning_rules:"),
                          "- required_plan_sections: " + ", ".join(self.required_plan_sections))
        if self.requires_history:
            fields.append("  - State when history is captured, changed or preserved and which public events restore it.")
        if self.evidence:
            fields.append("- public_semantic_evidence:")
            fields.extend(f"  - {item}" for item in self.evidence)
        fields.append(
            "The evidence above is quoted or normalized from the public prompt. Resolve its meaning from the complete prompt; never infer behavior from a task identifier or a reference implementation."
        )
        return "\n".join(fields)


_TEMPORAL_PATTERN = re.compile(
    r"\b(?:after|before|then|next|until|wait|once|whenever|while|"
    r"exactly|consecutive|cycle|cycles|beginning|end of|first|last)\b",
    re.IGNORECASE,
)
_PRIORITY_PATTERN = re.compile(
    r"\b(?:priority|precedence|overrides?|higher than|lower than|"
    r"at the same time|simultaneous(?:ly)?|both sides|even if|otherwise)\b",
    re.IGNORECASE,
)
_HISTORY_PATTERN = re.compile(
    r"\b(?:previous|prior|history|remember|preserve|retain|resume|"
    r"same\s+[^.]{0,50}\s+as\s+before|last\s+(?:value|sample|state|change)|"
    r"earlier\s+(?:value|sample|state|change)|rollback|mispredict)\b",
    re.IGNORECASE,
)
_AUXILIARY_PATTERN = re.compile(
    r"\b(?:counter|counting|countdown|timer|shift(?:ing)?|history|previous|"
    r"consecutive|duration|index|position|byte|bit count)\b",
    re.IGNORECASE,
)
_SEQUENCE_PATTERN = re.compile(
    r"\b(?:sequence|pattern|protocol|packet|frame|serial|receive|transmit|"
    r"stage|phase|state machine|finite state|fsm)\b",
    re.IGNORECASE,
)


def _normalized_sentences(prompt: str) -> tuple[str, ...]:
    normalized = re.sub(r"[ \t]+", " ", prompt.replace("\r", ""))
    normalized = re.sub(r"\n(?!\s*\n)", " ", normalized)
    pieces = re.split(r"(?<=[.!?])\s+|\n\s*\n+", normalized)
    sentences: list[str] = []
    for piece in pieces:
        sentence = " ".join(piece.split()).strip(" -")
        if not sentence or re.match(r"^(?:input|output|inout)\b", sentence, re.I):
            continue
        if len(sentence) > 420:
            sentence = sentence[:417].rstrip() + "..."
        sentences.append(sentence)
    return tuple(sentences)


def _extract_exact_anchors(prompt: str) -> tuple[str, ...]:
    anchors: list[str] = []
    for pattern in (
        r"\b[01]{3,}\b(?!\s*[- ]?bits?\b)",
        r"\bexactly\s+(\d+)\b",
        r"\b(?:all|next|every|after)\s+(\d+)\s+(?:data\s+)?bits?\b",
        r"\b(\d+)\s+data\s+bits?\b",
        r"\b(\d+)\s+(?:or more\s+)?consecutive\b",
        r"\bfor\s+(\d+)\s+(?:clock\s+)?cycles?\b",
    ):
        for match in re.finditer(pattern, prompt, re.IGNORECASE):
            value = match.group(1) if match.lastindex else match.group(0)
            value = value.strip()
            if value not in anchors:
                anchors.append(value)
            if len(anchors) >= 10:
                return tuple(anchors)
    return tuple(anchors)


_QUALIFIER_TOKENS = {
    "left",
    "right",
    "valid",
    "ready",
    "enable",
    "enabled",
    "input",
    "output",
}


def _signal_alias_pattern(name: str) -> re.Pattern[str]:
    """Build a conservative natural-language alias for a public signal.

    This only uses the public port name.  It permits conservative morphological
    matches for the meaningful stem while preferring the exact signal spelling.
    """

    tokens = [token for token in name.lower().split("_") if token]
    stems: list[str] = []
    for token in tokens:
        if token in _QUALIFIER_TOKENS or len(token) < 3:
            continue
        stem = re.sub(r"(?:ing|ed)$", "", token)
        if len(stem) >= 3 and stem not in stems:
            stems.append(stem)
    alternatives = [re.escape(name), re.escape(name.replace("_", " "))]
    alternatives.extend(
        rf"{re.escape(stem)}(?:s|ed|ing|ion)?" for stem in stems
    )
    return re.compile(rf"\b(?:{'|'.join(alternatives)})\b", re.IGNORECASE)


def _mentioned_signals(text: str, signal_names: tuple[str, ...]) -> set[str]:
    return {
        name for name in signal_names if _signal_alias_pattern(name).search(text)
    }


def _event_condition(text: str, signal: str, *, default: int = 1) -> int:
    """Infer an explicitly stated binary event level near a public signal.

    The fallback of one represents the usual asserted-event convention.  This
    helper is intentionally conservative and is only called inside prose that
    already states a simultaneous-event priority relationship.
    """

    alias = _signal_alias_pattern(signal).pattern
    low = re.search(
        rf"(?:{alias})[\s\S]{{0,35}}(?:==?\s*0|\bis\s+0\b|low\b|"
        rf"deassert\w*|disappear\w*|absent\b|not\s+present)"
        rf"|(?:low\b|deassert\w*|absent\b|loss\s+of)"
        rf"[\s\S]{{0,25}}(?:{alias})",
        text,
        re.IGNORECASE,
    )
    high = re.search(
        rf"(?:{alias})[\s\S]{{0,35}}(?:==?\s*1|\bis\s+1\b|high\b|"
        rf"assert\w*|reappear\w*|present\b)"
        rf"|(?:high\b|assert\w*|return\s+of)"
        rf"[\s\S]{{0,25}}(?:{alias})",
        text,
        re.IGNORECASE,
    )
    if low and not high:
        return 0
    if high and not low:
        return 1
    return default


def _extract_priority_rules(
    prompt: str, semantic_inputs: tuple[str, ...]
) -> tuple[str, ...]:
    """Extract only explicit simultaneous-event precedence from public prose."""

    event_inputs = tuple(
        name
        for name in semantic_inputs
        if re.search(
            r"(?:^|_)(?:valid|ready|enable|en|reset|req|request|ack|start|stop|"
            r"load|ground|support|bump|collision|mispredict(?:ed)?|error|flush|clear|"
            r"set|push|pop|write|read)(?:_|$)",
            name,
            re.IGNORECASE,
        )
    )
    rules: list[str] = []
    for sentence in _normalized_sentences(prompt):
        lowered = sentence.lower()
        marker = "same cycle as"
        if marker in lowered:
            marker_index = lowered.index(marker)
            suffix = sentence[marker_index:]
            if re.search(
                r"\b(?:does not affect|is ignored|are ignored|has no effect)\b",
                suffix,
                re.IGNORECASE,
            ):
                lower_region = sentence[max(0, marker_index - 120) : marker_index]
                higher_region = sentence[
                    marker_index + len(marker) : marker_index + len(marker) + 140
                ]
                # Keep the condition immediately governed by "same cycle as".
                # A later "or when ..." clause may describe another state and
                # opposite signal edge, so merging both would lose polarity.
                higher_region = re.split(
                    r",\s*or\s+when\b|;", higher_region, maxsplit=1, flags=re.I
                )[0]
                lower_signals = _mentioned_signals(lower_region, event_inputs)
                higher_signals = _mentioned_signals(higher_region, event_inputs)
                for higher in sorted(higher_signals - lower_signals):
                    for lower in sorted(lower_signals - higher_signals):
                        higher_value = _event_condition(higher_region, higher)
                        lower_value = _event_condition(lower_region, lower)
                        rule = (
                            f"{higher}=={higher_value} overrides "
                            f"{lower}=={lower_value} when simultaneous"
                        )
                        if rule not in rules:
                            rules.append(rule)

        precedence = re.search(r"\btakes precedence\b", sentence, re.IGNORECASE)
        if precedence:
            higher_region = sentence[max(0, precedence.start() - 45) : precedence.start()]
            higher_signals = _mentioned_signals(higher_region, event_inputs)
            all_signals = _mentioned_signals(sentence, event_inputs)
            # Multiple higher-side controls may describe a conjunction.  Do not
            # weaken that into several incorrect pairwise priority claims.
            for higher in sorted(higher_signals) if len(higher_signals) == 1 else ():
                for lower in sorted(all_signals - higher_signals):
                    higher_value = _event_condition(higher_region, higher)
                    lower_value = _event_condition(sentence, lower)
                    rule = (
                        f"{higher}=={higher_value} overrides "
                        f"{lower}=={lower_value} when simultaneous"
                    )
                    if rule not in rules:
                        rules.append(rule)
    return tuple(rules)


def find_priority_contradictions(
    plan: str, contract: SemanticContract
) -> tuple[str, ...]:
    """Find explicit plan priority orders that reverse public priority rules."""

    contradictions: list[str] = []
    priority_lines = [
        line
        for line in plan.splitlines()
        if re.search(r"(?:priority|precedence|overrides?)|>", line, re.IGNORECASE)
    ]
    for rule in contract.priority_rules:
        match = re.fullmatch(
            r"(?P<higher>[A-Za-z_]\w*)(?:==(?P<higher_value>[01]))? "
            r"overrides (?P<lower>[A-Za-z_]\w*)(?:==(?P<lower_value>[01]))? "
            r"when simultaneous",
            rule,
        )
        if not match:
            continue
        higher = match.group("higher")
        lower = match.group("lower")
        higher_value = match.group("higher_value")
        lower_value = match.group("lower_value")
        higher_pattern = _signal_alias_pattern(higher)
        lower_pattern = _signal_alias_pattern(lower)
        for line in priority_lines:
            polarity_conflicts: list[str] = []
            for signal, required_value, pattern in (
                (higher, higher_value, higher_pattern),
                (lower, lower_value, lower_pattern),
            ):
                if required_value is None:
                    continue
                stated = re.search(
                    rf"{pattern.pattern}\s*(?:==|=|\bis\b)?\s*\(?\s*([01])\s*\)?",
                    line,
                    re.IGNORECASE,
                )
                if stated and stated.group(1) != required_value:
                    polarity_conflicts.append(
                        f"{signal} is stated as {stated.group(1)} instead of {required_value}"
                    )
            if polarity_conflicts:
                contradictions.append(
                    "The plan reverses an explicit event level ("
                    + "; ".join(polarity_conflicts)
                    + f"), but the public specification requires: {rule}."
                )
                break
            if ">" in line:
                parts = [part.strip() for part in line.split(">")]
                higher_positions = [
                    index for index, part in enumerate(parts) if higher_pattern.search(part)
                ]
                lower_positions = [
                    index for index, part in enumerate(parts) if lower_pattern.search(part)
                ]
                if (
                    higher_positions
                    and lower_positions
                    and min(lower_positions) < min(higher_positions)
                ):
                    contradictions.append(
                        f"The plan orders {lower} ahead of {higher}, but the public specification requires: {rule}."
                    )
                    break
            reversed_relation = re.search(
                rf"{lower_pattern.pattern}[\s\S]{{0,50}}"
                rf"(?:overrides?|takes precedence over|higher priority than)[\s\S]{{0,50}}"
                rf"{higher_pattern.pattern}",
                line,
                re.IGNORECASE,
            )
            if reversed_relation:
                contradictions.append(
                    f"The plan gives {lower} precedence over {higher}, but the public specification requires: {rule}."
                )
                break
    return tuple(dict.fromkeys(contradictions))


def extract_semantic_contract(
    prompt: str, design_contract: DesignContract
) -> SemanticContract:
    lowered = prompt.lower()
    sentences = _normalized_sentences(prompt)
    explicit_control = bool(
        {"finite_state_machine", "protocol"}.intersection(design_contract.features)
        or design_contract.operation in {"finite_state_machine", "protocol"}
    )
    explicit_moore_table = extract_explicit_moore_table(prompt, design_contract)
    from fpga_agent.public_state_logic import _graph_rows,extract_state_logic
    explicit_state_graph=bool(_graph_rows(prompt) is not None and design_contract.clock_ports
                              and extract_state_logic(design_contract,prompt) is None)
    temporal = bool(_TEMPORAL_PATTERN.search(prompt))
    priority = bool(_PRIORITY_PATTERN.search(prompt))
    # Holding the current register contents is not recovery of independent
    # behavioral history. Remove only this explicit local hold relation from
    # history scoring; other history clauses in the same prompt remain visible.
    history_text = re.sub(
        r"\b(?:retain|preserve)\s+(?:the\s+)?(?:(?:current|existing|old|previous)\s+)?"
        r"(?:state|value|contents)\b", "", prompt, flags=re.IGNORECASE)
    history = bool(_HISTORY_PATTERN.search(history_text))
    auxiliary = bool(_AUXILIARY_PATTERN.search(prompt))
    sequence = bool(_SEQUENCE_PATTERN.search(prompt))
    narrative_length = len(" ".join(prompt.split())) >= 650
    stage_markers = len(
        re.findall(
            r"\b(?:then|after(?:\s+that)?|followed by|until|before)\b",
            prompt,
            re.IGNORECASE,
        )
    )
    staged_behavior = bool(
        stage_markers >= 2
        or re.search(r"\(1\)[\s\S]{0,800}\(2\)", prompt, re.IGNORECASE)
    )

    enabled = bool(
        explicit_moore_table is None
        and
        design_contract.state_required
        and (
            explicit_state_graph
            or (explicit_control and (narrative_length or temporal or priority or auxiliary))
            or history
            or (
                staged_behavior
                and temporal
                and (auxiliary or len(design_contract.ports) >= 5)
            )
        )
    )
    if explicit_moore_table is not None:
        profile = "explicit_moore_table"
    elif history and not explicit_control:
        profile = "history_dependent_controller"
    elif "protocol" in design_contract.features or re.search(
        r"\b(?:protocol|packet|frame|serial|receiver|transmitter|ps/2|hdlc)\b",
        lowered,
    ):
        profile = "protocol_controller"
    elif explicit_control and auxiliary:
        profile = "state_machine_with_datapath"
    elif explicit_control:
        profile = "narrative_state_machine"
    else:
        profile = "sequential_controller"

    output_model = None
    if re.search(r"\bmoore(?:-type)?\b", prompt, re.IGNORECASE):
        output_model = "Moore"
    elif re.search(r"\bmealy(?:-type)?\b", prompt, re.IGNORECASE):
        output_model = "Mealy"

    semantic_inputs = tuple(
        port.name
        for port in design_contract.ports
        if port.direction == "input"
        and port.name not in design_contract.clock_ports
        and port.name not in design_contract.reset_ports
    )
    semantic_outputs = tuple(
        port.name for port in design_contract.ports if port.direction == "output"
    )
    priority_rules = _extract_priority_rules(prompt, semantic_inputs)

    evidence_patterns = (
        _TEMPORAL_PATTERN,
        _PRIORITY_PATTERN,
        _HISTORY_PATTERN,
        _SEQUENCE_PATTERN,
    )
    evidence: list[str] = []
    for sentence in sentences:
        if any(pattern.search(sentence) for pattern in evidence_patterns):
            if sentence not in evidence:
                evidence.append(sentence)
        if len(evidence) >= 8:
            break

    required_sections: list[str] = []
    if enabled:
        required_sections.extend(
            ["STATE_PHASE_MODEL", "TRANSITION_PRIORITY", "OUTPUT_TIMING"]
        )
        if temporal:
            required_sections.append("CYCLE_BOUNDARIES")
        if auxiliary or history:
            required_sections.append("AUXILIARY_STORAGE")
        required_sections.append("BOUNDARY_TRACES")

    return SemanticContract(
        enabled=enabled,
        profile=profile,
        output_model=output_model,
        requires_temporal_accounting=temporal,
        requires_priority_resolution=priority,
        requires_history=history,
        requires_auxiliary_storage=auxiliary or history,
        semantic_inputs=semantic_inputs,
        semantic_outputs=semantic_outputs,
        exact_anchors=_extract_exact_anchors(prompt) if enabled else (),
        priority_rules=priority_rules if enabled else (),
        evidence=tuple(evidence) if enabled else (),
        required_plan_sections=tuple(required_sections),
    )


def format_semantic_context(contract: SemanticContract, *, include_legacy_sections: bool = True) -> str:
    return contract.to_prompt(include_legacy_sections=include_legacy_sections)


def parse_semantic_plan(
    plan: str, contract: SemanticContract
) -> dict[str, str]:
    """Split an accepted labelled plan into inspectable semantic sections."""

    if not contract.enabled:
        return {}
    labels = "|".join(re.escape(item) for item in contract.required_plan_sections)
    header = re.compile(
        rf"(?im)^\s*(?:[-*]\s*)?(?P<label>{labels})\s*:\s*"
    )
    matches = list(header.finditer(plan))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(plan)
        content = plan[match.end() : end].strip()
        sections[match.group("label").upper()] = content
    return sections


_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "STATE_PHASE_MODEL": (
        r"state[/ ]phase model",
        r"state model",
        r"state phases?",
        r"define state phases?",
        r"modes? and phases?",
    ),
    "TRANSITION_PRIORITY": (
        r"transition priority",
        r"transition rules?",
        r"event priority",
        r"input conflicts?",
        r"priority resolution",
    ),
    "OUTPUT_TIMING": (
        r"output timing",
        r"output behavior",
        r"output semantics",
    ),
    "CYCLE_BOUNDARIES": (
        r"cycle boundaries",
        r"timing boundaries",
        r"cycle accounting",
        r"temporal boundaries",
    ),
    "AUXILIARY_STORAGE": (
        r"auxiliary storage",
        r"persistent storage",
        r"stored history",
        r"preserve(?:d)? [^:]{0,40}",
        r"remember(?:ed)? [^:]{0,40}",
    ),
    "BOUNDARY_TRACES": (
        r"boundary traces?",
        r"sanity traces?",
        r"boundary scenarios?",
        r"sanity checks?",
    ),
}


def normalize_semantic_plan(plan: str, contract: SemanticContract) -> str:
    """Canonicalize section labels without deciding whether their content is true.

    Content correctness is deliberately left to the independent semantic review;
    this function only prevents harmless wording differences from failing the
    structural gate.
    """

    if not contract.enabled:
        return plan
    normalized_lines: list[str] = []
    for line in plan.splitlines():
        updated = line
        for canonical in contract.required_plan_sections:
            aliases = (re.escape(canonical), *_SECTION_ALIASES.get(canonical, ()))
            for alias in aliases:
                match = re.match(
                    rf"^(?P<prefix>\s*(?:[-*]\s*)?)(?:\*\*)?(?:{alias})(?:\*\*)?\s*:\s*(?P<body>.*)$",
                    line,
                    re.IGNORECASE,
                )
                if match:
                    updated = (
                        f"{match.group('prefix')}{canonical}: {match.group('body')}"
                    )
                    break
            if updated != line:
                break
        normalized_lines.append(updated)
    return "\n".join(normalized_lines)
