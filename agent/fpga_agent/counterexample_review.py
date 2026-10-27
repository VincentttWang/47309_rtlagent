"""Fallible independent review of an EXECUTED public-test failure, not an oracle.

No RTL, accepted plan, private tests or previous review is supplied to reviewers.
Agreement authorizes a repair attempt on this witness only, never a pass verdict.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import copy
from pathlib import Path

from fpga_agent.behavior_coverage import canonical_public_quote
from fpga_agent.trace import record
from fpga_agent.semantic_contract import MODULE_SCOPE_GUIDANCE


SYSTEM = """Independently check ONE executed public self-test failure against the
original public specification. The test and its expected values may be WRONG.
Derive the expected behavior from the specification, not from the assertion.
Check stimulus history, initialization assumptions, controls, clock edge,
pre/post-edge sampling, nonblocking-assignment settling and check phase.
Unspecified initialization, race conditions or missing history mean unknown.
For vectors, numeric assignment of 1 means the integer value 1, not all bits
set. Replication requires explicit per-bit/all-bits evidence. Respect sized
literals, whole-vector values and the current public width independently.
An observed X/Z is not itself an unknown public requirement. If the public
specification explicitly establishes a known value at that phase, an actually
observed X/Z may be an RTL defect. Otherwise do not invent initialization.
If PUBLIC AXIS INTERPRETATION is supplied, its mapping is a PROPOSAL, not evidence
of the bit numbering convention. Independently establish the mapping from public
text before judging the failed cell. A width-only port plus ordinal labels is
not automatically an explicit packed range. If the mapping is not uniquely
established, return unknown rather than accepting the driver convention.
Return JSON with verdict: rtl_defect, test_defect, or unknown; spec_quote (exact
public text), test_quote (exact contiguous stimulus/check code), failure_quote
(exact executed diagnostic), stimulus (concrete ordered input/history),
check_phase, expected (public-spec value at that phase), test_expected,
actual (observed value), assumptions (list), explanation. Use short strings.
For check_phase quote the actual event/delay/check fragment from the test,
not a paraphrased phase label; explain its sampling semantics in explanation.
rtl_defect requires expected == test_expected != actual with NO unsupported
assumptions and a well-defined sampling phase. test_defect requires a concrete
wrong expected value or timing/initialization error in the test. Otherwise unknown.
stimulus may be a string or an ordered list of nonempty strings. Values may
use decimal or explicit binary/hex/SystemVerilog literal notation.
Return no RTL, replacement test, answer lookup or general checklist.""" + MODULE_SCOPE_GUIDANCE

BOUND_SYSTEM = """Derive ONE public output value independently from the PUBLIC
SPECIFICATION and FRAMEWORK-BOUND INPUT HISTORY. No RTL or previous expected
answer is supplied. The framework, not you, owns input order and sampling.
The question's query identifies the EXACT output and final sampling point to
evaluate. Its inputs are concrete values, not examples to choose among. Derive
the required value; the observed DUT value is intentionally hidden and is NOT
a missing premise. A combinational query needs only the final input assignment;
sequential queries require the ordered history and public initialization rules.
phase=settled drives inputs then samples without a clock edge. phase=edge
samples after the LAST of cycles active edges with NBA settled. Initial state
is unknown unless the public specification establishes it through this history.
Return JSON {"status":"determined|unknown",
"expected":0,"evidence_ids":["supporting public span id"],
"unresolved":[],"explanation":"why this value holds at this point"}.
For expected prefer {"encoding":"whole_value","value":integer} for the numeric
value of the COMPLETE output, or {"encoding":"bit_fill","value":0|1} for an
explicit same-bit assignment to EVERY output bit. The framework expands bit_fill
at the current width; do not calculate the mask yourself. Other derived answers
may use an unsigned integer or explicit sized literal fitting output width.
Whole-vector numeric 1 is distinct from replicating a one-bit value to every
bit. Only explicit per-bit/all-bits wording or replication syntax establishes
replication; a bank of flip-flops alone does not. Use current reset/load values,
not conventional family defaults. Do not fill unspecified history or priority.
Unknown mapping, initialization, timing or unsupported premises mean unknown;
list ONLY unresolved premises in unresolved, not already-established public facts.
Select supporting evidence_ids from evidence_spans in the question. Their exact
public text is attached by the framework; do not rewrite it. They must actually
justify the expected value, including every required premise. A span identifier
establishes provenance only; it is not semantic corroboration by itself.
The framework binds the answer to this one question; do not copy hashes or IDs.
Do not copy code, diagnostics, expected answers or sampling fragments. Never
infer a bit numbering convention from a proposed mapping; establish it from
public evidence or return unknown. No replacement RTL or testbench.""" + MODULE_SCOPE_GUIDANCE


def public_evidence_spans(prompt):
    """Source-bound excerpts, with no candidate/test expectations or model summary."""
    pieces = re.split(r'(?<=[.!?])\s+|\n\s*\n', prompt)
    return [{'id': hashlib.sha256(text.encode()).hexdigest()[:16], 'text': text}
            for text in dict.fromkeys(part.strip() for part in pieces if part.strip())]


def _has_replication_evidence(quotes, width=None):
    """Check if quoted specification excerpts explicitly justify per-bit replication."""
    if isinstance(quotes, str):
        quotes = [quotes]
    pattern = re.compile(
        r'\b(?:each\s+bit|every\s+bit|all\s+bits?|all\s+ones?|all\s+1\'?s|fill\w*|replicat\w*|bitwise|per[\s-]bit)\b|\{',
        re.IGNORECASE
    )
    for q in quotes:
        if not q:
            continue
        if pattern.search(q):
            return True
        if width and width > 1:
            all_ones = (1 << width) - 1
            hex_val = f'{all_ones:x}'
            bin_val = '1' * width
            dec_val = str(all_ones)
            lit_pattern = re.compile(
                rf"(?:\b{width}'[hH]{hex_val}\b|\b0[xX]{hex_val}\b|\b{width}'[bB]{bin_val}\b|\b{dec_val}\b)",
                re.IGNORECASE
            )
            if lit_pattern.search(q):
                return True
    return False


def _validate_bound(payload, packet, prompt, diagnostics=None):
    def reject(reason):
        if diagnostics is not None:
            diagnostics.append(reason)
        return None
    if isinstance(payload, dict) and (payload.get('status') == 'unknown' or payload.get('unresolved')):
        return reject('public_preconditions_unresolved')
    if (not isinstance(payload,dict) or payload.get('witness_id',packet['witness_id'])!=packet['witness_id']
            or payload.get('status')!='determined' or payload.get('unresolved',[])!=[]
            or payload.get('assumptions') not in (None,[])
            or not isinstance(payload.get('explanation'),str) or not payload['explanation'].strip()):
        return reject('invalid_bound_answer_schema')
    if 'evidence_ids' in payload:
        spans = {row['id']: row['text'] for row in public_evidence_spans(prompt)}
        ids = payload['evidence_ids']
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 8
                or any(not isinstance(i, str) or i not in spans for i in ids)
                or len(set(ids)) != len(ids)):
            return reject('evidence_ids_not_bound_to_public_source')
        quotes = [spans[i] for i in ids]
        quote = quotes[0]
    else:
        quote=canonical_public_quote(payload.get('spec_quote'),prompt)
        if quote is None:return reject('quote_not_bound_to_public_source')
        quotes = [quote]
    from fpga_agent.test_scenarios import bit_pattern,decode_value_representation
    raw=payload.get('expected')
    if type(raw) is int and raw<0:return reject('expected_value_out_of_range')
    canonical=_scalar_key(raw) if isinstance(raw,str) else None
    if canonical is not None and canonical.isdigit():raw=int(canonical)
    expected=(decode_value_representation(raw,packet['width']) if isinstance(raw,dict)
              else bit_pattern(raw,packet['width']))
    if expected is None:return reject('expected_value_invalid')
    from fpga_agent.public_numeric_evidence import priority_witness_expected
    constrained=priority_witness_expected(prompt,packet)
    if constrained is not None and expected!=constrained:
        return reject('expected_value_contradicts_discriminating_public_example')
    actual=packet['actual'];test_expected=packet['test_expected']
    width=packet.get('width', 1)
    if width > 1 and (test_expected == 1 or actual == 1) and expected == ((1 << width) - 1):
        if not _has_replication_evidence(quotes, width):
            expected = 1
            raw = {'encoding': 'whole_value', 'value': 1} if isinstance(raw, dict) else 1
    if expected==test_expected and actual!=expected:verdict='rtl_defect'
    elif expected!=test_expected:verdict='test_defect'
    else:return reject('no_executed_difference_at_this_point')
    # Downstream retention uses framework-owned identity/observation fields.
    return dict(verdict=verdict,spec_quote=quote,spec_quotes=quotes,expected=str(expected),
        test_expected=str(test_expected),actual=str(actual),assumptions=[],
        failure_quote=packet['failure_quote'],check_phase=json.dumps(packet['history'][-1],sort_keys=True),
        test_quote='framework_bound_witness:'+packet['witness_id'],
        stimulus=json.dumps(packet['history'],sort_keys=True),explanation=payload['explanation'],
        witness_id=packet['witness_id'],binding_source='exact_framework_history_and_executed_log',
        value_representation=raw if isinstance(raw,dict) else {'encoding':'legacy_bit_pattern','value':raw})


class CounterexampleReviewBudget:
    """One controller-local ledger across primary, recovered and extra suites.

    Transport/deadline failures may get one retry, within the ORIGINAL allowance.
    Invalid/disputed interpretations do not become valid by repeatedly voting.
    Keys include the public specification, DUT, immutable test and observed failure.
    No result is reusable for a changed witness, even if the port names match.
    """

    def __init__(self):
        self.entries = {}

    def review(self, provider, evidence, test_source, prompt, run_dir, allowance):
        failure = evidence.get('failure') or {}
        basis = [prompt, evidence.get('candidate_sha256'),
                 hashlib.sha256(test_source.encode()).hexdigest(), evidence.get('test_sha256'), failure.get('category'),
                 [re.sub(r'\s+', ' ', d).strip() for d in failure.get('diagnostics', [])],
                 evidence.get('public_mapping_context')]
        key = hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()
        entry = self.entries.setdefault(key, dict(attempts=0, elapsed=0.0,
            limit=min(60.0, max(0.0, allowance)), result=None))
        previous = entry['result']
        transient = previous and previous.get('retryable', any(
            word in str(previous.get('reason', '')) for word in ('Timeout', 'Connection', 'OSError', 'URLError')))
        remaining = min(max(0.0, allowance), entry['limit'] - entry['elapsed'])
        if previous and (previous.get('status') != 'unknown' or not transient
                         or entry['attempts'] >= 2 or remaining < 20):
            result = copy.deepcopy(previous)
            result['retry_policy'] = dict(key=key, action='reuse_no_new_call',
                attempts=entry['attempts'], remaining_seconds=max(0.0, remaining),
                reason='resolved_nontransient_or_shared_budget_exhausted')
        elif remaining < 20:
            result = dict(status='unknown', reason='insufficient_shared_review_budget',
                          diagnostics=[], retry_policy=dict(key=key, action='not_run'))
        else:
            started = time.monotonic()
            entry['attempts'] += 1
            try:
                result = provider(evidence, test_source, run_dir, remaining)
            except (TimeoutError, ValueError, OSError, RuntimeError) as error:
                result = dict(status='unknown', diagnostics=[], **_review_error(error))
            if not isinstance(result, dict):
                result = dict(status='unknown', reason='invalid_review_result', diagnostics=[])
            entry['elapsed'] += time.monotonic() - started
            result = copy.deepcopy(result)
            result['retry_policy'] = dict(key=key, action='retry_transient' if previous else 'initial',
                attempts=entry['attempts'], elapsed_seconds=entry['elapsed'],
                limit_seconds=entry['limit'], allowance_seconds=remaining)
            entry['result'] = copy.deepcopy(result)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / 'managed_result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result


def _review_error(error):
    """The client wraps HTTP/connection errors in RuntimeError; inspect cause.

    Authentication, malformed responses and representation errors are not a
    reason to resubmit unchanged evidence. Never turn backend errors into a
    design defect or let an advisory review discard the deliverable candidate.
    """
    cause = error.__cause__ or error
    code = getattr(cause, 'code', None)
    retryable = (code in {408,429,500,502,503,504} if code is not None
                 else isinstance(cause, (TimeoutError, ConnectionError, OSError)))
    return dict(reason=type(error).__name__, retryable=retryable,
                transport_error=type(cause).__name__, http_status=code)


def _scalar_key(text):
    """Canonicalize explicit literal spelling only, never compute an equation."""
    text = text.strip()
    literal = re.fullmatch(r"(\d+)'([bBdDhH])([0-9a-fA-F_]+)", text)
    if literal:
        try:
            number = int(literal[3].replace('_', ''), {'b': 2, 'd': 10, 'h': 16}[literal[2].lower()])
            if 0 < int(literal[1]) <= 4096 and number.bit_length() <= int(literal[1]):
                return str(number)
        except ValueError:
            pass
        return text
    if re.fullmatch(r'-?\d+|0[xX][0-9a-fA-F]+|0[bB][01]+', text):
        return str(int(text, 0 if text.lower().startswith(('0x', '0b')) else 10))
    return text


def _validate(payload, prompt, test_source, diagnostics):
    if not isinstance(payload, dict) or payload.get("verdict") not in ("rtl_defect", "test_defect"):
        return None
    payload = dict(payload)
    history = payload.get('stimulus')
    if isinstance(history, list) and history and all(isinstance(s, str) and s.strip() for s in history):
        payload['stimulus'] = '\n'.join(history)
    fields = ("spec_quote", "test_quote", "failure_quote", "stimulus", "check_phase",
              "expected", "test_expected", "actual", "explanation")
    if any(not isinstance(payload.get(k), str) or not payload[k].strip() for k in fields):
        return None
    if not canonical_public_quote(payload["spec_quote"], prompt):
        return None
    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    if (len(payload["test_quote"].strip()) < 8
            or norm(payload["test_quote"]) not in norm(test_source)
            or len(payload["check_phase"].strip()) < 4
            or norm(payload["check_phase"]) not in norm(test_source)
            or norm(payload["failure_quote"]) not in norm("\n".join(diagnostics))):
        return None
    if payload.get("assumptions") != []:
        return None
    for field in ('expected', 'test_expected', 'actual'):
        payload[field] = _scalar_key(payload[field])
    # Bind value claims to the executed driver diagnostic, not just its quote.
    observed = re.search(r'\bexpected=(\d+)\s+actual=([0-9a-fA-FxXzZ]+)\b', payload['failure_quote'])
    if observed:
        actual_base = 16 if 'actual=%h' in test_source else 10
        try:
            if re.search('[xXzZ]', observed[2]):
                actual = observed[2].lower()
                if payload['actual'].lower() != actual:
                    return None
            else:
                actual = str(int(observed[2], actual_base))
            if (payload['test_expected'] != str(int(observed[1])) or payload['actual'].lower() != actual):
                return None
        except ValueError:
            return None
    if payload["verdict"] == "rtl_defect":
        if (norm(payload["expected"]) != norm(payload["test_expected"])
                or norm(payload["actual"]) == norm(payload["expected"])
                or any(re.search(r"\b(?:unknown|unspecified|[xz])\b", payload[k], re.I)
                       for k in ("expected",))):
            return None
    return payload


def review_counterexample(*, client, model, task, evidence, test_source, run_dir,
                          timeout_seconds, seed=None):
    run_dir.mkdir(parents=True, exist_ok=True)
    result = {"status": "unknown", "diagnostics": [], "reviews": [],
              "scope": "model_corroborated_public_witness_only_not_proof"}
    failure = evidence.get("failure") or {}
    if (failure.get("category") != "functional_mismatch"
            or hashlib.sha256(test_source.encode()).hexdigest() != evidence.get("test_sha256")):
        return dict(result, reason="missing_or_stale_executed_evidence")
    started = time.monotonic()
    from fpga_agent.verification_evidence import executed_scenario_witness
    packet = executed_scenario_witness(evidence,test_source,task)
    if packet:
        (run_dir/'bound_witness.json').write_text(json.dumps(packet,indent=2),encoding='utf-8')
        from fpga_agent.public_numeric_evidence import priority_witness_expected
        numeric_expected=priority_witness_expected(task.prompt,packet)
        if numeric_expected is not None:
            # An executed, framework-bound combinational witness plus a
            # discriminating public numeric example is stronger than another
            # model vote. This authorizes only the witnessed repair, not a pass.
            if numeric_expected==packet['test_expected'] and numeric_expected!=packet['actual']:
                verdict='rtl_defect'
            elif numeric_expected!=packet['test_expected']:
                verdict='test_defect'
            else:verdict='unknown'
            result.update(status=verdict,reason='literal_numeric_witness',scope='executed_literal_numeric_witness_only_not_whole_spec_proof',
                executed_witness=dict(test_sha256=packet['test_sha256'],
                    candidate_sha256=packet['candidate_sha256'],
                    point=f"{packet['trace']}:{packet['step']}:{packet['output']}",
                    expected=numeric_expected,test_expected=packet['test_expected'],actual=packet['actual']),
                diagnostics=[json.dumps(dict(witness_id=packet['witness_id'],output=packet['output'],
                    expected=numeric_expected,test_expected=packet['test_expected'],actual=packet['actual'],
                    evidence_source='discriminating_public_input_output_example',whole_spec_proven=False))])
            (run_dir/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            record('public_counterexample_review',status=verdict,
                candidate_sha256=evidence.get('candidate_sha256'),test_sha256=evidence.get('test_sha256'),
                artifact=str(run_dir/'result.json'))
            return result
    for index in range(2):
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining <= 2:
            break
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content":
            "PUBLIC SPECIFICATION:\n" + task.prompt + "\nPUBLIC TEST SOURCE:\n" + test_source
            + "\nEXECUTED DIAGNOSTICS:\n" + json.dumps(failure.get("diagnostics", []))
            + ("\nPUBLIC AXIS INTERPRETATION (UNCONFIRMED UNLESS EXPLICIT):\n"
               + json.dumps(evidence['public_mapping_context']) if evidence.get('public_mapping_context') else '')}]
        if packet:
            question={k:packet[k] for k in ('witness_id','output','width','history','clock_ports','clock_edge','phase_semantics')}
            question['query']=dict(output=packet['output'],width=packet['width'],
                history_index=len(packet['history'])-1,**packet['history'][-1],
                instruction='Derive the required output at THIS final sample from the public specification. '
                            'Earlier entries are ordered history, not alternative queries. '
                            'No observed DUT value is needed to determine the specification value.')
            question['evidence_spans'] = public_evidence_spans(task.prompt)
            from fpga_agent.public_numeric_evidence import literal_numeric_facts
            question['literal_numeric_constraints']=literal_numeric_facts(task.prompt)
            messages=[{'role':'system','content':BOUND_SYSTEM},{'role':'user','content':
                'PUBLIC SPECIFICATION:\n'+task.prompt+'\nFRAMEWORK-BOUND INPUT HISTORY:\n'+json.dumps(question)
                + ('\nUNCONFIRMED AXIS INTERPRETATION:\n'+json.dumps(evidence['public_mapping_context'])
                   if evidence.get('public_mapping_context') else '')}]
        try:
            response = client.generate(model=model, messages=messages, temperature=0.0,
                top_p=0.01, max_tokens=2048, reasoning_effort="none",
                response_format={"type": "json_object"}, stream=True,
                timeout_seconds=min(remaining, max(remaining / (2-index), 60.0)), seed=None if seed is None else seed+index*104729)
            (run_dir / f"review_{index+1}.json").write_text(json.dumps({
                "text": response.text, "finish_reason": response.finish_reason}), encoding="utf-8")
            if response.finish_reason in ('timeout', 'length'):
                result.update(reason='review_response_'+response.finish_reason,
                              retryable=response.finish_reason=='timeout')
            checked = None
            if response.finish_reason not in ('timeout','length'):
                payload=json.loads(response.text)
                checked = (_validate_bound(payload,packet,task.prompt,
                    result.setdefault('validation_rejections', [])) if packet else
                    _validate(payload,task.prompt,test_source,failure.get('diagnostics',[])))
                # Strict compatibility for previously saved reviewer fixtures;
                # copied text still has to bind to THIS executed point.
                if (packet and checked is None and isinstance(payload,dict) and 'witness_id' not in payload
                        and 'expected_value_contradicts_discriminating_public_example' not in result.get('validation_rejections',[])):
                    legacy=_validate(payload,task.prompt,test_source,failure.get('diagnostics',[]))
                    if legacy and legacy['failure_quote']==packet['failure_quote']:checked=legacy
        except (TimeoutError, ValueError, OSError, RuntimeError) as error:
            checked = None
            result.update(_review_error(error))
        result["reviews"].append(checked)
        if checked is None:
            rejections = result.get('validation_rejections', [])
            result.setdefault('reason', rejections[-1] if rejections else
                              'review_representation_or_executed_evidence_invalid')
            break
    if len(result["reviews"]) == 2 and all(result["reviews"]):
        first, second = result["reviews"]
        # Different phases/witnesses are not interchangeable evidence.
        keys = ("verdict", "failure_quote", "test_quote", "check_phase",
                "expected", "test_expected", "actual")
        norm = lambda s: re.sub(r"\s+", " ", s).strip()
        if all(norm(first[k]) == norm(second[k]) for k in keys):
            result.update(status=first["verdict"], diagnostics=[
                "Fallible independent public-counterexample agreement (not official proof): "
                + json.dumps(first, ensure_ascii=False)])
    (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    record("public_counterexample_review", status=result["status"],
           candidate_sha256=evidence.get("candidate_sha256"), test_sha256=evidence.get("test_sha256"),
           artifact=str(run_dir / "result.json"))
    return result
