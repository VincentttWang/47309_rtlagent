"""Scoped, candidate-bound evidence; simulation success is not specification proof."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


def scoped_behavior(test_status: str | None, authoritative: bool) -> tuple[str, str]:
    if test_status == "passed":
        return (("public_self_test_passed", "trusted_public_checks") if authoritative else
                ("advisory_checks_passed", "advisory_public_checks"))
    if test_status in ("failed", "advisory_failed"):
        return "public_self_test_failed", "failed_public_checks"
    return "unverified", "structural_only"


def executed_points(verification: dict, *, testbench: Path, candidate_sha256: str,
                    authoritative: bool) -> dict:
    """Read framework-owned point records, never model diagnostics as proof.

    IDs include exact test bytes. Incomplete, duplicate, malformed or timed-out
    transcripts cannot authorize candidate replacement. Expected values belong
    to the fixed public test, not to RTL or a subsequent reviewer.
    """
    result = {"status": "unavailable", "candidate_sha256": candidate_sha256,
              "suite_sha256": hashlib.sha256(testbench.read_bytes()).hexdigest(),
              "passed": [], "failed": [], "whole_spec_coverage": "not_proven"}
    if not authoritative:
        return dict(result, reason="advisory_oracle")
    stages = verification.get("stages", {})
    if not all(stages.get(s, {}).get("status") == "passed" for s in ("compile", "elaborate")):
        return dict(result, reason="structure_not_confirmed")
    simulation = stages.get("simulate", {})
    if simulation.get("status") not in ("passed", "failed") or simulation.get("return_code") != 0:
        return dict(result, reason="simulation_incomplete")
    log = simulation.get("log_file")
    if not log or not Path(log).is_file():
        return dict(result, reason="simulation_log_unavailable")
    text = Path(log).read_text(encoding="utf-8", errors="replace")
    points, summaries = {}, {}
    for line in text.splitlines():
        if line.startswith("PUBLIC_POINT "):
            match = re.fullmatch(r"PUBLIC_POINT ([a-z0-9_]+) (\d+) ([01])", line.strip())
            if not match or (match[1], int(match[2])) in points:
                return dict(result, reason="invalid_or_duplicate_point")
            points[match[1], int(match[2])] = match[3] == "1"
        elif line.startswith("PUBLIC_POINTS_DONE "):
            match = re.fullmatch(r"PUBLIC_POINTS_DONE ([a-z0-9_]+) (\d+)", line.strip())
            if not match or match[1] in summaries:
                return dict(result, reason="invalid_or_duplicate_summary")
            summaries[match[1]] = int(match[2])
    if not summaries or {scope for scope, _ in points} != set(summaries):
        return dict(result, reason="missing_point_summary")
    for scope, count in summaries.items():
        if not 0 < count <= 65536 or {i for s, i in points if s == scope} != set(range(count)):
            return dict(result, reason="incomplete_point_set")
    for (scope, index), passed in sorted(points.items()):
        point_id = f"sim:{result['suite_sha256']}:{scope}:{index}"
        result["passed" if passed else "failed"].append(point_id)
    return dict(result, status="complete", reason="executed_fixed_public_suite")


def scenario_observations(verification: dict, *, testbench: Path, task) -> dict:
    """Untrusted oracle observations from an exactly regenerated framework TB.

    A later independent review can authorize ONLY its executed failing point.
    This function itself authorizes none of the model-authored expectations.
    """
    result = {"status": "unavailable", "points": {},
              "test_sha256": hashlib.sha256(testbench.read_bytes()).hexdigest()}
    try:
        from fpga_agent.design_contract import extract_design_contract
        from fpga_agent.test_scenarios import validate_scenarios, render_scenarios
        contract = extract_design_contract(task.prompt, design_top=task.design_top)
        for name in ("independent_scenarios.json", "scenarios.json"):
            path = testbench.parent / name
            if not path.is_file():
                continue
            value = json.loads(path.read_text(encoding="utf-8"))
            if not validate_scenarios(value, contract, task.prompt) and render_scenarios(value, contract) == testbench.read_text(encoding="utf-8"):
                break
        else:
            return dict(result, reason="not_framework_bound")
        stages = verification.get("stages", {})
        simulation = stages.get("simulate", {})
        if (not all(stages.get(s, {}).get("status") == "passed" for s in ("compile", "elaborate"))
                or simulation.get("status") not in ("passed", "failed") or simulation.get("return_code") != 0):
            return dict(result, reason="execution_incomplete")
        log = simulation.get("log_file")
        if not log or not Path(log).is_file():
            return dict(result, reason="log_unavailable")
        for line in Path(log).read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("SCENARIO_POINT "):
                continue
            match = re.fullmatch(r"SCENARIO_POINT (\d+) (\d+) ([A-Za-z_]\w*) ([01])", line.strip())
            if not match:
                return dict(result, points={}, reason="invalid_point")
            key = f"{match[1]}:{match[2]}:{match[3]}"
            if key in result['points']:
                return dict(result, points={}, reason="duplicate_point")
            step = value['traces'][int(match[1])]['steps'][int(match[2])]
            if match[3] not in step['expect']:
                return dict(result, points={}, reason="undeclared_point")
            result['points'][key] = match[4] == '1'
        return dict(result, status="observed", reason="oracle_still_advisory")
    except (ValueError, TypeError, KeyError, IndexError, OSError):
        return dict(result, points={}, reason="invalid_framework_evidence")


def retain_scenario_witnesses(evaluation: dict, bank: set[tuple[str, str]]) -> dict:
    observations = evaluation.get('scenario_observations') or {}
    points = observations.get('points', {})
    test_hash = observations.get('test_sha256')
    review = evaluation.get('counterexample_review') or {}
    # Actual provider validates both independent answers, public quotes, executed
    # values and the candidate/test hashes before returning this status.
    reviews = review.get('reviews', [])
    agreed = (len(reviews) == 2 and all(isinstance(w, dict) for w in reviews)
              and reviews[0].get('failure_quote') == reviews[1].get('failure_quote'))
    if review.get('status') == 'rtl_defect' and agreed and observations.get('status') == 'observed':
        for witness in review.get('reviews', [])[:1]:
            if not isinstance(witness, dict):
                continue
            match = re.search(r'\btrace=(\d+) step=(\d+) output=([A-Za-z_]\w*)\b', witness.get('failure_quote', ''))
            if match:
                key = f"{match[1]}:{match[2]}:{match[3]}"
                if points.get(key) is False:
                    bank.add((test_hash, key))
    result = {"passed": [], "failed": [], "scope": "independently_corroborated_executed_points_only"}
    for suite, key in sorted(bank):
        if suite == test_hash and key in points:
            result['passed' if points[key] else 'failed'].append(f"sim:{suite}:scenario:{key}")
    return result
