"""Conservative contradictions in public JSON plans, never DUT generation.

Unsupported notation abstains. Successful checks do not establish correctness.
"""
from __future__ import annotations

import ast
import json
import operator
import re

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_vector_contracts import extract_galois_contract


def _word_expression(text: str, state: str, value: int, width: int) -> int:
    """Interpret only bounded integer bit equations; no eval, calls or attributes."""
    tree = ast.parse(text, mode="eval")
    if len(list(ast.walk(tree))) > 100:
        raise ValueError("expression too large")
    ops = {ast.BitXor: operator.xor, ast.BitAnd: operator.and_,
           ast.BitOr: operator.or_, ast.LShift: operator.lshift,
           ast.RShift: operator.rshift}
    def visit(node):
        if isinstance(node, ast.Name) and node.id in {state, "old_" + state}:
            return value
        if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value < (1 << (width + 1)):
            return node.value
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in {state, "old_" + state}:
            index = visit(node.slice)
            if not 0 <= index < width:
                raise ValueError("out of bounds")
            return (value >> index) & 1
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, (ast.LShift, ast.RShift)) and not 0 <= right <= width:
                raise ValueError("unbounded shift")
            return ops[type(node.op)](left, right)
        raise ValueError("unsupported notation")
    return visit(tree.body) & ((1 << width) - 1)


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
    contract = extract_design_contract(public_prompt)
    feedback = extract_galois_contract(contract, public_prompt)
    if feedback:
        for row in registers:
            if row.get("name") != feedback.state or row.get("width") != feedback.width:
                continue
            update = row.get("update", "")
            match = re.fullmatch(r"\s*(?:next_)?" + re.escape(feedback.state) + r"\s*(?:=|:=)\s*(.*?)\s*;?\s*", update)
            if not match:
                continue
            for value in [0, *(1 << bit for bit in range(feedback.width)), (1 << feedback.width) - 1]:
                try:
                    actual = _word_expression(match[1], feedback.state, value, feedback.width)
                except (ValueError, SyntaxError, TypeError, RecursionError):
                    break  # No guess at prose, concatenations or auxiliary symbols.
                shifted = value >> 1 if feedback.direction == "right" else value << 1
                source = (value >> (0 if feedback.direction == "right" else feedback.width - 1)) & 1
                expected = (shifted ^ (feedback.mask if source else 0)) & ((1 << feedback.width) - 1)
                if actual != expected:
                    issues.append(f"compact_plan_public_equation_conflict: with reset inactive and pre-edge "
                                  f"{feedback.state}=0x{value:x}, planned update yields 0x{actual:x}; "
                                  f"the public {feedback.direction} shift and distributed feedback clauses yield "
                                  f"0x{expected:x}. Correct the actual update equation, not its boundary-check promises.")
                    break
    return tuple(issues)
