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
                    authoritative: bool, task=None) -> dict:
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
    if not summaries and not points and task is not None:
        observations=scenario_observations(verification,testbench=testbench,task=task)
        if observations.get('complete'):
            for key,passed in sorted(observations['points'].items()):
                result['passed' if passed else 'failed'].append(f"sim:{result['suite_sha256']}:scenario:{key}")
            return dict(result,status='complete',reason='executed_framework_public_relation')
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
        from fpga_agent.test_scenarios import bound_scenarios
        value=bound_scenarios(testbench,task)
        if value is None:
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
        required={f'{i}:{j}:{name}' for i,trace in enumerate(value['traces'])
                  for j,step in enumerate(trace['steps']) for name in step['expect']}
        return dict(result, status="observed", reason="oracle_still_advisory",
                    complete=bool(required) and set(result['points'])==required)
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
    literal = review.get('executed_witness') or {}
    if (review.get('status') == 'rtl_defect' and review.get('reason') == 'literal_numeric_witness'
            and observations.get('status') == 'observed' and test_hash
            and literal.get('test_sha256') == test_hash
            and literal.get('candidate_sha256') == evaluation.get('candidate_sha256')
            and literal.get('expected') == literal.get('test_expected')
            and type(literal.get('expected')) is int
            and literal.get('actual') != literal['expected']
            and points.get(literal.get('point')) is False):
        bank.add((test_hash, literal['point']))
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


def retained_failure_diagnostics(evidence, bank, observations=None):
    """Select ONLY diagnostics of previously confirmed, identical test points.

    Without observations this is a prioritization hint, not authorization.
    Callers must validate current candidate/test bytes and bound execution
    observations before promoting a retained point to an actionable failure.
    """
    suite=evidence.get('test_sha256')
    if not isinstance(suite,str) or not suite:return []
    if observations is not None and (observations.get('status')!='observed'
            or observations.get('test_sha256')!=suite):return []
    selected=[]
    for line in (evidence.get('failure') or {}).get('diagnostics',[]):
        match=re.fullmatch(r'SELFTEST_FAIL trace=(\d+) step=(\d+) output=([A-Za-z_]\w*) '
            r'expected=\d+ actual=[0-9a-fA-FxXzZ]+',line.strip())
        if not match:continue
        point=f'{match[1]}:{match[2]}:{match[3]}'
        if (suite,point) not in bank:continue
        if observations is not None and observations.get('points',{}).get(point) is not False:continue
        selected.append(line)
    return selected


def executed_scenario_witness(evidence, test_source, task):
    """Bind one observed failure to exact framework history, not model prose.

    This establishes WHAT executed, never whether the test expectation is right.
    No missing log, phase, reset or expected value is reconstructed.
    """
    from fpga_agent.test_scenarios import bound_scenarios
    from fpga_agent.test_scenarios import scenario_contract
    try:
        if hashlib.sha256(test_source.encode()).hexdigest()!=evidence.get('test_sha256'):return None
        verification = evidence.get('verification') or {}
        path = Path(verification['testbench_file'])
        if path.read_bytes().decode('utf-8') != test_source:
            return None
        value = bound_scenarios(path, task)
        if value is None:
            return None
        observations = scenario_observations(verification, testbench=path, task=task)
        if observations.get('status') != 'observed':
            return None
        text = Path(verification['stages']['simulate']['log_file']).read_text(encoding='utf-8', errors='replace')
        diagnostics = (evidence.get('failure') or {}).get('diagnostics', [])
        contract = scenario_contract(path,task)
        widths = {p.name:p.width for p in contract.ports if p.direction=='output'}
        for line in diagnostics:
            match = re.fullmatch(r'SELFTEST_FAIL trace=(\d+) step=(\d+) output=([A-Za-z_]\w*) expected=(\d+) actual=([0-9a-fA-FxXzZ]+)',line.strip())
            if not match or line.strip() not in text.splitlines():
                continue
            trace, step, output, expected, actual = match.groups()
            trace, step, expected = int(trace), int(step), int(expected)
            point = f'{trace}:{step}:{output}'
            if observations['points'].get(point) is not False:
                continue
            history = value['traces'][trace]['steps'][:step+1]
            if history[-1]['expect'].get(output) != expected:
                continue
            actual = actual.lower() if re.search('[xz]',actual,re.I) else int(actual,16)
            packet = dict(trace=trace, step=step, output=output, width=widths[output],
                history=[{k:s[k] for k in ('inputs','phase','cycles')} for s in history],
                clock_ports=list(contract.clock_ports), clock_edge=contract.clock_edge,
                phase_semantics='settled: drive then check without edge; edge: after last active edge and NBA settling',
                test_expected=expected, actual=actual, failure_quote=line.strip(),
                candidate_sha256=evidence.get('candidate_sha256'), test_sha256=evidence['test_sha256'])
            packet['witness_id'] = hashlib.sha256(json.dumps(packet,sort_keys=True).encode()).hexdigest()
            return packet
    except (KeyError,ValueError,TypeError,IndexError,OSError):
        return None
    return None


def repair_regression_points(evaluation, task, *, max_points=4):
    """Small, executed fail/pass examples; never promote an advisory oracle.

    Histories and values come from the same immutable framework driver. This
    packet helps a repair preserve passing points; selection still re-executes
    the full suite and retains its existing witness-regression policy.
    """
    relations = evaluation.get('relation_evidence') or {}
    if relations.get('status') == 'observed':
        result = []
        confirmed=set((evaluation.get('public_witness_replay') or {}).get('passed', [])) | set(
            (evaluation.get('public_witness_replay') or {}).get('failed', []))
        for state in ('failed','passed'):
            for row in relations.get('assertions', []):
                if (row.get('status') != state or not (row.get('repair_eligible') or row.get('scenario_witness_id') in confirmed)
                        or not row.get('input_history') or 'expected_value' not in row
                        or row.get('candidate_sha256') != evaluation.get('candidate_sha256')):
                    continue
                item = dict(output=row['output'], expected=row['expected_value'], history=row['input_history'],
                    point_id=row['point_id'], observed_status=state,
                    candidate_sha256=evaluation['candidate_sha256'], authority_scope='this_relation_only')
                if len(json.dumps(result+[item]))<=6000:
                    result.append(item)
                if sum(p['observed_status']==state for p in result)>=max(1,max_points//2):
                    break
        return result
    points = evaluation.get('executed_public_points') or {}
    if points.get('status') != 'complete':
        return []
    try:
        verification = evaluation['verification']
        path = Path(verification['testbench_file'])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != points.get('suite_sha256'):
            return []
        from fpga_agent.test_scenarios import bound_scenarios
        scenarios = bound_scenarios(path, task)
        from fpga_agent.design_contract import extract_design_contract
        from fpga_agent.public_waveform import explicit_combinational_observations
        wave = explicit_combinational_observations(extract_design_contract(task.prompt), task.prompt)
        waveform_points = []
        if wave:
            inputs, _, observations = wave
            for values, expected in sorted(observations.items()):
                for (output, bit), value in sorted(expected.items()):
                    waveform_points.append(dict(inputs=dict(zip((p.name for p in inputs), values)),
                        phase='settled', cycles=0, output=output, bit=bit, expected=value))
        result = []
        for status in ('failed', 'passed'):
            for point in points.get(status, []):
                prefix = f'sim:{digest}:'
                if not isinstance(point, str) or not point.startswith(prefix):
                    continue
                key = point[len(prefix):]
                item = None
                if key.startswith('scenario:') and scenarios:
                    trace, step, output = key[9:].split(':')
                    history = scenarios['traces'][int(trace)]['steps'][:int(step)+1]
                    if len(history) <= 24 and output in history[-1].get('expect', {}):
                        item = dict(output=output, expected=history[-1]['expect'][output],
                            history=[{k: s[k] for k in ('inputs', 'phase', 'cycles')} for s in history])
                elif key.startswith('waveform:'):
                    item = waveform_points[int(key[9:])]
                if item:
                    packet = dict(item, observed_status=status, point_id=point,
                        candidate_sha256=evaluation.get('candidate_sha256'))
                    if len(json.dumps(result + [packet])) > 6000:
                        continue
                    result.append(packet)
                    if sum(p['observed_status'] == status for p in result) >= max_points // 2:
                        break
        return result
    except (KeyError, ValueError, TypeError, IndexError, OSError):
        return []
