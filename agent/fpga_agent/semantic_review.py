from __future__ import annotations

import json
import itertools
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field

from fpga_agent.llm import GenerationTimeoutError, OpenAICompatibleClient, reasoning_request_policy
from fpga_agent.semantic_contract import SemanticContract, MODULE_SCOPE_GUIDANCE
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.plan_consistency import compact_plan_conflicts
from fpga_agent.public_boundaries import public_boundary_review, format_public_boundary_review
from fpga_agent.review_evidence import verify_objections, packed_plan_observations, index_witness_conflicts, index_witness_audit


SEMANTIC_REVIEW_SYSTEM_PROMPT = """Review an RTL semantic implementation plan against only the public specification.
Check only the assigned scope using the complete public text as context.
Compare actual plan equations, sampled values and output timing, not merely
port names or verification promises. Do not impose FSM structure on a datapath.
For every assigned control mode compare its actual update, not its label.
For indexed data movement show where an old endpoint bit lands and which old
bit supplies the new endpoint. Check an asymmetric example; preserving width
or bit count alone does not establish direction or wraparound correctness.
Evaluate the whole plan, including explicit definitions in boundary_checks.
Two equalities of the SAME selector to DIFFERENT constants are mutually
exclusive; do not demand simultaneous handling for that impossible case.
Do not prescribe concatenation versus disjoint slice assignments when their
pre-edge bit mappings are equivalent. Reject a real mapping or timing conflict,
not a preferred coding style. Give at most three distinct concrete defects;
never repeat an explanation or call an explicitly equivalent update defective.
For a state machine, compare condition/effect in each applicable state; an event
need not be a global toggle. Dedicated reset behavior is separate from normal
events. Do not invent initial values, latency, priorities or source-state limits.
When an FSM specification annotates states as 'StateName (out1, out2) --in--> NextState',
the parenthetical values are Moore outputs associated strictly with being in that state;
they do NOT depend on input 'in' or on transition branches.
Return one compact JSON object:
{"accepted": true_or_false, "rule_checks": [{"rule_id": "R1", "consistent": true_or_false, "reason": "specific comparison"}], "issues": ["specific issue", ...]}
Include exactly one check per assigned rule, with concrete evidence or a
counterexample; use the supplied rule ID rather than copying its whole sentence.
With no assigned rules, use an empty rule_checks list and check remaining public
behavior. Reject missing or conflicting behavior with specific issues.
Interpret introductory wording using its specific clauses and exceptions.
For an assigned clause describing upstream/downstream context only, mark the
check consistent if the plan fulfills this module's actual responsibility;
explain the interface/specific-clause evidence for that scope. Do not demand
an upstream operation absent from the module contract. This never excuses a
wrong cycle count, output equation or terminal behavior in the local module.
In each rule_check, optionally record responsibility as local, upstream,
downstream or uncertain. In reason, first explain the interface/public-clause
basis for that responsibility, then compare the actual local behavior.
An absent port alone does not waive behavior that must be generated internally.
Uncertain responsibility is not evidence of either a defect or correctness.
For a rejection, identify a concrete public condition or sampling trace and
the conflicting planned effect. State both pre-edge state/input and post-edge
output when comparing clock timing. A start predicate is not a payload filter
unless the text says so. Null initialization without a specified power-up value
is not a defect. Redundant but equivalent updates are not bugs.
Do not mark a rule inconsistent while its explanation says it is satisfied.
Evaluate a clock event in three phases: sample inputs/old registers; compute
all register next values from that snapshot; commit them together, then settle
combinational outputs. A registered RHS uses the old snapshot. A combinational
decode of registers AFTER the event reads the committed new registers, not
stale pre-edge values. Simultaneously updated data and valid registers may be
visible together; do not infer an extra pipeline stage from the word registered.
If the plan is ambiguous about an extra register, request clarification rather
than assert an ungrounded cycle conflict. For history, distinct states may encode
retained information: check capture, ignored events and restoration across paths,
not the existence of a separately named history register or field.
Quantify normal transitions over applicable public control combinations, including
isolated and explicitly simultaneous events. Implicit hold must not hide a missing
transition. Check each output against every specified table row. Near-miss and
overlapping input sequences must not falsely trigger or lose a valid detection.
An acceptance is review evidence, not proof that generated RTL will pass.
Do not include Markdown or repeated entries.
""" + MODULE_SCOPE_GUIDANCE


@dataclass(frozen=True)
class SemanticReviewResult:
    accepted: bool
    issues: tuple[str, ...]
    rule_checks: tuple[dict, ...]
    raw_response: str
    elapsed_seconds: float
    output_valid: bool = True
    status: str = "completed"
    raw_reasoning: str = ""
    attempts: tuple[dict, ...] = field(default_factory=tuple)
    required_rules: tuple[str, ...] = field(default_factory=tuple)
    behavior_checks: tuple[dict, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return asdict(self)


def public_condition_rules(prompt: str) -> tuple[str, ...]:
    """Require evidence for literal public conditional prose, not inferred answers.

    Ignore embedded RTL (and its procedural if statements). This extractor
    identifies clauses to review, not ground-truth transition destinations.
    """
    # Remove actual code, not narrative phrases such as "a module named X".
    # Public prose can appear after an interface block, so never truncate the
    # whole specification at its first fence/module mention.
    prose = re.sub(r"```[^\n]*\n[\s\S]*?```", "\n", prompt)
    prose = re.sub(
        r"(?m)^\s*module\s+[A-Za-z_][\w$]*\s*(?=[(#;])[\s\S]*?\bendmodule\b",
        "\n", prose,
    )
    # Interface facts are checked by the schema/contract validator, not by a
    # second conditional-prose gate. Keep behavioral prose after the interface.
    prose = re.sub(r"(?im)^\s*-\s*(?:input|output|inout)\b[^\n]*", "", prose)
    prose = re.sub(r"All input and output ports are one bit unless otherwise\s+specified\.", "", prose, flags=re.I)
    # Enumerated mode tables often contain no if/when. Preserve their literal
    # clauses as mandatory review scope rather than inferring mode behavior.
    entries = re.split(r"(?m)^\s*\((?:\d+|[a-z])\)\s+", prose)
    enumerated = [re.sub(r"\s+", " ", item).strip() for item in entries[1:]]
    # Parent headings and interface descriptions are context, not additional
    # behavioral cases. Keep executable effects, including nonconditional ones.
    enumerated = [item for item in enumerated if not item.endswith(':') and re.search(
        r'\b(?:load\w*|rotat(?:e(?:s|d)?|ing)|shift(?:s|ed|ing)?|hold\w*|remain\w*|reset\w*|clear\w*|'
        r'write\w*|written|set\w*|assert\w*|deassert\w*|increment\w*|decrement\w*|'
        r'capture\w*|sampl\w*|output\w*|assign\w*|compute\w*|equal\w*)\b', item, re.I)]
    prose = re.sub(r"\s+", " ", prose).strip()
    sentences = re.split(r"(?<=[.!?;])\s+", prose)
    conditional = tuple(
        sentence.strip() for sentence in sentences
        if re.search(r"\b(?:if|when|unless|whenever)\b", sentence, re.I)
    )
    return tuple(dict.fromkeys((*conditional, *enumerated)))


def public_recovery_scope(prompt, contract):
    """Carry public questions across a rejected plan, never its proposed answers.

    The finite domain comes from the interface, not task IDs, event names or
    rejected destinations. The model still derives states and effects anew.
    """
    data = [p for p in contract.ports if p.direction == 'input'
            and p.name not in contract.clock_ports + contract.reset_ports]
    domain = []
    if (contract.state_required and data
            and all(p.width_known and not p.signed for p in data)
            and sum(p.width for p in data) <= 4):
        domain = [dict(zip((p.name for p in data), values)) for values in
                  itertools.product(*(range(1 << p.width) for p in data))]
    return dict(public_clauses=list(public_condition_rules(prompt)), input_valuations=domain,
        instruction=('Re-derive behavior from the complete public specification. For each '
                     'applicable current state, resolve each listed input valuation separately, '
                     'including holds and simultaneous events. Determine reset and output '
                     'timing separately. These are questions, not expected answers; an event '
                     'may affect only some states. Do not reuse rejected transitions.'),
        rejected_plan_supplied=False, expected_targets_supplied=False)


def _decode_review_json(
    text: str, required_rules: tuple[str, ...] = ()
) -> tuple[bool, tuple[str, ...], tuple[dict, ...], bool]:
    stripped = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", stripped, re.I)
    candidate = fenced.group(1) if fenced else stripped
    if not candidate.startswith("{"):
        object_match = re.search(r"\{[\s\S]*\}", candidate)
        candidate = object_match.group(0) if object_match else candidate
    try:
        payload = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return False, ("Semantic reviewer did not return valid JSON.",), (), False
    if not isinstance(payload, dict) or not isinstance(payload.get("accepted"), bool):
        return False, ("Semantic reviewer must return an object with boolean accepted.",), (), False
    accepted = payload.get("accepted") is True
    raw_issues = payload.get("issues", [])
    if "issues" not in payload or not isinstance(raw_issues, list) or any(not isinstance(item, str) for item in raw_issues):
        return False, ("Semantic reviewer must return an issues list of strings.",), (), False
    issues = tuple(str(item).strip() for item in raw_issues if str(item).strip())
    for issue in issues:
        sentences = [re.sub(r'\s+', ' ', s).strip() for s in re.split(r'(?<=[.!?])\s+', issue)]
        if any(len(s) > 40 and sentences.count(s) >= 3 for s in sentences):
            return False, ("Semantic reviewer repeated an objection instead of a bounded verdict.",), (), False
        if re.search(r'\b(?:rule check|review)\s+(?:incorrectly flags|is inconsistent with)', issue, re.I):
            return False, ("Semantic reviewer disputes its own check rather than identifying a plan defect.",), (), False
    raw_checks = payload.get("rule_checks", [])
    if not isinstance(raw_checks, list):
        return (
            False,
            ("Semantic reviewer returned a non-list rule_checks field.",),
            (),
            False,
        )
    if any(
        not isinstance(item, dict)
        or not (isinstance(item.get("rule"), str) or isinstance(item.get("rule_id"), str))
        or not isinstance(item.get("consistent"), bool)
        or not isinstance(item.get("reason"), str)
        for item in raw_checks
    ):
        return False, ("Semantic reviewer returned malformed rule_checks entries.",), (), False
    normalized = []
    for item in raw_checks:
        check = dict(item)
        if "rule_id" in check:
            match = re.fullmatch(r"R([1-9]\d*)", check["rule_id"])
            if not match or int(match[1]) > len(required_rules):
                return False, ("Semantic reviewer returned an unknown assigned rule_id.",), (), False
            rule = required_rules[int(match[1]) - 1]
            if "rule" in check and check["rule"] != rule:
                return False, ("Semantic reviewer returned conflicting rule_id and rule text.",), (), False
            check["rule"] = rule
        normalized.append(check)
    checks = tuple(normalized)
    if required_rules:
        for rule in required_rules:
            matching = [item for item in checks if item.get("rule") == rule]
            if len(matching) != 1:
                return False, (f"Semantic reviewer did not check mandatory public rule: {rule}.",), checks, False
            if not matching[0]["reason"].strip():
                return False, (f"Semantic reviewer omitted evidence for mandatory public rule: {rule}.",), checks, False
            if matching[0].get("consistent") is not True:
                reason = str(matching[0].get("reason", "")).strip()
                issues += (
                    reason
                    or f"Plan contradicts mandatory priority rule: {rule}.",
                )
    if not accepted and not issues:
        return False, ("Semantic reviewer rejected the plan without a specific reason.",), checks, False
    for check in checks:
        if not check["consistent"] and not issues:
            issues += (check["reason"].strip() or f"Plan contradicts rule: {check['rule']}.",)
    return accepted and not issues, issues, checks, True


def _parse_review_json(
    text: str, required_rules: tuple[str, ...] = ()
) -> tuple[bool, tuple[str, ...], tuple[dict, ...]]:
    # Preserve the existing parser interface; callers needing retry semantics
    # use _decode_review_json to distinguish invalid output from real rejection.
    accepted, issues, checks, _valid = _decode_review_json(text, required_rules)
    return accepted, issues, checks


def _card_transition_conflicts(plan: str) -> tuple[str, ...]:
    """Find mechanically ambiguous binary guards, without guessing behavior.

    Only inspect an explicit card without an explicit priority table. Any
    priority-bearing card needs semantic review instead; do not invent guard
    ordering, mutual exclusion assumptions, or task-specific destinations.
    """
    marker = "SEMANTIC_IR_JSON:"
    if marker not in plan:
        return ()
    try:
        card, _ = json.JSONDecoder().raw_decode(plan.split(marker, 1)[1].lstrip())
    except (ValueError, TypeError):
        return ()  # The existing schema validator owns malformed JSON.
    if not isinstance(card, dict) or card.get("priorities"):
        return ()
    rows = card.get("transitions", [])
    if not isinstance(rows, list) or len(rows) > 64:
        return ()
    parsed = []
    reset = card.get("reset")
    has_reset = (
        isinstance(reset, dict) and isinstance(reset.get("signal"), str)
        and type(reset.get("active_value")) is int and reset["active_value"] in (0, 1)
        and isinstance(reset.get("state"), str)
    )
    reset_signal = reset["signal"] if has_reset else None
    reset_level = reset["active_value"] if has_reset else None
    issues = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("when"), list):
            return ()
        guard = {}
        for condition in row["when"]:
            if (not isinstance(condition, dict)
                    or not isinstance(condition.get("signal"), str)
                    or type(condition.get("value")) is not int
                    or condition["value"] not in (0, 1)):
                return ()
            signal, value = condition["signal"], condition["value"]
            if signal in guard and guard[signal] != value:
                return ()
            guard[signal] = value
        if has_reset:
            # The validated IR schema already separates reset from normal
            # transitions. Do not diagnose their overlap as event priority.
            if guard.get(reset_signal) == reset_level:
                if row.get("to") not in (reset["state"], "hold"):
                    issues.append(
                        f"semantic_reset_destination_conflict: row {index} targets {row.get('to')!r} "
                        f"while reset {reset_signal!r} is active; the dedicated reset field targets "
                        f"{reset['state']!r}. Resolve against the public reset contract."
                    )
                if len(guard) == 1 and row.get("to") == reset["state"]:
                    # Review any updates semantically; only skip normal-event
                    # pair comparisons for a matching reset-only row.
                    continue
            elif reset_signal not in guard:
                guard[reset_signal] = 1 - reset_level
        # Wildcard/hold transitions can have contextual meaning; leave them
        # for model review rather than turning them into a guessed machine.
        if row.get("from") == "*" or row.get("to") == "hold":
            continue
        parsed.append((index, row, guard))
    for offset, (index, row, guard) in enumerate(parsed):
        for other_index, other, other_guard in parsed[offset + 1:]:
            if row.get("from") != other.get("from") or row.get("to") == other.get("to"):
                continue
            if any(signal in other_guard and other_guard[signal] != value
                   for signal, value in guard.items()):
                continue
            witness = {**guard, **other_guard}
            issues.append(
                f"Unresolved transition overlap: rows {index} and {other_index} "
                f"in state {row.get('from')!r} both match "
                f"{json.dumps(witness, sort_keys=True)} but target different states "
                "without explicit priority. Make guards mutually exclusive or "
                "represent the public simultaneous-event rule explicitly; "
                "do not guess the destination."
            )
    return tuple(issues)


def unconfirmed_plan_can_continue(plan: str, public_prompt: str, *, self_test_enabled: bool) -> bool:
    """Common recovery guard; callers must first validate complete final content.

    Test-family recognition never grants permission. Missing public behavior
    evidence remains a controller failure, not semantic-review acceptance.
    """
    return bool(self_test_enabled and not (
        _card_transition_conflicts(plan) + compact_plan_conflicts(plan, public_prompt)
        + index_witness_conflicts(plan, '', public_prompt)))


def review_semantic_plan(
    *, client: OpenAICompatibleClient, model: str, public_prompt: str,
    semantic_contract: SemanticContract, plan: str, top_p: float,
    seed: int | None, timeout_seconds: float, confirm_rejection: bool = False,
) -> SemanticReviewResult:
    rules = tuple(dict.fromkeys((*semantic_contract.priority_rules, *public_condition_rules(public_prompt))))
    conflicts = (_card_transition_conflicts(plan) + compact_plan_conflicts(plan, public_prompt)
                 + index_witness_conflicts(plan, '', public_prompt))
    if conflicts:
        return SemanticReviewResult(
            accepted=False, issues=conflicts, rule_checks=(), raw_response="",
            elapsed_seconds=0, status="structural_conflict", required_rules=rules,
        )
    arguments = dict(client=client, model=model, public_prompt=public_prompt,
                     semantic_contract=semantic_contract, plan=plan,
                     top_p=top_p, seed=seed, confirm_rejection=confirm_rejection)
    scope_size = 4
    scope_count = (len(rules) + scope_size - 1) // scope_size + 1
    # Split only genuinely large rule sets with enough time for each scope.
    # Model family determines effort controls, not which obligations are checked.
    if len(rules) <= scope_size or timeout_seconds < 15.0 * scope_count:
        return _review_single_batch(**arguments, timeout_seconds=timeout_seconds)

    # Small concrete scopes replace repeated full-plan essays. Every explicit
    # rule remains mandatory, followed by a remaining-obligations check. All
    # calls share ONE deadline; number of scopes does not multiply the budget.
    started = time.monotonic()
    budget = max(0.0, min(timeout_seconds, 600.0))
    scopes = [rules[index:index + scope_size] for index in range(0, len(rules), scope_size)] + [()]
    attempts, checks, behavior_checks = [], [], []
    for index, scope in enumerate(scopes):
        remaining = max(0.0, budget - (time.monotonic() - started))
        result = _review_single_batch(
            **{**arguments, "seed": None if seed is None else seed + index * 101},
            timeout_seconds=min(remaining, max(remaining / (len(scopes)-index), 60.0)),
            required_rules=scope, focus_only=True,
        )
        checks.extend(result.rule_checks)
        behavior_checks.extend(result.behavior_checks)
        attempts.extend({**attempt, "scope_index": index + 1,
                         "scope_rules": list(scope)} for attempt in result.attempts)
        if not result.accepted:
            return SemanticReviewResult(
                accepted=False, issues=result.issues, rule_checks=tuple(checks),
                raw_response=result.raw_response, raw_reasoning=result.raw_reasoning,
                elapsed_seconds=round(time.monotonic() - started, 3),
                output_valid=result.output_valid, status=result.status,
                attempts=tuple(attempts), required_rules=rules, behavior_checks=tuple(behavior_checks),
            )
    return SemanticReviewResult(
        accepted=True, issues=(), rule_checks=tuple(checks), raw_response=result.raw_response,
        raw_reasoning=result.raw_reasoning, elapsed_seconds=round(time.monotonic() - started, 3),
        status="accepted", attempts=tuple(attempts), required_rules=rules, behavior_checks=tuple(behavior_checks),
    )


def _card_input_cases(card: dict, contract=None) -> list[dict]:
    """Project a small binary card; do not infer correct public behavior.

    Show all matching rows without picking a priority or assuming uncovered
    cases hold. This is plan evidence, never an oracle or an RTL generator.
    """
    rows, states = card.get("transitions", []), card.get("states", [])
    if not isinstance(rows, list) or not isinstance(states, list) or len(rows) > 64 or len(states) > 8:
        return []
    if any('guard' in row for row in rows if isinstance(row, dict)):
        return []  # Typed predicates require their own interpreter, not an empty when.
    if card.get('history'):
        # A description of retained state is not necessarily an auxiliary
        # datapath. Project only when the executable card has no history-fed
        # updates/outputs. Keep the history metadata; this is not a claim that
        # its prose or the public behavior has been proved.
        if (card.get('symbols') or card.get('unstructured_requirements')
                or any(row.get('updates') for row in rows if isinstance(row, dict))
                or any(out.get('kind') != 'state_decode' or out.get('latency_cycles') != 0
                       or 'guard' in out
                       for out in card.get('outputs', []) if isinstance(out, dict))):
            return []
    reset = card.get("reset")
    reset_signal = reset.get("signal") if isinstance(reset, dict) else None
    reset_level = reset.get("active_value") if isinstance(reset, dict) else None
    reset_valid = isinstance(reset_signal, str) and type(reset_level) is int and reset_level in (0, 1)
    signals = set()
    for port in card.get('inputs', []):
        if (isinstance(port,dict) and isinstance(port.get('signal'),str)
                and type(port.get('active_value')) is int and port['active_value'] in (0,1)
                and (not reset_valid or port['signal'] != reset_signal)):
            signals.add(port['signal'])
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("when"), list):
            return []
        for condition in row["when"]:
            if not isinstance(condition, dict) or not isinstance(condition.get("signal"), str) or type(condition.get("value")) is not int or condition["value"] not in (0, 1):
                return []
            if not reset_valid or condition["signal"] != reset_signal:
                signals.add(condition["signal"])
    declared = {p.get('signal') for p in card.get('inputs', []) if isinstance(p, dict)}
    if not signals <= declared:
        return []  # Never enumerate a private history register as an input.
    if contract is not None:
        ports = {p.name:p for p in contract.ports if p.direction == 'input'
                 and p.name not in contract.clock_ports}
        if any(n not in ports or not ports[n].width_known or ports[n].width != 1
               or ports[n].signed for n in signals):
            return []  # A vector is not a Boolean merely because the card used 0/1.
    if len(signals) > 4:
        return []
    names = sorted(signals)
    cases = []
    for state in states:
        if not isinstance(state, dict) or not isinstance(state.get("id"), str):
            return []
        for values in itertools.product((0, 1), repeat=len(names)):
            inputs = dict(zip(names, values))
            if reset_valid:
                inputs[reset_signal] = 1 - reset_level
            matching = [index for index, row in enumerate(rows)
                        if row.get("from") in (state["id"], "*")
                        and all(inputs.get(c["signal"]) == c["value"] for c in row["when"])]
            cases.append({"source": state["id"], "inputs": inputs,
                          "matching_rows": matching,
                          "planned_targets": [rows[index].get("to") for index in matching]})
    return cases if len(cases) <= 64 else []


def _card_acceptance_evidence(raw, card, cases, public_prompt):
    """Check coverage and actual targets, not the truth of model expectations.

    Missing, duplicate, unsupported and ungrounded cases cannot establish
    acceptance. A concrete disagreement is returned for bounded revision.
    """
    norm = lambda s: re.sub(r'\s+', ' ', s).strip()
    try:
        rows = json.loads(raw).get('transition_checks')
        if not isinstance(rows, list) or len(rows) != len(cases):
            raise ValueError('transition coverage is incomplete')
        seen, evidence = set(), []
        states = {s['id'] for s in card['states']}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('malformed transition check')
            index = row.get('case_index')
            if type(index) is not int or not 0 <= index < len(cases) or index in seen:
                raise ValueError('duplicate or unknown case index')
            seen.add(index)
            case = cases[index]
            quote, explanation = row.get('spec_quote'), row.get('explanation')
            if (not isinstance(quote, str) or len(quote.strip()) < 8
                    or norm(quote) not in norm(public_prompt)
                    or not isinstance(explanation, str) or not explanation.strip()):
                raise ValueError('missing public interpretation evidence')
            required = row.get('required_target')
            actual = sorted(set(case['source'] if t == 'hold' else t
                                for t in case['planned_targets']))
            if required not in states or len(actual) != 1:
                raise ValueError('unresolved required or planned transition')
            evidence.append(dict(row, source=case['source'], inputs=case['inputs'],
                actual_planned_targets=actual, verified=True,
                consistent=actual == [required], interpretation='model-derived, not ground truth'))
        return tuple(sorted(evidence, key=lambda e: e['case_index']))
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        return ({'verified': False, 'reason': str(error)},)


def behavior_scenarios(checks):
    """Share stimuli and public clauses without exporting a model answer oracle."""
    return [dict(context_label=e['source'], inputs=e['inputs'], spec_quote=e['spec_quote'])
            for e in checks if isinstance(e, dict) and e.get('verified') and e.get('consistent')
            and isinstance(e.get('inputs'), dict) and isinstance(e.get('spec_quote'), str)
            and isinstance(e.get('source'), str)][:64]


def _card_rejection_evidence(raw, card, cases, public_prompt):
    """Validate actual planned transitions; public expected targets remain model claims.

    No state/port names, task identifiers or prescribed target are inferred.
    Non-transition obligations outside this bounded projection abstain.
    """
    result = []
    try:
        objections = json.loads(raw).get('transition_counterexamples')
        if not isinstance(objections,list) or not 1 <= len(objections) <= 3:
            raise ValueError('state-card rejection needs bounded concrete transition counterexamples')
        states = {s['id'] for s in card['states']}
        norm = lambda s: re.sub(r'\s+', ' ', s).strip()
        for row in objections:
            if not isinstance(row,dict):
                raise ValueError('malformed transition counterexample')
            quote = row.get('spec_quote')
            if not isinstance(quote,str) or len(quote.strip()) < 8 or norm(quote) not in norm(public_prompt):
                raise ValueError('counterexample public quote absent')
            inputs = row.get('inputs')
            if not isinstance(inputs,dict) or any(type(v) is not int or v not in (0,1) for v in inputs.values()):
                raise ValueError('counterexample requires concrete binary public inputs')
            matches = [c for c in cases if c['source'] == row.get('source') and c['inputs'] == inputs]
            if len(matches) != 1:
                raise ValueError('counterexample state or input is absent from actual card cases')
            actual = sorted(set(row['source'] if t == 'hold' else t for t in matches[0]['planned_targets']))
            if len(actual) > 1 and card.get('priorities'):
                raise ValueError('priority resolution is outside the bounded transition projection')
            claimed = row.get('planned_targets')
            if not isinstance(claimed,list) or any(not isinstance(v,str) for v in claimed) or sorted(set(claimed)) != actual:
                raise ValueError('review misstates actual planned transition')
            required = row.get('required_target')
            if required not in states or actual == [required]:
                raise ValueError('required target is unknown or does not distinguish the plan')
            explanation = row.get('explanation')
            if not isinstance(explanation,str) or not explanation.strip():
                raise ValueError('missing public interpretation explanation')
            result.append(dict(row,verified=True,actual_planned_targets=actual))
        return tuple(result)
    except (ValueError,TypeError,KeyError,AttributeError):
        return ({'verified':False,'reason':'missing or invalid actual state/input transition evidence'},)


def _review_single_batch(
    *,
    client: OpenAICompatibleClient,
    model: str,
    public_prompt: str,
    semantic_contract: SemanticContract,
    plan: str,
    top_p: float,
    seed: int | None,
    timeout_seconds: float,
    required_rules: tuple[str, ...] | None = None,
    focus_only: bool = False,
    allow_scope_recovery: bool = True,
    max_attempts: int = 2,
    confirm_rejection: bool = False,
) -> SemanticReviewResult:
    if required_rules is None:
        required_rules = tuple(dict.fromkeys((*semantic_contract.priority_rules, *public_condition_rules(public_prompt))))
    # A rendered card already repeats the same JSON across human-readable
    # sections. Review the compact card once, not all copies of its rows.
    review_plan = plan
    input_cases = []
    card = None
    if "SEMANTIC_IR_JSON:" in plan:
        try:
            card, _ = json.JSONDecoder().raw_decode(plan.split("SEMANTIC_IR_JSON:", 1)[1].lstrip())
            review_plan = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
            input_cases = _card_input_cases(card, extract_design_contract(public_prompt))
        except (ValueError, TypeError):
            pass
    if input_cases:
        # The schema is about evidence, not a model-independent answer table.
        # Never convert a generic verbal objection into a planner obligation.
        card_evidence_instruction = (
            '\nSTATE-CARD REJECTION EVIDENCE: If rejected, return transition_counterexamples '
            '(one to three) with spec_quote (exact public clause), source (actual state ID), '
            'inputs (complete concrete binary inputs exactly as in one PLAN CASE, including inactive reset), '
            'planned_targets (distinct actual target IDs; resolve hold to source), required_target '
            '(state ID independently derived from the public clause), and explanation. '
            'Use a concrete contradictory transition or uncovered required transition, not generic prose. '
            'A physical event not represented by any declared input cannot be invented as another input. '
            'Other unsupported timing/reset/output objections must remain unresolved, not fabricated '
            'transition witnesses. Acceptance still requires checking every assigned public obligation. '
            'Mechanical transition grounding does not prove the public interpretation is correct.')
    else:
        card_evidence_instruction = ''
    scope_instruction = (
        "Check only the assigned conditions below; other public text is context for exceptions."
        if focus_only and required_rules else
        "Check remaining non-conditional obligations: reset, output timing, exact counts, "
        "history and missing behavior. Previously assigned conditions were reviewed separately."
        if focus_only else "Check all public semantic obligations."
    )
    prompt = (
        "ASSIGNED SCOPE: " + scope_instruction + "\n\nPUBLIC SPECIFICATION:\n"
        + public_prompt
        + "\n\nPUBLIC INTERFACE FACTS (not inferred module responsibilities):\n"
        + json.dumps([{"name":p.name,"direction":p.direction,"range":p.packed_range,
                       "width":p.width if p.width_known else None}
                      for p in extract_design_contract(public_prompt).ports], ensure_ascii=False)
        + "\n\n" + format_public_boundary_review(public_boundary_review(public_prompt))
        + "\n\nDERIVED SEMANTIC OBLIGATIONS:\n"
        + json.dumps({"profile": semantic_contract.profile,
                      "priority_rules": semantic_contract.priority_rules,
                      "public_evidence": semantic_contract.evidence} if semantic_contract.enabled else {}, ensure_ascii=False)
        + "\n\nMANDATORY PUBLIC CONDITIONS JSON:\n"
        + json.dumps(required_rules, ensure_ascii=False)
        + "\n\nASSIGNED RULE IDS JSON:\n"
        + json.dumps({f"R{index+1}": rule for index, rule in enumerate(required_rules)}, ensure_ascii=False)
        + "\n\nPLAN TO REVIEW:\n"
        + review_plan
        + "\n\nPLAN CASES (derived only from this card, NOT a reference answer; empty targets mean uncovered, not proven hold; multiple targets require stated priority):\n"
        + json.dumps(input_cases, ensure_ascii=False, separators=(",", ":"))
        + ("\n\nCompare each assigned rule against the plan, using its ID once in rule_checks. Return JSON only."
           if required_rules else
           '\n\nNO RULE IDS ARE ASSIGNED IN THIS SCOPE. Return '
           '{"accepted":true_or_false,"rule_checks":[],"issues":["concrete conflict if any"]}. '
           'Do not reuse IDs from previous scopes or invent IDs for rules inside the plan. '
           'Evaluate remaining public behavior and timing; acceptance still requires no conflicts.')
    )
    prompt += card_evidence_instruction
    coverage_required = bool(input_cases and (required_rules or not focus_only))
    if coverage_required:
        prompt += (
            '\nACCEPTANCE COVERAGE: Replace a prose-only acceptance with transition_checks '
            'for EVERY indexed PLAN CASE, exactly once. Each object has case_index (zero-based), '
            'spec_quote (exact public text), required_target (state ID derived from the public '
            'clause and current source/input), explanation (why it applies in this source state). '
            'Read the specific clauses and exceptions before general introductory language. '
            'Do not copy the planned target as the expected answer. Include no-event, individual '
            'events, simultaneous events and events irrelevant to a given source state. '
            'If the public text cannot justify a target, report uncertainty, not acceptance. '
            'Reset/output timing still needs its separate review; transition coverage is not proof '
            'of those obligations. No second complete implementation plan is requested.'
        )
    review_system_prompt = SEMANTIC_REVIEW_SYSTEM_PROMPT
    if not required_rules:
        review_system_prompt = review_system_prompt.replace(
            '[{"rule_id": "R1", "consistent": true_or_false, "reason": "specific comparison"}]', '[]'
        )
    if input_cases:
        # Replace the canonical schema, rather than appending an incompatible
        # second format to the same review request.
        review_system_prompt = review_system_prompt.replace(
            '"issues": ["specific issue", ...]}',
            '"issues": ["specific issue", ...], "transition_counterexamples": '
            '[{"spec_quote":"exact public clause", "source":"state ID", '
            '"inputs":{"declared_input":0}, "planned_targets":["state ID"], '
            '"required_target":"different state ID", "explanation":"concrete conflict"}]}'
        )
        review_system_prompt += (
            '\nFor a state-card rejection the transition_counterexamples field is mandatory. '
            'Use [] on acceptance. Compare actual '
            'and independently required targets before rejecting. Unsupported objections '
            'are uncertainty, not confirmed transition defects.'
        )
    if coverage_required:
        review_system_prompt = review_system_prompt.replace(
            '"transition_counterexamples": ',
            '"transition_checks": [{"case_index":0,"spec_quote":"exact public clause",'
            '"required_target":"state ID","explanation":"source/input interpretation"}], '
            '"transition_counterexamples": '
        )
    native_r1 = reasoning_request_policy(model, "low")["mode"] == "native_r1_reasoning"
    expression_observations = packed_plan_observations(review_plan)
    prompt += ('\n\nMODEL INDEX WITNESS AUDIT (arithmetic, not semantic acceptance):\n'
        + json.dumps(index_witness_audit(review_plan,'',public_prompt),ensure_ascii=False)
        + '\nIndependently verify each quoted-clause interpretation. Unknown/missing witnesses '
          'are not passing evidence; consistent arithmetic can still implement the wrong behavior.')
    if expression_observations:
        prompt += (
            '\n\nMECHANICAL PLAN EXPRESSION OBSERVATIONS (not required behavior):\n'
            + json.dumps(expression_observations, ensure_ascii=False)
            + '\nCompare these actual expression results with the public clauses AND the plan rules. '
              'A prose promise does not override a conflicting equation. An ascending range needs '
              'an explicitly compatible declaration; an unavailable calculation is not itself a defect.'
        )
    started = time.monotonic()
    budget = max(0.0, min(timeout_seconds, 600.0 if native_r1 else 300.0))
    attempts: list[dict] = []
    endpoint = getattr(client, "endpoint", None)
    qwen_thinking_review = bool(
        endpoint and "qwen3" in model.lower() and not native_r1
        and urllib.parse.urlparse(endpoint).port != 11434
    )
    gpt_oss_review = reasoning_request_policy(model, "low")["mode"] == "gpt_oss_reasoning_levels"
    raw = ""
    raw_reasoning = ""
    issues = ("Semantic review deadline exhausted.",)
    accepted = False
    checks: tuple[dict, ...] = ()
    valid = False
    status = "deadline_exhausted"
    pending_rejection = None
    behavior_checks = ()
    for attempt_index in range(max_attempts + int(confirm_rejection)):
        # A format retry can consume the second slot before producing the first
        # complete objection. Reserve exactly one confirmation in that case,
        # not another general-purpose retry; it still shares the same deadline.
        if attempt_index >= max_attempts and (
            pending_rejection is None or not attempts or attempts[-1]["status"] != "rejected"
        ):
            break
        remaining = budget - (time.monotonic() - started)
        if remaining <= 0:
            break
        messages = [
            {"role": "system", "content": review_system_prompt},
            {"role": "user", "content": prompt},
        ]
        format_retry = False
        if attempt_index and pending_rejection is not None:
            messages[-1]["content"] += (
                "\n\nREJECTION RECHECK: Independently re-evaluate this SAME plan. "
                "The previous objection is an unconfirmed claim, not a new requirement: "
                + ("Previous conclusions are withheld to avoid anchoring. Re-derive from the public text and immutable plan."
                   if input_cases else json.dumps(pending_rejection, ensure_ascii=False))
                + "\nReject only if you can identify the original public clause and "
                  "a conflicting planned equation/state or explicit sampling trace. "
                  "Withdraw invented power-up values, changed tap numbering, globalized "
                  "state-specific conditions and invented extra cycles. Still reject "
                  "real missing behavior; do not accept just because this is a retry."
            )
        elif attempt_index:
            # Retry the reviewer on the SAME plan. Invalid output is not
            # evidence that the plan needs a semantic change. Never feed the
            # reviewer's unfinished thought back as a behavioral obligation.
            messages[-1]["content"] += (
                "\n\nREVIEW OUTPUT RETRY: The previous review was incomplete or invalid, "
                "not a proven flaw in this plan. Return one compact, complete JSON object. "
                "No repeated entries. Output validation: " + "; ".join(issues)
            )
            # Only a complete final verdict is recoverable protocol material.
            # Never use raw thought or a partial verdict as semantic feedback.
            if (status == "invalid_output" and raw and not timed_out
                    and not input_cases and response.finish_reason not in ("length", "timeout")):
                try:
                    previous_verdict = json.loads(raw)
                except (ValueError, TypeError):
                    previous_verdict = None
                if isinstance(previous_verdict, dict):
                    format_retry = True
                    messages[-1]["content"] += (
                        "\nPREVIOUS FINAL VERDICT (unvalidated protocol, not evidence of a design defect):\n"
                        + json.dumps(previous_verdict, ensure_ascii=False)
                        + "\nRecheck this same plan within the assigned scope and correct the protocol. "
                          "Preserve any real semantic counterexample in issues; do not silently erase it."
                    )
        timed_out = False
        compact_witness_policy = False
        try:
            compact_witness_policy = json.loads(plan).get('schema_version') == 1
        except (ValueError, TypeError, AttributeError):
            pass
        if compact_witness_policy:
            messages[-1]['content'] += (
                '\nIf a rejection concerns a concrete unsigned packed expression, provide '
                'counterexamples (at most three) in the final JSON: '
                '[{"spec_quote":"exact public clause","expression":"exact packed expression from plan",'
                '"values":{"register_or_input":"sized unsigned literal"},"planned":"numeric result",'
                '"required":"differing numeric result required by public clause"}]. '
                'Use pre-edge values. Other conflicts (missing behavior, timing, priority or '
                'unsupported expressions) need a specific public-clause/plan comparison, '
                'not an invented numeric witness. Do not invent an objection or change the plan.'
            )
        try:
            token_limit = 8192 if native_r1 or qwen_thinking_review else 2048
            # Increase headroom only after actual truncation and with enough
            # time left; do not blindly copy a different model's 8192 setting.
            if gpt_oss_review and attempt_index and attempts[-1].get("finish_reason") == "length" and remaining >= 60:
                token_limit = 4096
            response = client.generate(
                model=model, messages=messages,
                temperature=0.6 if native_r1 or qwen_thinking_review else 0.0,
                top_p=top_p, max_tokens=token_limit,
                seed=None if seed is None else seed + 3571 + attempt_index,
                # Qwen3 has a binary switch, not a low effort level. It needs
                # a complete thinking+verdict budget for semantic comparisons.
                reasoning_effort="none" if qwen_thinking_review and (format_retry or attempt_index > 0) else "low",
                response_format={"type": "json_object"},
                # A native reasoning model may need more than half the budget
                # before emitting its verdict. Do not restart it prematurely;
                # retry invalid completed output only within the time left.
                timeout_seconds=(remaining * 0.65 if (qwen_thinking_review or gpt_oss_review) and attempt_index == 0
                                 and max_attempts > 1 else remaining),
                stream=True,
            )
        except GenerationTimeoutError as error:
            response = error.partial_response
            timed_out = True
        except ConnectionError as error:
            issues = ("Semantic review transport unavailable: " + str(error),)
            status = "transport_error"
            attempts.append({"attempt": attempt_index + 1, "status": status, "issues": list(issues)})
            continue
        raw = response.text or ""
        raw_reasoning = response.reasoning or ""
        accepted, issues, checks, valid = _decode_review_json(raw, required_rules)
        objection_evidence = ()
        coverage_conflict = False
        if valid and accepted and coverage_required:
            behavior_checks = _card_acceptance_evidence(raw, card, input_cases, public_prompt)
            if not all(e['verified'] for e in behavior_checks):
                accepted, valid = False, False
                issues = tuple('Unconfirmed acceptance coverage: '+e['reason']
                               for e in behavior_checks if not e['verified'])
            elif any(not e['consistent'] for e in behavior_checks):
                accepted, coverage_conflict = False, True
                objection_evidence = tuple(e for e in behavior_checks if not e['consistent'])
                issues = tuple(
                    f"Public model transition objection: clause {e['spec_quote']!r}; "
                    f"source {e['source']!r}, inputs {e['inputs']}, actual planned targets "
                    f"{e['actual_planned_targets']}; reviewer derives {e['required_target']!r}. "
                    f"{e['explanation']} Public interpretation remains model-derived."
                    for e in objection_evidence)
        if valid and not accepted and input_cases and not coverage_conflict:
            objection_evidence = _card_rejection_evidence(raw,card,input_cases,public_prompt)
            if not all(item['verified'] for item in objection_evidence):
                accepted, valid = False, False
                issues = ('Unconfirmed state-card rejection: provide an actual state/input/target counterexample.',)
            else:
                # Do not pass unrelated verbal complaints alongside a checked
                # witness. The planner receives only the grounded comparison.
                issues = tuple(
                    f"Public model transition objection: clause {e['spec_quote']!r}; "
                    f"source {e['source']!r}, inputs {e['inputs']}, actual planned targets "
                    f"{e['actual_planned_targets']}; reviewer derives {e['required_target']!r}. "
                    f"{e['explanation']} Public interpretation remains model-derived."
                    for e in objection_evidence)
        if valid and not accepted and compact_witness_policy and 'counterexamples' in raw:
            objection_evidence = verify_objections(raw, plan, public_prompt)
            if not objection_evidence or not all(item['verified'] for item in objection_evidence):
                accepted, valid = False, False
                issues = tuple('Unconfirmed review objection: '+item.get('reason','missing evidence')
                               for item in objection_evidence if not item['verified']) or ('Unconfirmed review objection.',)
        if timed_out or response.finish_reason in ("length", "timeout"):
            accepted, valid = False, False
            issues = ("Semantic review was truncated or timed out; no complete verdict.",)
        status = ("accepted" if accepted else "rejected") if valid else "invalid_output"
        attempts.append({
            "attempt": attempt_index + 1, "status": status,
            "finish_reason": response.finish_reason, "timed_out": timed_out,
            "elapsed_seconds": response.elapsed_seconds,
            "max_tokens": token_limit,
            "raw_response": raw, "raw_reasoning": raw_reasoning,
            "issues": list(issues), "request_policy": response.request_policy,
            "protocol_repair": format_retry,
            "rejection_recheck": pending_rejection is not None,
            "objection_evidence": objection_evidence,
            "behavior_checks": behavior_checks,
        })
        if valid and not accepted and confirm_rejection and pending_rejection is None:
            # Replace direct objection -> planner feedback with one bounded
            # recheck on the same plan, under the unchanged deadline.
            pending_rejection = {"issues": list(issues), "rule_checks": list(checks)}
            valid = False
            status = "rejection_unconfirmed"
            issues = ("Semantic objection needs a complete independent recheck.",)
            continue
        if valid:
            break
    # Recovery belongs to the reviewer, not to the planner. Retain the SAME
    # plan; discard incomplete verdicts and independently check single clauses.
    # A partial response is never converted into a behavioral correction.
    if not valid and pending_rejection is None and required_rules and allow_scope_recovery and len(required_rules) <= 8:
        recovered_checks = []
        scopes = [(rule,) for rule in required_rules]
        if not focus_only:
            scopes.append(())  # Output timing/history/etc. still need checking.
        for scope_index, scope in enumerate(scopes):
            remaining = budget - (time.monotonic() - started)
            if remaining <= 0:
                status = "deadline_exhausted"
                issues = ("Semantic review deadline exhausted before all recovery scopes were checked.",)
                checks = tuple(recovered_checks)
                break
            recovery = _review_single_batch(
                client=client, model=model, public_prompt=public_prompt,
                semantic_contract=semantic_contract, plan=plan, top_p=top_p,
                seed=None if seed is None else seed + 7001 + scope_index,
                timeout_seconds=remaining, required_rules=scope, focus_only=True,
                allow_scope_recovery=False, max_attempts=2 if confirm_rejection else 1,
                confirm_rejection=confirm_rejection,
            )
            attempts.extend({**item, "recovery_scope": list(scope)} for item in recovery.attempts)
            recovered_checks.extend(recovery.rule_checks)
            if recovery.behavior_checks:
                behavior_checks = recovery.behavior_checks
            checks = tuple(recovered_checks)
            raw, raw_reasoning = recovery.raw_response, recovery.raw_reasoning
            issues, status = recovery.issues, recovery.status
            if not recovery.accepted:
                # A complete, specific single-scope counterexample is enough
                # to reject a plan; acceptance requires ALL scopes instead.
                valid = recovery.output_valid
                checks = tuple(recovered_checks)
                break
        else:
            accepted, valid, issues, status = True, True, (), "accepted"
            checks = tuple(recovered_checks)
    return SemanticReviewResult(
        accepted=accepted,
        issues=issues,
        rule_checks=checks,
        raw_response=raw,
        elapsed_seconds=round(time.monotonic() - started, 3),
        output_valid=valid, status=status, raw_reasoning=raw_reasoning,
        attempts=tuple(attempts),
        required_rules=required_rules,
        behavior_checks=behavior_checks,
    )
