"""Public-only model review of actual RTL, with bounded witness validation.

Arithmetic grounding is NOT proof of the model's public-spec interpretation.
No task classification, stored answers, testbench or private feedback is used.
"""
from __future__ import annotations

import json
import hashlib
import re
import time
import itertools
from pathlib import Path

from fpga_agent.llm import GenerationTimeoutError
from fpga_agent.review_evidence import _packing_source_widths, literal, packed_value, expression_observation
from fpga_agent.index_relations import INDEX_RELATION_PROTOCOL, check_index_relation, index_example_context
from fpga_agent.sampled_relations import RELATION_SANITY, sampled_assignments, audit_sampled_relations
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.semantic_ir import public_selection


REVIEW_SYSTEM = """Review the ACTUAL RTL against the PUBLIC specification, not its intent.
No prior implementation plan is supplied; public text is authoritative.
Check each output and state update independently, including source/destination
indices, operation, boundary, controls, old-state sampling and visibility.
For each state-table output include every asserted row. For each target state
include every incoming row; a one-hot interface may permit multiple active bits,
so do not silently replace independent equations with a priority encoder.
Read each declared index literally when mapping concatenations and aliases.
Evaluate sized constants at their declared widths before evaluating conditions.
Check input changes while a waveform clock is constant, not only active edges.
For sequence detection include near-matches and overlaps, not just the named word.
Do not require initial values, reset, clocks or endpoint values that are unspecified.
Do not mistake a correct prose plan for a correct implementation.
Return JSON {"accepted":true,"issues":[]} or {"accepted":false,"issues":[...]}
Each issue must contain spec_quote (exact public clause), rtl_quote (exact code),
expression (exact RHS substring of rtl_quote), values (whole signal names to
unsigned numeric pre-edge values), actual, required (unsigned numeric expression
values), explanation (why this clause and code disagree under these values).
Also provide destination (the exact assigned signal/bit) and required_expression
(an executable unsigned expression using declared signals, derived from PUBLIC
text). Both actual and required arithmetic will be checked. Unspecified means
no obligation, NOT a requirement to drive X/Z or leave a signal unassigned.
Use asymmetric concrete values, not direction labels. Quote the implemented RHS,
not a replacement expression. Do not issue a rejection without a distinguishing
witness. Unsupported temporal/control reasoning may be reported as unknown,
not fabricated arithmetic. Return no replacement RTL or testbench.
Report at most FOUR actual defects, not a checklist of correct statements.
If actual equals required, it is NOT an issue. The quote must identify the public
requirement for the SAME destination as rtl_quote. Use a single assignment as
rtl_quote, its exact RHS as expression, and WHOLE signal names as values keys
(e.g. a packed vector's numeric value, never a slice/bit name as the key).
For each destination independently read its public examples before deriving a
required value. Do not copy source-index direction from another output or from
the candidate itself. Distinguish an omitted output bit from its adjacent valid
bit; never invent an expected value for an unspecified destination.
The supplied assignment observations describe only WHAT THIS CODE DOES. They
are not expected answers. Independently derive required behavior from public
text, and choose one-hot/asymmetric inputs that separate different source bits.
Prefer one short, concrete, checked defect to many repetitive statements."""


def candidate_assignment_observations(source: str) -> dict:
    """Bounded implemented assignment facts; never infer public expected behavior."""
    executable, widths = _packing_source_widths(source)
    assignments = []
    for match in re.finditer(
        r'\b(?P<destination>[A-Za-z_]\w*(?:\[[^\]\n]+\])?)\s*'
        r'(?:<=|(?<![=!<>])=(?!=))\s*(?P<rhs>[^;\n]{1,2048});', executable,
    ):
        destination, expression = match['destination'], match['rhs'].strip()
        observation = expression_observation(expression, widths, target=destination)
        assignments.append({"destination": destination, "expression": expression,
                            "actual_expression_observation": observation})
        if len(assignments) == 32:
            break
    return {"scope": "actual model code only; expected behavior NOT supplied",
            "signal_widths": widths, "assignments": assignments}


def audit_output_relations(*, client, model, task, source, run_dir, timeout_seconds, seed):
    """Model derives relations without RTL; scripts search bounded witnesses only."""
    executable, widths = _packing_source_widths(source)
    public_outputs={p.name:p for p in extract_design_contract(task.prompt).ports if p.direction=='output'}
    assignments = [{'destination': m[1], 'expression': m[2].strip()} for m in re.finditer(
        r'\bassign\s+([A-Za-z_]\w*(?:\[[^\]\n]+\])?)\s*=\s*([^;]+);', executable)]
    # Sampling is deliberately bounded. Duplicate/multiple drivers cannot be
    # interpreted as one unconditional assignment; procedural logic abstains.
    counts = {a['destination']:sum(b['destination']==a['destination'] for b in assignments) for a in assignments}
    assignments = [a for a in assignments if counts[a['destination']]==1
                   and public_selection(a['destination'],public_outputs) is not None][:16]
    result = {'status':'unknown','diagnostics':[], 'evidence':[],
              'scope':'model public relation derivation plus bounded arithmetic probes'}
    if not assignments or re.search(r'\b(?:always|always_ff|always_comb|always_latch|initial)\b',executable):
        return dict(result, reason='pure continuous public-output relations unsupported for this source')
    destinations = [a['destination'] for a in assignments]
    messages = [{'role':'system','content':
        'Independently derive each requested destination from ONLY the public specification. '
        'Return JSON {"relations":[{"destination":"exact requested destination", "specified":true, '
        '"spec_quote":"exact relevant public clause", "expression":"unsigned expression using declared signals"}]}. '
        'Return specified:false for unspecified, ambiguous or unsupported behavior. Do NOT invent endpoints, '
        'clocks, resets or values. Evaluate every destination independently from its own numeric public examples. '
        'Give one concise relation per destination, no RTL, no testbench, no numeric truth table.'
        + INDEX_RELATION_PROTOCOL},
        {'role':'user','content':'PUBLIC SPECIFICATION:\n'+task.prompt+
         '\nSIGNAL WIDTHS:\n'+json.dumps(widths)+'\nDESTINATIONS:\n'+json.dumps(destinations)
         +'\nLITERAL PUBLIC NUMERIC EXAMPLE SENTENCES (not inferred answers):\n'
         +json.dumps(index_example_context(task.prompt,destinations,widths))}]
    run_dir.mkdir(parents=True,exist_ok=True)
    (run_dir/'relation_request.json').write_text(json.dumps(messages,indent=2),encoding='utf-8')
    try:
        response=client.generate(model=model,messages=messages,temperature=0.0,top_p=0.01,
            max_tokens=4096,reasoning_effort='none',response_format={'type':'json_object'},
            timeout_seconds=timeout_seconds,seed=seed,stream=True)
        (run_dir/'relation_response.json').write_text(json.dumps({'text':response.text,
            'finish_reason':response.finish_reason},indent=2),encoding='utf-8')
        if response.finish_reason in ('length','timeout'):
            raise ValueError('incomplete relation derivation')
        payload=json.loads(response.text)
        rows=payload['relations']
        if not isinstance(rows,list) or len(rows)>16:
            raise ValueError('invalid relation list')
        for assignment in assignments:
            matches=[r for r in rows if isinstance(r,dict) and r.get('destination')==assignment['destination']]
            if len(matches)!=1 or matches[0].get('specified') is not True:
                continue
            row=matches[0]; quote=row.get('spec_quote'); expected=row.get('expression')
            norm=lambda s: re.sub(r'\s+',' ',s).strip()
            if not isinstance(quote,str) or len(quote.strip())<8 or norm(quote) not in norm(task.prompt):
                continue
            if not isinstance(expected,str):
                continue
            names=sorted(set(re.findall(r'\b[A-Za-z_]\w*\b',assignment['expression']+' '+expected)) & widths.keys())
            zero={name:0 for name in names}
            probes=[zero,{name:(1<<widths[name])-1 for name in names}]
            if sum(widths[n] for n in names)<=8:
                probes.extend(dict(zip(names,v)) for v in itertools.product(*(range(1<<widths[n]) for n in names)))
            else:
                for name in names[:4]:
                    bits=range(widths[name]) if widths[name]<=32 else sorted({0,widths[name]//2,widths[name]-1})
                    for bit in bits:
                        probes.append({**zero,name:1<<bit})
            for values in probes:
                try:
                    actual,_=packed_value(assignment['expression'],widths,values)
                    required,_=packed_value(expected,widths,values)
                    if actual==required:
                        continue
                    # Feed the same strict witness validator; expected relations
                    # are model-derived, NOT authoritative public answers.
                    issue={'destination':assignment['destination'],'expression':assignment['expression'],
                        'rtl_quote':f"assign {assignment['destination']} = {assignment['expression']};",
                        'spec_quote':quote,'required_expression':expected,'values':values,
                        'actual':actual,'required':required,
                        'explanation':'Independent public-only relation differs at this destination under bounded probes.'}
                    checked=validate_candidate_verdict(json.dumps({'accepted':False,'issues':[issue],
                        'indexed_relations':payload.get('indexed_relations',{})}),source,task.prompt)
                    result['diagnostics'].extend(checked['diagnostics'])
                    result['evidence'].extend(checked['evidence'])
                    break
                except (ValueError,TypeError,KeyError):
                    break
            if len(result['diagnostics'])>=4:
                break
        if result['diagnostics']:
            result['status']='grounded_model_conflict'
    except (GenerationTimeoutError,ConnectionError,ValueError,TypeError,KeyError):
        pass
    (run_dir/'relation_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


def validate_candidate_verdict(raw: str, source: str, public_prompt: str) -> dict:
    result = {"status": "unknown", "diagnostics": [], "evidence": [],
              "scope": "model public-spec interpretation; arithmetic grounding only"}
    try:
        verdict = json.loads(raw)
        if not isinstance(verdict, dict) or type(verdict.get("accepted")) is not bool:
            raise ValueError("invalid verdict")
        issues = verdict.get("issues")
        if not isinstance(issues, list) or len(issues) > 16:
            raise ValueError("invalid issue list")
        if verdict["accepted"] and not issues:
            return dict(result, status="no_conflict_reported")
        if verdict["accepted"] or not issues:
            raise ValueError("contradictory verdict")
        _, widths = _packing_source_widths(source)
        normalize = lambda text: re.sub(r"\s+", "", text)
        # A verbose or partly invalid review must not hide another grounded
        # objection. Still bound parsing; validate each item independently.
        for issue in issues:
            try:
                if not isinstance(issue, dict):
                    raise ValueError("issue must be an object")
                quote, code, expression = (issue[k] for k in ("spec_quote", "rtl_quote", "expression"))
                if not all(isinstance(v, str) and v.strip() for v in (quote, code, expression)):
                    raise ValueError("missing quotes/expression")
                if len(quote.strip()) < 8 or re.sub(r"\s+", " ", quote).strip() not in re.sub(r"\s+", " ", public_prompt):
                    raise ValueError("public quote absent")
                if normalize(code) not in normalize(source) or normalize(expression) not in normalize(code):
                    raise ValueError("implemented expression absent")
                # Require an assignment RHS, not an invented expression in a
                # comment, string, LHS or another piece of code.
                executable = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', '', source, flags=re.S)
                rhs = re.findall(r'(?:<=|(?<![=!<>])=(?!=))\s*([^;]+);', executable)
                if not any(normalize(expression) == normalize(v) for v in rhs):
                    raise ValueError("expression is not an exact assignment RHS")
                destination = issue.get("destination")
                required_expression = issue.get("required_expression")
                if not isinstance(destination, str) or not isinstance(required_expression, str):
                    raise ValueError("missing destination or public required expression")
                assignments = candidate_assignment_observations(source)['assignments']
                if not any(normalize(destination) == normalize(a['destination'])
                           and normalize(expression) == normalize(a['expression']) for a in assignments):
                    raise ValueError("destination does not own this assignment RHS")
                family = destination.split('[',1)[0]
                relations = verdict.get('indexed_relations', {})
                relation = relations.get(family) if isinstance(relations,dict) else None
                index_check = check_index_relation(public_prompt,destination,required_expression,relation,widths)
                if index_check['status'] == 'unknown':
                    raise ValueError(index_check['reason'])
                computed, expression_width = packed_value(expression, widths, issue["values"])
                actual, required = literal(issue["actual"]), literal(issue["required"])
                if computed != actual or actual == required or required >= (1 << expression_width):
                    raise ValueError("miscomputed or non-distinguishing witness")
                expected, _ = packed_value(required_expression, widths, issue['values'])
                if expected != required:
                    raise ValueError("public required expression contradicts required value")
                explanation = issue.get("explanation")
                if not isinstance(explanation, str) or not explanation.strip():
                    raise ValueError("missing explanation")
                result["evidence"].append(dict(issue, computed=computed, grounded=True,
                    index_relation=relation, public_index_check=index_check))
                result["diagnostics"].append(
                    f"Public model review: destination {destination!r}; clause {quote!r}; "
                    f"implemented RHS {expression!r}; public-derived required RHS {required_expression!r}; "
                    f"values {issue['values']} compute {actual}, reviewer derives {required}. "
                    f"{explanation} This is model-derived semantic evidence, not an executed test.")
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
                result["evidence"].append({"grounded": False, "reason": str(error)})
        if result["diagnostics"]:
            result["status"] = "grounded_model_conflict"
        return result
    except (ValueError, TypeError) as error:
        return dict(result, reason=str(error))


def confirm_public_conflicts(*, client, model, task, source, result, timeout_seconds, seed, run_dir):
    """Independent public-only derivation; never show the proposed answer or DUT."""
    witnesses = [e for e in result.get('evidence', []) if e.get('grounded')]
    questions = [{'destination': e['destination'], 'values': e['values']} for e in witnesses]
    messages = [{"role": "system", "content": (
        'Derive behavior ONLY from the public specification for the requested destinations and inputs. '
        'Return JSON {"results":[{"destination":"exact destination", "specified":true, '
        '"spec_quote":"exact public clause", "expression":"unsigned expression using declared signals", '
        '"value":0}]}. For unspecified or unresolved behavior return specified:false, without a value. '
        'Read each output clause and numeric example independently. An unspecified endpoint is NOT '
        'required to drive X/Z. Return at most one concise expression per question. No RTL or testbench.'
        + INDEX_RELATION_PROTOCOL)},
        {"role": "user", "content": 'PUBLIC SPECIFICATION:\n' + task.prompt +
         '\nDECLARED SIGNAL WIDTHS:\n' + json.dumps(_packing_source_widths(source)[1]) +
         '\nQUESTIONS:\n' + json.dumps(questions)
         +'\nLITERAL PUBLIC NUMERIC EXAMPLE SENTENCES (not inferred answers):\n'
         +json.dumps(index_example_context(task.prompt,[e['destination'] for e in witnesses],
             _packing_source_widths(source)[1]))}]
    (run_dir / 'confirmation_request.json').write_text(json.dumps(messages, indent=2), encoding='utf-8')
    confirmed = []
    try:
        response = client.generate(model=model, messages=messages, temperature=0.0, top_p=0.01,
            max_tokens=4096, reasoning_effort='none', response_format={'type':'json_object'},
            timeout_seconds=timeout_seconds, seed=seed, stream=True)
        (run_dir / 'confirmation_response.json').write_text(json.dumps({'text':response.text,
            'finish_reason':response.finish_reason}, indent=2), encoding='utf-8')
        if response.finish_reason in ('timeout','length'):
            raise ValueError('incomplete independent confirmation')
        payload = json.loads(response.text)
        rows = payload['results']
        widths = _packing_source_widths(source)[1]
        norm = lambda s: re.sub(r'\s+', ' ', s).strip()
        if not isinstance(rows, list) or len(rows) != len(witnesses):
            raise ValueError('confirmation question count mismatch')
        for evidence, row in zip(witnesses, rows):
            if (not isinstance(row,dict) or row.get('destination') != evidence['destination']
                    or row.get('specified') is not True):
                continue
            quote = row.get('spec_quote')
            if not isinstance(quote,str) or len(quote.strip()) < 8 or norm(quote) not in norm(task.prompt):
                continue
            relations = payload.get('indexed_relations',{})
            relation = relations.get(evidence['destination'].split('[',1)[0]) if isinstance(relations,dict) else None
            index_check = check_index_relation(task.prompt,evidence['destination'],row['expression'],relation,widths)
            if index_check['status'] == 'unknown':
                continue
            value, _ = packed_value(row['expression'], widths, evidence['values'])
            if value == literal(row['value']) == literal(evidence['required']):
                # Agreement on one saturated input does not confirm a mapping:
                # different indices often agree at all-ones. Check the two
                # MODEL-derived relations on independent bounded probes too.
                names = sorted(set(re.findall(r'\b[A-Za-z_]\w*\b',
                    row['expression'] + ' ' + evidence['required_expression'])) & widths.keys())
                zero = {name: 0 for name in names}
                probes = [zero, {name: (1 << widths[name]) - 1 for name in names}]
                if sum(widths[name] for name in names) <= 8:
                    probes.extend(dict(zip(names, values)) for values in itertools.product(
                        *(range(1 << widths[name]) for name in names)))
                else:
                    for name in names[:4]:
                        bits = range(widths[name]) if widths[name] <= 32 else sorted(
                            {0, widths[name] // 2, widths[name] - 1})
                        probes.extend({**zero, name: 1 << bit} for bit in bits)
                agreement = all(packed_value(row['expression'], widths, values)[0] ==
                    packed_value(evidence['required_expression'], widths, values)[0]
                    for values in probes)
                if agreement:
                    confirmed.append(dict(evidence, independent_confirmation=row,
                        confirmation_index_check=index_check,
                        confirmation_probe_count=len(probes)))
    except (GenerationTimeoutError, ConnectionError, ValueError, TypeError, KeyError, AttributeError):
        pass
    # Unconfirmed criticism is not allowed into the RTL repair prompt.
    diagnostics = [d for e,d in zip(witnesses,result['diagnostics'])
                   if any(c['destination']==e['destination'] and c['expression']==e['expression']
                          and c['values']==e['values'] for c in confirmed)]
    return dict(result, status='grounded_model_conflict' if confirmed else 'unknown',
                diagnostics=diagnostics, evidence=confirmed,
                independent_confirmation=True, reason=None if confirmed else 'public derivations disagree or unavailable')


def replay_public_witnesses(source: str, task, witnesses: list[dict]) -> dict:
    """Replay confirmed combinational public-input points, without model calls.

    Not a simulator or a public pass verdict. Stateful logic, internal signals,
    slices, multiple drivers and unsupported arithmetic abstain. In particular
    a changed expression alone never establishes that an old defect is fixed.
    """
    result = {"passed": [], "failed": [], "unknown": [],
              "scope": "bounded confirmed public-input witnesses; not full verification"}
    contract = extract_design_contract(task.prompt)
    inputs = {p.name: p.width for p in contract.ports if p.direction == 'input'}
    outputs = {p.name: p.width for p in contract.ports if p.direction == 'output'}
    executable, widths = _packing_source_widths(source)
    assignments = re.findall(r'\bassign\s+([A-Za-z_]\w*)\s*=\s*([^;]+);', executable)
    # Recognize a complete, deliberately limited module grammar. Merely
    # finding one assign would miss another driver in a gate/instance/slice.
    residue = re.sub(r'\bmodule\s+[A-Za-z_]\w*\s*\([^;]*?\)\s*;', '', executable)
    residue = re.sub(r'\bassign\s+[A-Za-z_]\w*\s*=\s*[^;]+;', '', residue)
    residue = re.sub(r'\b(?:input|output|inout|wire|logic|reg|bit)\b[^;=]*;', '', residue)
    residue = re.sub(r'\bendmodule\b', '', residue)
    supported = not residue.strip() and len(re.findall(r'\bmodule\b', executable)) == 1
    for witness in witnesses:
        identity = witness['id']
        destination, values = witness['destination'], witness['values']
        matches = [rhs for lhs, rhs in assignments if lhs == destination]
        try:
            if (witness.get('disputed') or not supported or destination not in outputs or len(matches) != 1
                    or any(k not in inputs or type(v) is not int or not 0 <= v < 2**inputs[k]
                           for k, v in values.items())):
                raise ValueError('unsupported public relation')
            # No internal aliases/free state may be smuggled through values.
            actual, _ = packed_value(matches[0], {**inputs, **outputs}, values)
            actual &= (1 << outputs[destination]) - 1
            result['passed' if actual == witness['required'] else 'failed'].append(identity)
        except (ValueError, TypeError, KeyError, RecursionError):
            result['unknown'].append(identity)
    return result


def retain_public_witnesses(review: dict, source: str, task, witnesses: list[dict]) -> None:
    """Retain only independently confirmed, revalidated public conflicts."""
    if review.get('status') != 'grounded_model_conflict' or review.get('independent_confirmation') is not True:
        return
    if len(witnesses) >= 16:
        return
    for evidence in review.get('evidence', []):
        if not isinstance(evidence, dict) or not evidence.get('grounded'):
            continue
        checked = validate_candidate_verdict(json.dumps({'accepted': False, 'issues': [evidence],
            'indexed_relations': {evidence.get('destination', '').split('[', 1)[0]: evidence.get('index_relation')}}),
            source, task.prompt)
        if checked['status'] != 'grounded_model_conflict':
            continue
        point = {'destination': evidence['destination'],
                 'values': {name: literal(value) for name, value in evidence['values'].items()},
                 'required': literal(evidence['required'])}
        identity = hashlib.sha256(json.dumps(point, sort_keys=True).encode()).hexdigest()
        if any(w['id'] == identity for w in witnesses):
            continue
        proposed = dict(point, id=identity, origin_sha256=hashlib.sha256(source.encode()).hexdigest(),
                        spec_quote=evidence['spec_quote'])
        # Require replay to reproduce the original failure before retaining it.
        if identity in replay_public_witnesses(source, task, [proposed])['failed']:
            conflicts = [w for w in witnesses if w['destination'] == point['destination']
                         and w['values'] == point['values'] and w['required'] != point['required']]
            if conflicts:
                # Conflicting model-derived expectations are uncertainty, not
                # a reason to prefer either candidate or silently replace an oracle.
                proposed['disputed'] = True
                for witness in conflicts:
                    witness['disputed'] = True
            witnesses.append(proposed)
        if len(witnesses) >= 16:
            break


def review_candidate(*, client, model: str, task, source: str, plan: dict | None,
                     run_dir: Path, timeout_seconds: float, seed: int | None,
                     coverage_scenarios: list[dict] | None = None,
                     sampled_review: dict | None = None) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    if sampled_review is None and timeout_seconds >= 30 and sampled_assignments(source, extract_design_contract(task.prompt)):
        sampled_review = audit_sampled_relations(client=client,model=model,task=task,source=source,
            run_dir=run_dir/'sampled_relations',timeout_seconds=min(60.0,timeout_seconds*0.6),seed=seed)
    if sampled_review and sampled_review.get('status')=='grounded_model_conflict':
        (run_dir/'result.json').write_text(json.dumps(sampled_review,indent=2),encoding='utf-8')
        return sampled_review
    observations = candidate_assignment_observations(source)
    public_input = "PUBLIC SPECIFICATION:\n" + task.prompt + "\nACTUAL RTL:\n" + source
    if coverage_scenarios:
        public_input += ('\nSCENARIO COVERAGE CUES (no prior required targets):\n'
            + json.dumps(coverage_scenarios, ensure_ascii=False)
            + '\nRe-derive behavior from public text and inspect actual RTL. These cues '
              'are not reference answers, internal signal names or semantic proof. '
              'Unsupported temporal checks remain unknown.')
    public_input += "\nIMPLEMENTED ASSIGNMENT OBSERVATIONS (NOT EXPECTED ANSWERS):\n" + json.dumps(observations)
    public_input += '\nLITERAL PUBLIC NUMERIC EXAMPLE SENTENCES (not inferred answers):\n' + json.dumps(
        index_example_context(task.prompt,[a['destination'] for a in observations['assignments']],
            observations['signal_widths']))
    # The previous plan can anchor the reviewer to the same mistaken mapping.
    # Keep it in audit metadata, not in the independent review prompt.
    (run_dir / "request.json").write_text(json.dumps({"public_task": task.to_dict(),
        "source": source, "plan": plan, "assignment_observations": observations,
        "private_assets_supplied": False, "coverage_scenarios": coverage_scenarios or []}, ensure_ascii=False, indent=2), encoding="utf-8")
    attempts = []
    result = {"status": "unknown", "diagnostics": [], "reason": "review budget exhausted"}
    messages = [{"role": "system", "content": REVIEW_SYSTEM + INDEX_RELATION_PROTOCOL + RELATION_SANITY}, {"role": "user", "content": public_input}]
    for attempt_index in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            break
        attempt_dir = run_dir / f"attempt_{attempt_index + 1:02d}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        (attempt_dir / "request.json").write_text(json.dumps({"messages": messages}, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            response = client.generate(model=model, messages=messages, temperature=0.0, top_p=0.01,
                max_tokens=4096, reasoning_effort="none", response_format={"type": "json_object"},
                # First complete verdict gets half the shared budget; preserve
                # time for independent confirmation or one protocol retry.
                timeout_seconds=min(remaining, timeout_seconds / 2) if attempt_index == 0 else remaining,
                seed=seed, stream=True)
            result = (validate_candidate_verdict(response.text, source, task.prompt)
                      if response.finish_reason not in ("timeout", "length") else
                      {"status": "unknown", "diagnostics": [], "reason": "incomplete review"})
            response_data = {"text": response.text, "finish_reason": response.finish_reason,
                             "request_policy": response.request_policy, "usage": response.usage}
            for path in (attempt_dir / "response.json", run_dir / "response.json"):
                path.write_text(json.dumps(response_data, ensure_ascii=False, indent=2), encoding="utf-8")
        except (GenerationTimeoutError, ConnectionError, ValueError, TypeError) as error:
            result = {"status": "unknown", "diagnostics": [], "reason": type(error).__name__}
        (attempt_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        attempts.append({"attempt": attempt_index + 1, "status": result['status'],
                         "reason": result.get('reason'), "invalid_evidence": result.get('evidence', [])})
        # Reserve part of the deadline for independent relation coverage, rather
        # than repeating the same incomplete critique on continuous datapaths.
        if result['status'] != 'unknown' or re.search(r'\bassign\s+', source):
            break
        # Retry evidence construction, not speculative RTL edits. Re-derive from
        # original public text; invalid expected values are not carried forward.
        errors = [item.get('reason', '') for item in result.get('evidence', []) if not item.get('grounded')]
        messages = [{"role": "system", "content": REVIEW_SYSTEM + INDEX_RELATION_PROTOCOL}, {"role": "user", "content": public_input +
            "\nPREVIOUS REVIEW WAS UNUSABLE. Protocol diagnostics only:\n" + json.dumps([result.get('reason')] + errors) +
            "\nRecheck actual destination/source mappings against original PUBLIC examples independently. "
            "Return only one or two real differing-value defects with whole-signal numeric inputs. "
            "Do not repeat correct statements as errors or copy any rejected expected value."}]
    if result['status'] == 'grounded_model_conflict':
        remaining = deadline - time.monotonic()
        result = (confirm_public_conflicts(client=client, model=model, task=task, source=source,
            result=result, timeout_seconds=remaining, seed=seed, run_dir=run_dir) if remaining > 1 else
            dict(result, status='unknown', diagnostics=[], evidence=[],
                 independent_confirmation=False, reason='no independent confirmation budget'))
    # A complete clean verdict is still advisory, but not a reason to stack
    # another model review. Relation derivation is a recovery for UNKNOWN only.
    if result['status'] == 'unknown' and 'independent_confirmation' not in result:
        remaining=deadline-time.monotonic()
        if remaining>5:
            coverage=audit_output_relations(client=client,model=model,task=task,source=source,
                run_dir=run_dir/'relation_coverage',timeout_seconds=remaining/2,seed=seed)
            remaining=deadline-time.monotonic()
            if coverage['status']=='grounded_model_conflict' and remaining>1:
                result=confirm_public_conflicts(client=client,model=model,task=task,source=source,
                    result=coverage,timeout_seconds=remaining,seed=seed,run_dir=run_dir/'relation_coverage')
            else:
                result['relation_coverage']=coverage
    result['attempts'] = attempts
    if sampled_review is not None:result['sampled_relation_coverage']=sampled_review
    (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
