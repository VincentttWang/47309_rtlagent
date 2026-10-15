"""Bounded public-only planning for datapaths, control and combinational logic."""
from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path

from fpga_agent.design_contract import DesignContract
from fpga_agent.llm import GenerationTimeoutError, reasoning_request_policy
from fpga_agent.semantic_review import review_semantic_plan, unconfirmed_plan_can_continue


MAX_SEMANTIC_PROPOSALS = 5
MAX_FORMAT_REPAIRS_PER_PROPOSAL = 2
FORMAT_ROW_KEYS = {
    "ports[]": ["name", "direction", "width"],
    "clock_reset": ["clock", "edge", "reset"],
    "clock_reset.reset (when specified)": ["signal", "style", "polarity", "effect"],
    "registers[]": ["name", "width", "update", "initial"],
    "outputs[]": ["name", "width", "expression", "timing", "latency_cycles"],
    "rules[]": ["condition", "effect"],
    "states[]": ["name", "outputs"],
}


PLAN_SYSTEM = """Produce one compact implementation-plan JSON object, not RTL or prose.
Use this common schema for every design; leave inapplicable lists empty. Do not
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


def _normalize_unspecified_metadata(card: dict) -> list[str]:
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
    _normalize_unspecified_metadata(card)
    required = {"schema_version", "design_type", "ports", "clock_reset", "registers",
                "outputs", "rules", "states", "boundary_checks", "unresolved"}
    for field in sorted(required - set(card)):
        issues.append(f"compact_plan_invalid_schema: root.{field} is missing")
    for field in sorted(set(card) - required):
        issues.append(f"compact_plan_invalid_schema: root.{field} is unexpected")
    if type(card.get("schema_version")) is not int or card["schema_version"] != 1:
        issues.append("compact_plan_invalid_schema: root.schema_version must be integer 1")
    if len(json.dumps(card, ensure_ascii=False, separators=(",", ":"))) > 8000:
        issues.append("compact_plan_overlong: compress symbolic rules; do not enumerate every bit")
    if card.get("design_type") not in ("combinational", "sequential"):
        issues.append("compact_plan_invalid_schema: unknown design_type")
    elif contract.design_type in ("combinational", "sequential") and card["design_type"] != contract.design_type:
        issues.append("compact_plan_contract_mismatch: design_type disagrees with public contract")
    list_keys = ("ports", "registers", "outputs", "rules", "states", "boundary_checks", "unresolved")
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
    if any(not isinstance(v, str) or not v.strip() for v in card["unresolved"]):
        issues.append("compact_plan_invalid_schema: unresolved must contain nonempty strings")
    if not card["boundary_checks"] or not outputs:
        issues.append("compact_plan_incomplete: output equations and boundary checks required")
    return (None if issues else card), issues


def build_compact_plan(*, task, contract, semantic_contract, public_context, client,
                       config, run_dir: Path, timeout_seconds: float, planning_effort,
                       knowledge_base=None):
    """Five semantic proposals, each with two format repairs, under ONE deadline."""
    started = time.monotonic()
    attempts, feedback = [], []
    endpoint = getattr(client, "endpoint", "")
    native_r1 = reasoning_request_policy(config.model, None)["mode"] == "native_r1_reasoning"
    qwen_switch = "qwen3" in config.model.lower() and not native_r1 and urllib.parse.urlparse(endpoint).port != 11434
    proposal_index, format_repairs = 0, 0
    previous_content = None
    last_format_issues = None
    rejected_cards = []
    max_draft_calls = MAX_SEMANTIC_PROPOSALS * (1 + MAX_FORMAT_REPAIRS_PER_PROPOSAL)
    for index in range(max_draft_calls):
        if proposal_index >= MAX_SEMANTIC_PROPOSALS:
            break
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining <= 0:
            break
        prompt = public_context
        guidance = []
        format_recovery_mode = None
        if feedback:
            prompt += "\n\nCORRECT THESE PUBLIC-ONLY VALIDATION ISSUES:\n" + "\n".join(feedback)
            if format_repairs:
                stalled = format_repairs >= 2 or tuple(feedback) == last_format_issues
                format_recovery_mode = "schema_rebuild" if stalled else "path_specific"
                prompt += ("\n\nFORMAT REPAIR ONLY: preserve existing behavioral equations, "
                           "state transitions and timing intent. Correct the listed paths to the "
                           "supplied schema; do not redesign the circuit to fix formatting. "
                           "Public interface requirements still apply. Return the entire corrected object.")
                if stalled:
                    prompt += (
                        "\n\nSCHEMA REBUILD: the previous format repair did not resolve the validation paths. "
                        "Do not repeat the unchanged object. Rebuild its JSON containers from this key checklist, "
                        "copying existing behavioral values verbatim and fixing only the diagnosed missing/invalid fields. "
                        "Check every listed field before returning ONE complete final object. "
                        "Never infer an equation, timing choice, reset or initialization merely to fill a missing field.\n"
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
        elif attempts and attempts[-1].get("card"):
            prompt += "\n\nCURRENT REJECTED CARD:\n" + json.dumps(attempts[-1]["card"], ensure_ascii=False, separators=(",", ":"))
        prefix = run_dir / f"compact_plan_{index + 1:02d}"
        # Confirmed objections already contain a concrete correction target.
        # Request a complete direct patch first; reason again only when that
        # patch reproduced the rejected behavior. Keep time for review rather
        # than letting one thinking draft consume the entire planning deadline.
        repeated_card = len(rejected_cards) >= 2 and rejected_cards[-1] == rejected_cards[-2]
        draft_effort = ("low" if repeated_card and not format_repairs else "none") if qwen_switch else planning_effort
        draft_timeout = min(180.0, remaining * 0.55) if qwen_switch else remaining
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
        record.update(draft_timeout_seconds=draft_timeout, repeated_rejected_card=repeated_card)
        record["format_recovery_mode"] = format_recovery_mode
        record["metadata_normalizations"] = []
        if not timed_out and response.finish_reason not in ("length", "timeout"):
            try:
                source_card = json.loads(response.text)
                if isinstance(source_card, dict):
                    record["metadata_normalizations"] = _normalize_unspecified_metadata(source_card)
            except (ValueError, TypeError):
                pass
        record["knowledge_entry_ids"] = [entry.entry_id for entry in guidance]
        if card is not None:
            plan = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
            remaining = max(0, timeout_seconds - (time.monotonic() - started))
            review = review_semantic_plan(
                client=client, model=config.model, public_prompt=task.prompt,
                semantic_contract=semantic_contract, plan=plan, top_p=config.top_p,
                seed=None if config.seed is None else config.seed + index * 103,
                timeout_seconds=remaining,
                confirm_rejection=True,
            )
            record["semantic_review"] = review.to_dict()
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
            rejected_cards.append(plan)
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
    return None, {"status": "compact_plan_rejected", "attempts": attempts,
                  "elapsed_seconds": round(time.monotonic() - started, 3)}, "compact_planning_failed"
