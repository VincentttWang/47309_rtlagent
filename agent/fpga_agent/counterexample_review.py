"""Fallible independent review of an EXECUTED public-test failure, not an oracle.

No RTL, accepted plan, private tests or previous review is supplied to reviewers.
Agreement authorizes a repair attempt on this witness only, never a pass verdict.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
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
        if re.search('[xXzZ]', observed[2]):
            return None
        actual_base = 16 if 'actual=%h' in test_source else 10
        try:
            if (payload['test_expected'] != str(int(observed[1]))
                    or payload['actual'] != str(int(observed[2], actual_base))):
                return None
        except ValueError:
            return None
    if payload["verdict"] == "rtl_defect":
        if (norm(payload["expected"]) != norm(payload["test_expected"])
                or norm(payload["actual"]) == norm(payload["expected"])
                or any(re.search(r"\b(?:unknown|unspecified|[xz])\b", payload[k], re.I)
                       for k in ("expected", "actual"))):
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
    for index in range(2):
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining <= 2:
            break
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content":
            "PUBLIC SPECIFICATION:\n" + task.prompt + "\nPUBLIC TEST SOURCE:\n" + test_source
            + "\nEXECUTED DIAGNOSTICS:\n" + json.dumps(failure.get("diagnostics", []))}]
        try:
            response = client.generate(model=model, messages=messages, temperature=0.0,
                top_p=0.01, max_tokens=2048, reasoning_effort="none",
                response_format={"type": "json_object"}, stream=True,
                timeout_seconds=remaining / (2-index), seed=None if seed is None else seed+index*104729)
            (run_dir / f"review_{index+1}.json").write_text(json.dumps({
                "text": response.text, "finish_reason": response.finish_reason}), encoding="utf-8")
            checked = None if response.finish_reason in ("timeout", "length") else _validate(
                json.loads(response.text), task.prompt, test_source, failure.get("diagnostics", []))
        except (TimeoutError, ValueError, OSError) as error:
            checked = None
            result["reason"] = type(error).__name__
        result["reviews"].append(checked)
        if checked is None:
            result.setdefault('reason', 'review_representation_or_executed_evidence_invalid')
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
