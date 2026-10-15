from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from fpga_agent.design_contract import DesignContract
from fpga_agent.semantic_contract import SemanticContract


SEMANTIC_IR_MARKER = "SEMANTIC_IR_JSON"


@dataclass(frozen=True)
class SemanticIRIssue:
    severity: str
    code: str
    message: str


@dataclass
class SemanticIRValidationResult:
    ir: dict | None = None
    issues: list[SemanticIRIssue] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.ir is not None and not any(
            issue.severity == "error" for issue in self.issues
        )

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "ir": self.ir,
            "issues": [asdict(issue) for issue in self.issues],
        }


def semantic_ir_schema_prompt() -> str:
    """Return the compact public-contract IR schema shown to the planner."""

    return """SEMANTIC_IR_JSON: append one compact valid JSON object with this shape:
{"version":1,
 "states":[{"id":"stable_id","meaning":"public behavior"}],
 "inputs":[{"signal":"public_input","role":"event|control|data|qualifier","active_value":0_or_1_or_null}],
 "priorities":[{"higher":{"signal":"public_input","value":0_or_1},"lower":{"signal":"public_input","value":0_or_1},"context":"when it applies"}],
 "transitions":[{"from":"state_id_or_*","when":[{"signal":"public_input","value":0_or_1}],"to":"state_id_or_hold","updates":["brief public-derived update"]}],
 "outputs":[{"signal":"public_output","kind":"state_decode|combinational|registered|transition|datapath","latency_cycles":0,"asserted_in":["state_id"]}],
 "history":[{"id":"storage_id","captures":"condition","holds":"condition","restores":"condition"}],
 "reset":{"signal":"public_reset","active_value":0_or_1,"asynchronous":true_or_false,"state":"state_id"}}
Use only public port names and states derived from the public specification. Cover every listed semantic input and output exactly once in inputs/outputs. Represent reset in the dedicated reset field, not as wildcard or duplicate normal transitions. Normal transitions apply when reset is inactive. Do not invent a reset state; derive it from public wording. Use reset:null when the public interface has no reset. Use an empty list only when that concept truly does not apply. Do not encode reference RTL, hidden tests, task IDs, or implementation-specific signal names."""


def _balanced_json_object(text: str, start: int) -> str | None:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_semantic_ir(plan: str) -> dict | None:
    marker = re.search(rf"\b{SEMANTIC_IR_MARKER}\b\s*:\s*", plan, re.I)
    if marker:
        start = plan.find("{", marker.end())
    else:
        # Compact-card mode explicitly asks for a labelled JSON object, but
        # local models occasionally return the object alone. Accept that form
        # only when JSON begins the whole response; do not mine arbitrary JSON
        # fragments out of free-form planning prose.
        stripped = plan.strip()
        if not stripped.startswith("{"):
            return None
        start = plan.find("{")
    if start < 0:
        return None
    payload = _balanced_json_object(plan, start)
    if payload is None:
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def strip_semantic_ir(plan: str) -> str:
    """Remove the machine appendix while preserving the reviewed prose plan."""

    marker = re.search(rf"(?im)^\s*{SEMANTIC_IR_MARKER}\b\s*:\s*", plan)
    if not marker:
        return plan.strip()
    return plan[: marker.start()].rstrip()


def _error(result: SemanticIRValidationResult, code: str, message: str) -> None:
    result.issues.append(SemanticIRIssue("error", code, message))


def _string_items(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _objects(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _event_pair(value: object) -> tuple[str | None, int | None]:
    if not isinstance(value, dict):
        return None, None
    signal = value.get("signal")
    level = value.get("value")
    return (
        signal if isinstance(signal, str) else None,
        level if type(level) is int and level in {0, 1} else None,
    )


def validate_semantic_ir(
    plan: str,
    design_contract: DesignContract,
    semantic_contract: SemanticContract,
) -> SemanticIRValidationResult:
    """Validate planner IR using only facts extracted from the public task."""

    if not semantic_contract.enabled:
        return SemanticIRValidationResult(ir=None)
    ir = extract_semantic_ir(plan)
    result = SemanticIRValidationResult(ir=ir)
    if ir is None:
        _error(
            result,
            "semantic_ir_missing_or_invalid_json",
            "The semantic plan must end with one parseable SEMANTIC_IR_JSON object.",
        )
        return result

    if ir.get("version") != 1:
        _error(result, "semantic_ir_version", "SEMANTIC_IR_JSON version must be 1.")

    public_inputs = {
        port.name for port in design_contract.ports if port.direction == "input"
    }
    public_outputs = {
        port.name for port in design_contract.ports if port.direction == "output"
    }

    states = _objects(ir.get("states"))
    state_ids = [item.get("id") for item in states if isinstance(item.get("id"), str)]
    if not state_ids:
        _error(result, "semantic_ir_states_missing", "At least one semantic state/phase is required.")
    if len(state_ids) != len(set(state_ids)):
        _error(result, "semantic_ir_duplicate_state", "State identifiers must be unique.")
    state_set = set(state_ids)

    inputs = _objects(ir.get("inputs"))
    input_names = [item.get("signal") for item in inputs if isinstance(item.get("signal"), str)]
    missing_inputs = sorted(set(semantic_contract.semantic_inputs) - set(input_names))
    duplicate_inputs = sorted({name for name in input_names if input_names.count(name) > 1})
    unknown_inputs = sorted(set(input_names) - public_inputs)
    if missing_inputs:
        _error(result, "semantic_ir_inputs_uncovered", "IR inputs omit: " + ", ".join(missing_inputs) + ".")
    if duplicate_inputs:
        _error(result, "semantic_ir_duplicate_input", "IR inputs repeat: " + ", ".join(duplicate_inputs) + ".")
    if unknown_inputs:
        _error(result, "semantic_ir_unknown_input", "IR inputs are not public ports: " + ", ".join(unknown_inputs) + ".")
    allowed_roles = {"event", "control", "data", "qualifier"}
    for item in inputs:
        signal = item.get("signal", "<missing>")
        if item.get("role") not in allowed_roles:
            _error(result, "semantic_ir_input_role", f"Input {signal!r} has an invalid role.")
        active = item.get("active_value")
        if active is not None and not (type(active) is int and active in {0, 1}):
            _error(result, "semantic_ir_input_level", f"Input {signal!r} active_value must be 0, 1, or null.")

    outputs = _objects(ir.get("outputs"))
    output_names = [item.get("signal") for item in outputs if isinstance(item.get("signal"), str)]
    missing_outputs = sorted(set(semantic_contract.semantic_outputs) - set(output_names))
    duplicate_outputs = sorted({name for name in output_names if output_names.count(name) > 1})
    unknown_outputs = sorted(set(output_names) - public_outputs)
    if missing_outputs:
        _error(result, "semantic_ir_outputs_uncovered", "IR outputs omit: " + ", ".join(missing_outputs) + ".")
    if duplicate_outputs:
        _error(result, "semantic_ir_duplicate_output", "IR outputs repeat: " + ", ".join(duplicate_outputs) + ".")
    if unknown_outputs:
        _error(result, "semantic_ir_unknown_output", "IR outputs are not public ports: " + ", ".join(unknown_outputs) + ".")
    allowed_output_kinds = {"state_decode", "combinational", "registered", "transition", "datapath"}
    for item in outputs:
        signal = item.get("signal", "<missing>")
        kind = item.get("kind")
        if kind not in allowed_output_kinds:
            _error(result, "semantic_ir_output_kind", f"Output {signal!r} has an invalid kind.")
        if semantic_contract.output_model == "Moore" and kind == "transition":
            _error(
                result,
                "semantic_ir_moore_output_kind",
                f"Moore output {signal!r} cannot be modeled as a transition/input-dependent pulse.",
            )
        latency = item.get("latency_cycles")
        if type(latency) is not int or latency < 0:
            _error(result, "semantic_ir_output_latency", f"Output {signal!r} latency_cycles must be a non-negative integer.")
        asserted = _string_items(item.get("asserted_in"))
        bad_states = sorted(set(asserted) - state_set)
        if bad_states:
            _error(result, "semantic_ir_output_state", f"Output {signal!r} references unknown states: {', '.join(bad_states)}.")

    transitions = _objects(ir.get("transitions"))
    if not transitions:
        _error(result, "semantic_ir_transitions_missing", "At least one transition rule is required.")
    for index, transition in enumerate(transitions):
        source = transition.get("from")
        target = transition.get("to")
        if source not in state_set and source != "*":
            _error(result, "semantic_ir_transition_source", f"Transition {index} has unknown source state {source!r}.")
        if target not in state_set and target != "hold":
            _error(result, "semantic_ir_transition_target", f"Transition {index} has unknown target state {target!r}.")
        conditions = _objects(transition.get("when"))
        for condition in conditions:
            signal, level = _event_pair(condition)
            if signal not in public_inputs:
                _error(result, "semantic_ir_transition_input", f"Transition {index} uses non-public input {signal!r}.")
            if level is None:
                _error(result, "semantic_ir_transition_level", f"Transition {index} requires a binary condition value.")

    priorities = _objects(ir.get("priorities"))
    parsed_priorities: set[tuple[str, int, str, int]] = set()
    event_signals: set[str] = set()
    for transition in transitions:
        for condition in _objects(transition.get("when")):
            signal, _level = _event_pair(condition)
            if signal:
                event_signals.add(signal)
    for index, priority in enumerate(priorities):
        higher_signal, higher_value = _event_pair(priority.get("higher"))
        lower_signal, lower_value = _event_pair(priority.get("lower"))
        if higher_signal not in public_inputs or lower_signal not in public_inputs:
            _error(result, "semantic_ir_priority_input", f"Priority {index} must use public input ports.")
        if higher_value is None or lower_value is None:
            _error(result, "semantic_ir_priority_level", f"Priority {index} must preserve binary event levels.")
        if higher_signal and lower_signal and higher_value is not None and lower_value is not None:
            parsed_priorities.add((higher_signal, higher_value, lower_signal, lower_value))
            event_signals.update((higher_signal, lower_signal))
    reset = ir.get("reset")
    if (
        isinstance(reset, dict)
        and reset.get("signal") in design_contract.reset_ports
    ):
        # A reset is represented by the dedicated IR reset field. Requiring
        # it again in ordinary transitions would reject correct async resets.
        event_signals.add(reset["signal"])
    uncovered_controls = sorted(
        item.get("signal")
        for item in inputs
        if item.get("role") in {"event", "control"}
        and isinstance(item.get("signal"), str)
        and item.get("signal") not in event_signals
    )
    if uncovered_controls:
        _error(
            result,
            "semantic_ir_control_flow_uncovered",
            "Event/control inputs never appear in transitions or priorities: "
            + ", ".join(uncovered_controls)
            + ".",
        )
    for rule in semantic_contract.priority_rules:
        match = re.fullmatch(
            r"([A-Za-z_]\w*)==([01]) overrides ([A-Za-z_]\w*)==([01]) when simultaneous",
            rule,
        )
        if match and (
            match.group(1), int(match.group(2)), match.group(3), int(match.group(4))
        ) not in parsed_priorities:
            _error(result, "semantic_ir_priority_uncovered", f"IR priorities must preserve: {rule}.")

    history = _objects(ir.get("history"))
    if semantic_contract.requires_history and not history:
        _error(result, "semantic_ir_history_missing", "The public task requires preserved history, but IR history is empty.")

    if design_contract.reset_ports:
        if not isinstance(reset, dict):
            _error(result, "semantic_ir_reset_missing", "The public reset contract must be represented in IR.")
        else:
            signal = reset.get("signal")
            if signal not in design_contract.reset_ports:
                _error(result, "semantic_ir_reset_signal", "IR reset must use a public reset port.")
            required_level = 0 if design_contract.reset_polarity == "active_low" else 1 if design_contract.reset_polarity == "active_high" else None
            if required_level is not None and reset.get("active_value") != required_level:
                _error(result, "semantic_ir_reset_polarity", f"IR reset active_value must be {required_level}.")
            asynchronous = reset.get("asynchronous")
            required_async = design_contract.reset_style == "asynchronous"
            if design_contract.reset_style and asynchronous is not required_async:
                _error(result, "semantic_ir_reset_style", f"IR reset asynchronous must be {str(required_async).lower()}.")
            reset_state = reset.get("state")
            if reset_state is not None and reset_state not in state_set:
                _error(result, "semantic_ir_reset_state", f"IR reset references unknown state {reset_state!r}.")
    elif reset is not None:
        _error(result, "semantic_ir_unrequested_reset", "IR adds reset behavior absent from the public interface.")

    return result


def format_validated_semantic_ir(ir: dict) -> str:
    return json.dumps(ir, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def format_semantic_card_plan(ir: dict, contract: SemanticContract) -> str:
    """Render a validated semantic card as the plan consumed by RTL generation.

    The planner is asked for JSON only on simple narrative state-machine tasks.
    Rendering the human-readable headings here, rather than asking the model to
    produce both prose and JSON, keeps the public semantic decisions intact and
    avoids treating formatting omissions as a reason to guess RTL.
    """

    states = _objects(ir.get("states"))
    transitions = _objects(ir.get("transitions"))
    outputs = _objects(ir.get("outputs"))
    priorities = _objects(ir.get("priorities"))
    reset = ir.get("reset")

    state_text = "; ".join(
        f"{item.get('id')}: {item.get('meaning')}" for item in states
    ) or "No states were supplied."
    transition_text = json.dumps(
        {"transitions": transitions, "priorities": priorities},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    output_text = json.dumps(
        {"outputs": outputs, "reset": reset},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    boundary_text = (
        "Check reset behavior, every listed transition condition, and every "
        "simultaneous-event priority exactly as represented in the card."
    )
    sections = {
        "STATE_PHASE_MODEL": state_text,
        "TRANSITION_PRIORITY": transition_text,
        "OUTPUT_TIMING": output_text,
        "CYCLE_BOUNDARIES": boundary_text,
        "AUXILIARY_STORAGE": json.dumps(
            {"history": _objects(ir.get("history"))},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "BOUNDARY_TRACES": boundary_text,
    }
    lines = [
        f"{section}: {sections[section]}"
        for section in contract.required_plan_sections
    ]
    lines.append("SEMANTIC_IR_JSON: " + format_validated_semantic_ir(ir))
    return "\n".join(lines)
