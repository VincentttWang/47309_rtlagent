"""Bounded public-only planning for datapaths, control and combinational logic."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path

from fpga_agent.design_contract import DesignContract
from fpga_agent.llm import GenerationTimeoutError, reasoning_request_policy
from fpga_agent.semantic_review import review_semantic_plan, unconfirmed_plan_can_continue
from fpga_agent.trace import record as trace_record
from fpga_agent.semantic_contract import MODULE_SCOPE_GUIDANCE


MAX_SEMANTIC_PROPOSALS = 5
MAX_FORMAT_REPAIRS_PER_PROPOSAL = 2


def recover_behavior_checklist(*, task, semantic_contract, client, config,
                               run_dir: Path, timeout_seconds: float):
    """One independent alternate representation, never a patch to rejected intent.

    A rejection binds the rejected proposal, not a new public-only derivation.
    The new checklist must pass its own review; this is never a format bypass.
    """
    result = {"status": "unavailable", "plan_accepted": False,
              "rejected_plan_supplied": False, "behavioral_verification_required": True}
    if timeout_seconds < 15:
        return None, dict(result, reason="insufficient_shared_planning_budget")
    run_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    system = ("Independently derive a concise behavioral checklist from ONLY the public specification. "
        "No previous plan is supplied. Do not write RTL or JSON. Use six short sections: "
        "INTERFACE: exact port names/directions/widths; UPDATES: storage and old-value next-state behavior "
        "or explicitly no storage; OUTPUTS: each public output equation/mapping and visibility timing; "
        "CONTROLS: reset, priority and hold conditions only when specified; "
        "SCENARIOS: at least one concrete input/history and expected public behavior, not a promise to check; "
        "UNCERTAINTIES: genuinely unspecified facts, or none. Define every auxiliary symbol. "
        "Do not invent initial values, control priority or latency. Keep below 4000 characters."
        + MODULE_SCOPE_GUIDANCE)
    try:
        response = client.generate(model=config.model, messages=[{"role": "system", "content": system},
            {"role": "user", "content": "ORIGINAL PUBLIC SPECIFICATION:\n" + task.prompt}],
            temperature=config.temperature, top_p=config.top_p, max_tokens=min(2048, config.planning_max_tokens),
            reasoning_effort="low", timeout_seconds=timeout_seconds / 2, stream=True,
            seed=None if config.seed is None else config.seed + 700001)
        text = response.text.strip()
        (run_dir / "checklist.txt").write_text(text, encoding="utf-8")
        fields = ("INTERFACE", "UPDATES", "OUTPUTS", "CONTROLS", "SCENARIOS", "UNCERTAINTIES")
        matches = list(re.finditer(r"\b(" + "|".join(fields) + r")\s*:", text, re.I))
        complete = (len(matches) == len(fields) and {m[1].upper() for m in matches} == set(fields)
            and all(text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip()
                    for i,m in enumerate(matches)))
        if response.finish_reason in ("length", "timeout") or not complete or len(text)>6000:
            result["reason"] = "incomplete_alternate_representation"
        else:
            remaining = timeout_seconds - (time.monotonic() - started)
            review = review_semantic_plan(client=client, model=config.model, public_prompt=task.prompt,
                semantic_contract=semantic_contract, plan=text, top_p=config.top_p, seed=config.seed,
                timeout_seconds=max(0.0, remaining), confirm_rejection=True)
            result["semantic_review"] = review.to_dict()
            if review.accepted:
                result.update(status="independent_checklist_accepted", plan_accepted=True)
            elif review.output_valid:
                result.update(status="semantic_rejected", confirmed_semantic_conflict=True)
            else:
                result.update(status="review_unavailable")
    except (TimeoutError, ValueError, OSError) as error:
        result["reason"] = type(error).__name__
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    trace_record("planning_checklist_recovery", **result)
    return (text if result["plan_accepted"] else None), result


def format_only_failure(metadata: dict | None) -> bool:
    """A fresh solve may recover format failure, never a known contract conflict."""
    if ((metadata or {}).get("checklist_recovery") or {}).get("confirmed_semantic_conflict"):
        return False
    if (metadata or {}).get('status') == 'semantic_card_rejected':
        # Schema/completeness recovery is shared by both planner encodings.
        # Unknown ports, reset/priority contradictions and semantic objections
        # cannot enter this path.
        allowed={'truncated_semantic_card','empty_semantic_card','semantic_ir_missing_or_invalid_json'}
        issues=[issue for phase in ('initial','retry')
                for issue in (((metadata or {}).get(phase) or {}).get('validation') or {}).get('issues',[])]
        return bool(issues) and all(i.get('code') in allowed for i in issues)
    attempts = (metadata or {}).get("attempts", [])
    return bool(attempts) and all(
        item.get("status") == "schema_rejected" and item.get("issues")
        and all(str(issue).startswith(("compact_plan_truncated:", "compact_plan_invalid_json:",
                                       "compact_plan_invalid_schema:", "compact_plan_incomplete:",
                                       "compact_plan_overlong:")) for issue in item["issues"])
        for item in attempts
    )


def plan_behavior_signature(card: dict) -> str:
    """Compare the complete structured plan, not JSON layout.

    This detects repeats, not logical equivalence. A different signature must
    still undergo fresh review; a matching one never turns a rejection into a pass.
    Boundary checks can define actual equations, so they cannot be discarded
    as mere commentary when deciding whether a candidate has changed.
    """
    def normalize(value):
        if isinstance(value, str): return " ".join(value.split())
        if isinstance(value, list): return [normalize(item) for item in value]
        if isinstance(value, dict): return {key: normalize(item) for key, item in value.items()}
        return value
    return json.dumps(normalize({key: card.get(key) for key in
        ("design_type", "ports", "clock_reset", "registers", "states", "rules", "outputs", "boundary_checks", "unresolved")}),
        sort_keys=True, ensure_ascii=False, separators=(",", ":"))
FORMAT_ROW_KEYS = {
    "root.unresolved (optional metadata)": ["if supplied, a list of genuine uncertainties; omission is unknown, not proof of no uncertainty"],
    "root.boundary_checks (REQUIRED, never empty)": ["at least one concrete model-derived stimulus/history and expected behavior from public text"],
    "ports[]": ["name", "direction", "width"],
    "clock_reset": ["clock", "edge", "reset"],
    "clock_reset.reset (when specified)": ["signal", "style", "polarity", "effect"],
    "registers[]": ["name", "width", "update", "initial"],
    "outputs[]": ["name", "width", "expression", "timing", "latency_cycles"],
    "rules[]": ["condition", "effect"],
    "states[]": ["name", "outputs"],
}


PLAN_SYSTEM = """Produce one compact implementation-plan JSON object, not RTL or prose.
Use this common schema for every design; only registers/states/rules/unresolved
may be empty when inapplicable. outputs and boundary_checks MUST NOT be empty.
Every design needs at least one concrete public-derived scenario, not a promise
to check later. Do not
force a combinational circuit or datapath into an FSM. Do not invent reset,
initial values, memory or latency. Public text is authoritative.
{"schema_version":1,"design_type":"combinational or sequential",
 "ports":[{"name":"public port","direction":"input or output","width":1}],
 "clock_reset":{"clock":null,"edge":null,"reset":null},
 "registers":[{"name":"internal register","width":1,"update":"condition and next value using OLD sampled values","initial":null}],
 "outputs":[{"name":"public output","width":1,"expression":"concrete mapping or equation","timing":"combinational or registered","latency_cycles":null}],
 "rules":[{"condition":"condition","effect":"concrete effect, including priority if specified"}],
 "states":[{"name":"state if needed","outputs":"state output mapping"}],
 "boundary_checks":["concrete index endpoints, signedness, control overlap or cycle trace"],
 "unresolved":["genuinely unspecified behavior; never invent an answer"]}
clock_reset.edge is posedge/negedge/null. reset is null when absent, otherwise
{"signal":"public reset port","style":"synchronous or asynchronous or null",
 "polarity":"active_high or active_low or null","effect":"specified effects only"}.
registers.initial is null unless initialization is explicitly specified; a
specified value may be a string expression or JSON integer. states.outputs is
a nonempty string equation or an object mapping output names to scalar values.
State which sampled values participate in each sequential update and exactly
when an output becomes visible. Distinguish a history register from a registered
output: do not add a second pipeline stage by confusing these responsibilities.
timing=combinational means the output continuously evaluates its expression,
even if that expression reads a register. timing=registered means the output
itself is stored on the edge: describe its RHS using pre-edge sampled values,
or explicitly describe the next-state expression; latency 0 does not change
nonblocking-assignment semantics. Never ambiguously mix those two meanings.
For wide vectors use symbolic ranges, not hundreds of repeated per-bit rows.
For index-sensitive equations put up to three grounded JSON witness objects
in boundary_checks, following the shared public index audit. Include the probed
scalar/word expression in the relevant output/update equation as well. A check
is a model-authored assertion for independent review, not a supplied answer.
Define every auxiliary next-state symbol and its endpoints in the plan; promises
to check a boundary are not its equation. Scope each conditional rule to the
applicable state. Unconditional payload collection must not inherit a predicate
that applies only while searching for the start of a transaction.
Return complete JSON only, preferably below 6000 characters. A final object,
not unfinished thinking, is required. Schema validity is not semantic proof.
"""


def _normalize_unspecified_metadata(card: dict, contract: DesignContract | None = None) -> list[str]:
    """Canonicalize missing uncertainty markers, never equations or timing."""
    normalized = []
    for collection, field in (("outputs", "latency_cycles"), ("registers", "initial")):
        rows = card.get(collection)
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if isinstance(row, dict) and field not in row:
                row[field] = None
                normalized.append(f"{collection}[{index}].{field}: missing -> null (unspecified)")
    cr = card.get('clock_reset')
    if contract is not None and isinstance(cr, dict) and isinstance(cr.get('reset'), str):
        signal = cr['reset']
        level = {'active_high': 1, 'active_low': 0}.get(contract.reset_polarity)
        # Expand a scalar spelling only if a model-written rule ALREADY gives
        # its exact active condition and effect. Never invent reset values.
        if signal in contract.reset_ports and level is not None:
            conditions = {signal if level else '!' + signal,
                          signal + '==' + str(level), signal + "==1'b" + str(level)}
            rules = card.get('rules')
            effects = [row.get('effect') for row in (rules if isinstance(rules, list) else [])
                if isinstance(row, dict) and isinstance(row.get('condition'), str)
                and re.sub(r'\s+', '', row['condition']) in conditions
                and isinstance(row.get('effect'), str) and row['effect'].strip()]
            if len(effects) == 1:
                cr['reset'] = dict(signal=signal, style=contract.reset_style,
                    polarity=contract.reset_polarity, effect=effects[0])
                normalized.append('clock_reset.reset: scalar -> object using public event metadata and existing reset rule')
    return normalized


def _check_row_fields(row, path: str, fields: dict, issues: list[str]) -> bool:
    """Give exact paths/types; reuse for all planning families and interfaces."""
    if not isinstance(row, dict):
        issues.append(f"compact_plan_invalid_schema: {path} must be an object")
        return False
    valid = True
    for field, (predicate, requirement) in fields.items():
        if field not in row:
            issues.append(f"compact_plan_invalid_schema: {path}.{field} is missing; required: {requirement}")
            valid = False
        elif not predicate(row[field]):
            issues.append(f"compact_plan_invalid_schema: {path}.{field} must be {requirement}; "
                          f"received {json.dumps(row[field], ensure_ascii=False)}")
            valid = False
    extra = sorted(set(row) - set(fields))
    if extra:
        issues.append(f"compact_plan_invalid_schema: {path} has unexpected fields: {', '.join(extra)}")
        valid = False
    return valid


def _nonempty_string(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _positive_integer(value) -> bool:
    return type(value) is int and value > 0


def validate_compact_plan(text: str, contract: DesignContract) -> tuple[dict | None, list[str]]:
    """Check structure and public interface facts, never manufacture behavior."""
    issues = []
    try:
        card = json.loads(text)
    except (ValueError, TypeError):
        return None, ["compact_plan_invalid_json: require one complete final JSON object"]
    if not isinstance(card, dict):
        return None, ["compact_plan_invalid_schema: root must be an object"]
    _normalize_unspecified_metadata(card, contract)
    required = {"schema_version", "design_type", "ports", "clock_reset", "registers",
                "outputs", "rules", "states", "boundary_checks"}
    for field in sorted(required - set(card)):
        issues.append(f"compact_plan_invalid_schema: root.{field} is missing")
    for field in sorted(set(card) - required - {"unresolved"}):
        issues.append(f"compact_plan_invalid_schema: root.{field} is unexpected")
    if type(card.get("schema_version")) is not int or card["schema_version"] != 1:
        issues.append("compact_plan_invalid_schema: root.schema_version must be integer 1")
    if len(json.dumps(card, ensure_ascii=False, separators=(",", ":"))) > 8000:
        issues.append("compact_plan_overlong: compress symbolic rules; do not enumerate every bit")
    if card.get("design_type") not in ("combinational", "sequential"):
        issues.append("compact_plan_invalid_schema: unknown design_type")
    elif contract.design_type in ("combinational", "sequential") and card["design_type"] != contract.design_type:
        issues.append("compact_plan_contract_mismatch: design_type disagrees with public contract")
    list_keys = ("ports", "registers", "outputs", "rules", "states", "boundary_checks")
    if "unresolved" in card:
        list_keys += ("unresolved",)
    bad_lists = [key for key in list_keys if not isinstance(card.get(key), list)]
    if bad_lists:
        return None, issues + [f"compact_plan_invalid_schema: root.{key} must be a list" for key in bad_lists]
    ports = card["ports"]
    port_validity = [_check_row_fields(p, f"ports[{index}]", {
        "name": (_nonempty_string, "a nonempty string"),
        "direction": (lambda v: v in ("input", "output", "inout"), "input/output/inout"),
        "width": (_positive_integer, "a positive integer (not a boolean)"),
    }, issues) for index, p in enumerate(ports)]
    if all(port_validity):
        known_width = {p.name: p.width_known for p in contract.ports}
        actual = [(p["name"], p["direction"], p["width"] if known_width.get(p["name"], True) else None) for p in ports]
        expected = [(p.name, p.direction, p.width if p.width_known else None) for p in contract.ports]
        if sorted(actual) != sorted(expected):
            issues.append("compact_plan_interface_mismatch: ports/widths must exactly match public interface")
    cr = card.get("clock_reset")
    if _check_row_fields(cr, "clock_reset", {
        "clock": (lambda v: v is None or _nonempty_string(v), "null or a nonempty public clock name"),
        "edge": (lambda v: v in (None, "posedge", "negedge"), "null/posedge/negedge"),
        "reset": (lambda v: v is None or isinstance(v, dict), "null or a reset object"),
    }, issues):
        clock = cr["clock"]
        if contract.clock_ports and clock not in contract.clock_ports or not contract.clock_ports and clock is not None:
            issues.append("compact_plan_contract_mismatch: clock must match public interface")
        if cr["edge"] not in (None, "posedge", "negedge") or contract.clock_edge and cr["edge"] != contract.clock_edge:
            issues.append("compact_plan_contract_mismatch: sampling edge disagrees with public contract")
        reset = cr["reset"]
        if not contract.reset_ports:
            if reset is not None:
                issues.append("compact_plan_contract_mismatch: do not invent a reset")
        elif not _check_row_fields(reset, "clock_reset.reset", {
            "signal": (_nonempty_string, "a nonempty public reset name"),
            "style": (lambda v: v in (None, "synchronous", "asynchronous"), "null/synchronous/asynchronous"),
            "polarity": (lambda v: v in (None, "active_high", "active_low"), "null/active_high/active_low"),
            "effect": (_nonempty_string, "a nonempty specified-effects string"),
        }, issues):
            pass
        else:
            if reset["signal"] not in contract.reset_ports:
                issues.append("compact_plan_contract_mismatch: unknown reset signal")
            for field, expected in (("style", contract.reset_style), ("polarity", contract.reset_polarity)):
                allowed = (None, "synchronous", "asynchronous") if field == "style" else (None, "active_high", "active_low")
                if reset[field] not in allowed or expected and reset[field] != expected:
                    issues.append("compact_plan_contract_mismatch: reset " + field)
            if not isinstance(reset["effect"], str) or not reset["effect"].strip():
                issues.append("compact_plan_invalid_schema: reset effect missing")
    for index, row in enumerate(card["registers"]):
        _check_row_fields(row, f"registers[{index}]", {
            "name": (_nonempty_string, "a nonempty string"),
            "width": (_positive_integer, "a positive integer (not a boolean)"),
            "update": (_nonempty_string, "a nonempty condition/next-value string using sampled values"),
            "initial": (lambda v: v is None or type(v) in (str, int), "null or a specified string/integer; null means no declared initialization"),
        }, issues)
    if contract.design_type == "combinational" and (card["registers"] or card["states"]):
        issues.append("compact_plan_contract_mismatch: combinational design cannot add state")
    outputs = card["outputs"]
    output_validity = [_check_row_fields(o, f"outputs[{index}]", {
        "name": (_nonempty_string, "a nonempty public output name"),
        "width": (_positive_integer, "a positive integer (not a boolean)"),
        "expression": (_nonempty_string, "a nonempty concrete equation/mapping string"),
        "timing": (lambda v: v in ("combinational", "registered"), "combinational/registered, describing the output itself"),
        "latency_cycles": (lambda v: v is None or type(v) is int and v >= 0, "null (unspecified) or a nonnegative integer (not a boolean)"),
    }, issues) for index, o in enumerate(outputs)]
    if all(output_validity):
        expected = [(p.name, p.width) for p in contract.ports if p.direction == "output"]
        if sorted((o["name"], o["width"]) for o in outputs) != sorted(expected):
            issues.append("compact_plan_interface_mismatch: output coverage/width mismatch")
        if contract.design_type == "combinational" and any(o["timing"] != "combinational" or o["latency_cycles"] not in (None, 0) for o in outputs):
            issues.append("compact_plan_contract_mismatch: unrequested registered output/latency")
    for index, row in enumerate(card["rules"]):
        _check_row_fields(row, f"rules[{index}]", {
            "condition": (_nonempty_string, "a nonempty condition string"),
            "effect": (_nonempty_string, "a nonempty concrete effect string"),
        }, issues)
    for index, row in enumerate(card["states"]):
        if not _check_row_fields(row, f"states[{index}]", {
            "name": (_nonempty_string, "a nonempty state name"),
            "outputs": (lambda v: isinstance(v, (str, dict)), "a nonempty string equation or output-name-to-scalar object"),
        }, issues):
            continue
        state_outputs = row["outputs"]
        valid_outputs = (
            isinstance(state_outputs, str) and bool(state_outputs.strip())
            or isinstance(state_outputs, dict) and bool(state_outputs)
            and all(isinstance(k, str) and bool(k.strip())
                    and type(v) in (str, int, bool)
                    and (not isinstance(v, str) or bool(v.strip()))
                    for k, v in state_outputs.items())
        )
        if not isinstance(row["name"], str) or not row["name"].strip() or not valid_outputs:
            issues.append(f"compact_plan_invalid_schema: states[{index}].name must be a nonempty string; "
                          "outputs must be a nonempty string equation or output-name-to-scalar object")
    for index, value in enumerate(card["boundary_checks"]):
        # These are optional observations, not the design itself. Unsupported
        # witness arithmetic is audited as unknown rather than losing a complete
        # model-written design. Keep objects intact for independent review.
        if not ((isinstance(value, str) and value.strip()) or
                (isinstance(value, dict) and value)):
            issues.append(f"compact_plan_invalid_schema: boundary_checks[{index}] must be a nonempty string or object")
    if any(not isinstance(v, str) or not v.strip() for v in card.get("unresolved", [])):
        issues.append("compact_plan_invalid_schema: unresolved must contain nonempty strings")
    if not card["boundary_checks"]:
        issues.append("compact_plan_incomplete: root.boundary_checks is empty; provide at least one concrete "
                      "public-derived stimulus/history and expected behavior, not an empty list or a promise")
    if not outputs:
        issues.append("compact_plan_incomplete: root.outputs must contain every public output equation")
    return (None if issues else card), issues


def build_compact_plan(*, task, contract, semantic_contract, public_context, client,
                       config, run_dir: Path, timeout_seconds: float, planning_effort,
                       knowledge_base=None):
    """Five semantic proposals, each with two format repairs, under ONE deadline."""
    started = time.monotonic()
    attempts, feedback = [], []
    # Reserve a different representation inside the same planning budget,
    # instead of spending every second on repairing the same JSON structure.
    recovery_reserve = min(60.0, timeout_seconds * 0.25) if config.self_test_enabled and timeout_seconds >= 120 else 0.0
    proposal_budget = timeout_seconds - recovery_reserve
    endpoint = getattr(client, "endpoint", "")
    native_r1 = reasoning_request_policy(config.model, None)["mode"] == "native_r1_reasoning"
    qwen_switch = "qwen3" in config.model.lower() and not native_r1 and urllib.parse.urlparse(endpoint).port != 11434
    gpt_oss = reasoning_request_policy(config.model, None)["mode"] == "gpt_oss_reasoning_levels"
    proposal_index, format_repairs = 0, 0
    previous_content = None
    last_format_issues = None
    rejected_behaviors = {}
    independent_rebuild_pending = False
    independent_rebuild_used = False
    max_draft_calls = MAX_SEMANTIC_PROPOSALS * (1 + MAX_FORMAT_REPAIRS_PER_PROPOSAL)
    for index in range(max_draft_calls):
        if proposal_index >= MAX_SEMANTIC_PROPOSALS:
            break
        remaining = proposal_budget - (time.monotonic() - started)
        if remaining <= 0:
            break
        prompt = public_context + "\n" + MODULE_SCOPE_GUIDANCE
        independent_rebuild = independent_rebuild_pending
        independent_rebuild_pending = False
        guidance = []
        format_recovery_mode = None
        if feedback:
            prompt += "\n\nCORRECT THESE PUBLIC-ONLY VALIDATION ISSUES:\n" + "\n".join(feedback)
            if format_repairs:
                stalled = format_repairs >= 2 or tuple(feedback) == last_format_issues
                format_recovery_mode = "schema_rebuild" if stalled else "path_specific"
                prompt += ("\n\nTARGETED COMPLETION: retain unrelated proposed equations, "
                           "state transitions and timing intent as fallible proposals, not accepted facts. "
                           "Correct the listed paths to the supplied schema. Derive missing behavioral "
                           "content from the public text; do not invent it to satisfy a container shape. "
                           "Public interface requirements still apply. Return the entire corrected object.")
                prompt += ("\nFields not diagnosed are not rejected by this mechanical check; this is NOT semantic acceptance. "
                           "For each missing behavior/check field, derive its content yourself from the public text. "
                           "In particular root.boundary_checks is mandatory for ALL designs, including simple ones; "
                           "it may never be []. Supply a concrete scenario and expected behavior, not a placeholder.\n"
                           "REQUIRED FIELD CHECKLIST:\n" + json.dumps(FORMAT_ROW_KEYS, ensure_ascii=False))
                if stalled:
                    prompt += (
                        "\n\nSCHEMA REBUILD: the previous format repair did not resolve the validation paths. "
                        "Do not repeat the unchanged object. Rebuild its JSON containers from this key checklist, "
                        "retaining unrelated proposed behavioral values and fixing the diagnosed missing/invalid fields. "
                        "Check every listed field before returning ONE complete final object. "
                        "Any newly completed equation, timing choice, reset or scenario needs public support and fresh review.\n"
                        + json.dumps(FORMAT_ROW_KEYS, ensure_ascii=False)
                    )
            if knowledge_base is not None and not format_repairs:
                guidance = knowledge_base.retrieve(category="semantic_check_failed", diagnostics=feedback, limit=2)
                if guidance:
                    prompt += "\n\nMATCHED DIAGNOSTIC GUIDANCE (not a reference answer):\n" + "\n".join(
                        item for entry in guidance for item in entry.guidance)
        # No raw thought is ever supplied to a retry or code generation.
        if format_repairs and previous_content is not None:
            prompt += "\n\nCURRENT FINAL-CONTENT OBJECT TO REPAIR:\n" + previous_content
        elif not independent_rebuild and attempts and attempts[-1].get("card"):
            prompt += "\n\nCURRENT REJECTED CARD:\n" + json.dumps(attempts[-1]["card"], ensure_ascii=False, separators=(",", ":"))
        if independent_rebuild:
            prompt += ("\nINDEPENDENT PUBLIC-SPEC REBUILD: previous attempts repeated an already rejected behavior. "
                       "The old plan and its equations are deliberately withheld. Re-derive a complete plan "
                       "from the public specification and the confirmed diagnostic obligations above. "
                       "Do not invent conditions, discard requirements or change the public interface.")
        prefix = run_dir / f"compact_plan_{index + 1:02d}"
        # Confirmed objections already contain a concrete correction target.
        # Request a complete direct patch first; reason again only when that
        # patch reproduced the rejected behavior. Keep time for review rather
        # than letting one thinking draft consume the entire planning deadline.
        draft_effort = "none" if qwen_switch else planning_effort
        if independent_rebuild:
            draft_effort = ("low" if qwen_switch and planning_effort != "none" else
                            "medium" if gpt_oss and planning_effort in {"medium", "high"} else planning_effort)
        if gpt_oss and format_repairs:
            draft_effort = "low"
            prompt += ("\nThe previous attempt did not provide a usable final object. "
                       "Write the smallest complete JSON now; only genuinely inapplicable optional lists may be empty. "
                       "outputs and boundary_checks are always required and nonempty. "
                       "Use symbolic ranges rather than expanding repeated bit rows. "
                       "Do not repeat lengthy exploration or treat a partial thought as an accepted plan.")
        draft_timeout = min(180.0, remaining * 0.55) if qwen_switch else remaining
        if gpt_oss:
            draft_timeout = min(120.0, remaining * 0.65)
        def persist(snapshot):
            prefix.with_suffix(".content.txt").write_text(snapshot.text, encoding="utf-8")
            prefix.with_suffix(".reasoning.txt").write_text(snapshot.reasoning or "", encoding="utf-8")
        timed_out = False
        try:
            response = client.generate(
                model=config.model, messages=[{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": prompt}],
                temperature=0.6 if qwen_switch or native_r1 else config.temperature,
                top_p=config.top_p, max_tokens=config.planning_max_tokens,
                seed=None if config.seed is None else config.seed + index * 103,
                reasoning_effort=draft_effort,
                response_format={"type": "json_object"}, timeout_seconds=draft_timeout,
                stream=True, stream_callback=persist,
            )
        except GenerationTimeoutError as error:
            response, timed_out = error.partial_response, True
        except ConnectionError as error:
            attempts.append({"status": "transport_error", "error": str(error), "proposal": proposal_index + 1})
            format_repairs += 1
            if format_repairs > MAX_FORMAT_REPAIRS_PER_PROPOSAL:
                break
            feedback = ["Transient transport failure; produce a fresh complete JSON object."]
            continue
        persist(response)
        card, issues = validate_compact_plan(response.text, contract)
        if timed_out or response.finish_reason in ("length", "timeout"):
            card = None
            issues = ["compact_plan_truncated: incomplete generation; produce a complete final object, not thinking"]
        record = {"card": card, "finish_reason": response.finish_reason,
                  "timed_out": timed_out, "issues": issues, "request_policy": response.request_policy,
                  "plan_source": "content" if response.text.strip() else None,
                  "content_characters": len(response.text), "reasoning_characters": len(response.reasoning or "")}
        record.update(proposal=proposal_index + 1, format_repair=format_repairs)
        record.update(draft_timeout_seconds=draft_timeout, independent_public_rebuild=independent_rebuild)
        trace_record("planning_draft", attempt=index + 1, finish_reason=response.finish_reason,
                     issues=issues, content_characters=len(response.text), reasoning_characters=len(response.reasoning or ""),
                     request_policy=response.request_policy, usage=response.usage,
                     recovery_action="low_effort_compact_format_repair" if gpt_oss and format_repairs else "draft")
        record["format_recovery_mode"] = format_recovery_mode
        record["metadata_normalizations"] = []
        if not timed_out and response.finish_reason not in ("length", "timeout"):
            try:
                source_card = json.loads(response.text)
                if isinstance(source_card, dict):
                    record["metadata_normalizations"] = _normalize_unspecified_metadata(source_card, contract)
            except (ValueError, TypeError):
                pass
        record["knowledge_entry_ids"] = [entry.entry_id for entry in guidance]
        if card is not None:
            plan = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
            signature = plan_behavior_signature(card)
            if signature in rejected_behaviors:
                record.update(status="repeated_semantic_rejection", semantic_review_reused=True,
                              issues=list(rejected_behaviors[signature]),
                              recovery_action="stop_repeated_rejected_behavior" if independent_rebuild_used
                                              else "independent_public_spec_rebuild")
                attempts.append(record)
                trace_record("planning_repeat", attempt=index + 1, **{key: record[key] for key in
                    ("status", "semantic_review_reused", "issues", "recovery_action")})
                if independent_rebuild_used:
                    break
                independent_rebuild_used, independent_rebuild_pending = True, True
                feedback = list(rejected_behaviors[signature])
                format_repairs, previous_content, last_format_issues = 0, None, None
                continue
            remaining = max(0, proposal_budget - (time.monotonic() - started))
            review = review_semantic_plan(
                client=client, model=config.model, public_prompt=task.prompt,
                semantic_contract=semantic_contract, plan=plan, top_p=config.top_p,
                seed=None if config.seed is None else config.seed + index * 103,
                timeout_seconds=min(60.0, remaining) if gpt_oss else remaining,
                confirm_rejection=True,
            )
            record["semantic_review"] = review.to_dict()
            trace_record("planning_review", attempt=index + 1, verdict=review.to_dict())
            if review.accepted:
                record["status"] = "accepted"
                attempts.append(record)
                (run_dir / "implementation_plan.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
                (run_dir / "implementation_plan.txt").write_text(plan + "\n", encoding="utf-8")
                return plan, {"status": "compact_plan_accepted", "plan_source": "content", "attempts": attempts,
                              "plan_characters": len(plan), "elapsed_seconds": round(time.monotonic() - started, 3)}, None
            feedback = list(review.issues)
            record["status"] = "semantic_rejected" if review.output_valid else "review_invalid"
            attempts.append(record)
            if not review.output_valid:
                # Preserve this complete model-written proposal, never rewrite
                # it from an invalid reviewer claim. Every family gets the SAME
                # conditional path; public behavior verification is mandatory.
                if unconfirmed_plan_can_continue(plan, task.prompt,
                        self_test_enabled=config.self_test_enabled):
                    record['status'] = 'review_unconfirmed_public_test_required'
                    (run_dir / 'implementation_plan.json').write_text(
                        json.dumps(card, ensure_ascii=False, indent=2), encoding='utf-8')
                    (run_dir / 'implementation_plan.txt').write_text(plan+'\n', encoding='utf-8')
                    return plan, {'status':'compact_plan_unconfirmed_public_test_required',
                                  'semantic_review_accepted':False,
                                  'behavioral_verification_required':True,
                                  'attempts':attempts, 'plan_characters':len(plan),
                                  'elapsed_seconds':round(time.monotonic()-started,3)}, None
                # Reviewer-owned format/scope recovery has already exhausted
                # its bounded attempts. Do not rewrite a plan using protocol
                # errors as behavioral facts, or label this a model RTL defect.
                return None, {"status": "compact_review_unavailable", "attempts": attempts,
                              "elapsed_seconds": round(time.monotonic() - started, 3)}, "semantic_review_unavailable"
            rejected_behaviors[signature] = tuple(review.issues)
            proposal_index += 1  # Only a complete semantic rejection spends this budget.
            format_repairs, previous_content, last_format_issues = 0, None, None
        else:
            record["status"] = "schema_rejected"
            attempts.append(record)
            feedback = issues
            # Remember the preceding failure, not a model's self-reported success.
            if format_repairs:
                last_format_issues = tuple(attempts[-2].get("issues", ())) if len(attempts) > 1 else None
            format_repairs += 1
            if (format_repairs >= 2 and len(attempts) >= 2
                    and set(issues) & set(attempts[-2].get("issues", []))
                    and format_only_failure({"attempts": [record]})):
                record["recovery_action"] = "switch_representation_after_repeated_missing_fields"
                break
            previous_content = None
            if not timed_out and response.finish_reason not in ("length", "timeout"):
                try:
                    original = json.loads(response.text)
                    if isinstance(original, dict):
                        previous_content = json.dumps(original, ensure_ascii=False, separators=(",", ":"))
                except (ValueError, TypeError):
                    pass
            if format_repairs > MAX_FORMAT_REPAIRS_PER_PROPOSAL:
                break
    # A rejection applies to its candidate, not every future proposal. If a
    # DIFFERENT candidate stalls on representation, allow a fresh, independently
    # reviewed representation under this SAME deadline. Never pass the old plan.
    if attempts and (config.self_test_enabled or (rejected_behaviors
            and format_only_failure({'attempts': [attempts[-1]]}))):
        remaining = max(0.0, timeout_seconds - (time.monotonic() - started))
        fresh, recovery = recover_behavior_checklist(task=task,
            semantic_contract=semantic_contract, client=client, config=config,
            run_dir=run_dir / "candidate_representation_recovery",
            timeout_seconds=min(60.0, remaining))
        metadata = {"status": "compact_plan_rejected", "attempts": attempts,
                    "checklist_recovery": recovery,
                    "elapsed_seconds": round(time.monotonic() - started, 3)}
        if fresh:
            (run_dir / "implementation_plan.txt").write_text(fresh + "\n", encoding="utf-8")
            metadata.update(status="independent_checklist_accepted", plan_accepted=True,
                            plan_source="independent_public_checklist",
                            behavioral_verification_required=True)
            return fresh, metadata, None
        return None, metadata, "compact_planning_failed"
    return None, {"status": "compact_plan_rejected", "attempts": attempts,
                  "elapsed_seconds": round(time.monotonic() - started, 3)}, "compact_planning_failed"
