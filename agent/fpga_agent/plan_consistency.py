"""Conservative contradictions in public JSON plans, never DUT generation.

Unsupported notation abstains. Successful checks do not establish correctness.
"""
from __future__ import annotations

import json
import re



def compact_plan_conflicts(plan: str, public_prompt: str) -> tuple[str, ...]:
    try:
        card = json.loads(plan)
    except (TypeError, ValueError):
        return ()
    if not isinstance(card, dict) or card.get("schema_version") != 1:
        return ()
    registers, states = card.get("registers", []), card.get("states", [])
    if not all(isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
               for rows in (registers, states, card.get("rules", []))):
        return ()
    issues = []
    # Check explicitly declared predicate scope against the actual rule guards.
    # This checks the model's own contradiction, not a guessed protocol family.
    for boundary in card.get("boundary_checks", []):
        if not isinstance(boundary, str):
            continue
        scope = re.search(r"\b([A-Za-z_]\w*(?:\[\d+\])?)\s+is\s+used\s+only\b.*?\bin\s+['\"]([A-Za-z_]\w*)['\"]\s+state", boundary, re.I)
        if not scope:
            continue
        predicate, allowed = scope.groups()
        for index, rule in enumerate(card.get("rules", [])):
            condition = rule.get("condition", "")
            if not isinstance(condition, str):
                continue
            state = re.search(r"\b([A-Za-z_]\w*)\s*==\s*['\"]([A-Za-z_]\w*)['\"]", condition)
            if state and state[1] in {r.get('name') for r in registers} and state[2] != allowed and re.search(r"(?<!\w)" + re.escape(predicate) + r"(?!\w)", condition):
                issues.append(f"compact_plan_predicate_scope_conflict: rules[{index}] guards state "
                              f"{state[2]!r} using {predicate}, but the plan explicitly restricts this "
                              f"predicate to {allowed!r}. Resolve the actual guard against the public "
                              "start-versus-payload clauses; a boundary-check promise does not override a guard.")
    names = {row.get("name") for row in states if isinstance(row.get("name"), str)}
    # Only a register explicitly used as the selector of these named states.
    # Distributed flags, one-hot vectors and independent machines are not inferred.
    for row in registers:
        name, width = row.get("name"), row.get("width")
        if not isinstance(name, str) or type(width) is not int or not 0 < width < 16:
            continue
        selected = set()
        for rule in card.get("rules", []):
            condition = rule.get("condition", "")
            if isinstance(condition, str):
                selected.update(re.findall(rf"\b{re.escape(name)}\s*==\s*['\"]?([A-Za-z_]\w*)", condition))
        selected &= names
        if len(selected) > 1 << width:
            issues.append(f"compact_plan_state_capacity: register {name!r} has {width} bits but guards distinguish "
                          f"{len(selected)} named values {sorted(selected)}. Specify a sufficient encoding or explicit equivalent aliases.")
    return tuple(issues)
