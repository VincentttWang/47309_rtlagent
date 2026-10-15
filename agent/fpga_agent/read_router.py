"""Evidence-grounded model routing, not a solution or semantic correctness gate."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fpga_agent.trace import record
from fpga_agent.behavior_coverage import coverage_from_reading


ROUTER_PROMPT = """Read the public RTL specification before selecting an execution path.
Return JSON only: {"route":"direct|general_plan|state_card",
"behavior":"combinational|sequential|mixed|uncertain",
"outputs":[{"name":"exact output port", "timing":"current_inputs|stored|state_based|uncertain",
"quote":"exact nonempty excerpt from the public specification",
"explanation":"why that excerpt supports this interpretation"}],
"uncertainties":["unresolved issue"], "reason":"why this route is appropriate"}.
Cover every output exactly once. A table may describe Boolean values, sampled
waveforms or transitions; its presence alone does not imply storage or an FSM.
Infer behavior from the whole specification, not a task name or familiar label.
Use direct for straightforward behavior that needs no standalone plan; this can
include a simple register. Use general_plan for interacting conditions, timing,
index/width relationships, mixed behavior, or unresolved ambiguity. Use state_card
only for a controller naturally described by states and transitions, without
auxiliary counters or a datapath. Do not write RTL, equations, state transitions,
expected answers, or testbenches. Do not invent clocks, resets or initialization.
Python port facts identify the interface; Python classification is only a hint
and may be corrected when your interpretation is supported by the public text.
Quotes establish provenance, not proof that your interpretation is correct.
Also return optional "requirements": up to eight short entries
{"kind":"state_update|hold|reset|output_relation|priority|boundary|handshake",
"outputs":["affected public output"], "timing":"combinational|clocked|asynchronous|uncertain",
"quote":"short exact public excerpt"}. Include distinct interacting behaviors
when present, not just one task label. Do not invent internal signal names,
equations, expected values or priorities. Complete routing fields first; keep
requirements short enough to finish within the same response budget.
"""


def validate_reading(value, prompt, contract):
    errors = []
    if not isinstance(value, dict):
        return ["reading must be an object"]
    if value.get("route") not in {"direct", "general_plan", "state_card"}:
        errors.append("unsupported route")
    if value.get("behavior") not in {"combinational", "sequential", "mixed", "uncertain"}:
        errors.append("unsupported behavior")
    if not isinstance(value.get("reason"), str) or not value["reason"].strip():
        errors.append("missing route explanation")
    uncertainties = value.get("uncertainties")
    if not isinstance(uncertainties, list) or any(not isinstance(x, str) or not x.strip() for x in uncertainties):
        errors.append("uncertainties must be a list of nonempty strings")
    expected = {p.name for p in contract.ports if p.direction == "output"}
    if not expected:
        errors.append("public output interface could not be verified")
    rows = value.get("outputs")
    if not isinstance(rows, list):
        return errors + ["missing output readings"]
    seen = []
    for row in rows:
        if not isinstance(row, dict):
            errors.append("output reading must be an object")
            continue
        seen.append(row.get("name"))
        quote = row.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in prompt:
            errors.append("output evidence is not an exact public quote")
        if row.get("timing") not in {"current_inputs", "stored", "state_based", "uncertain"}:
            errors.append("unsupported output timing")
        if not isinstance(row.get("explanation"), str) or not row["explanation"].strip():
            errors.append("missing output interpretation")
    if len(seen) != len(expected) or set(x for x in seen if isinstance(x, str)) != expected:
        errors.append("each public output must occur exactly once")
    return errors


def apply_reading(decision, reading, *, card_supported):
    """Validated interpretation can override either direction of script scoring."""
    route = reading["route"]
    reasons = []
    uncertain = bool(reading["uncertainties"] or reading["behavior"] == "uncertain"
                     or any(r["timing"] == "uncertain" for r in reading["outputs"]))
    inconsistent = (reading["behavior"] == "combinational"
                    and any(r["timing"] in {"stored", "state_based"} for r in reading["outputs"]))
    if uncertain or inconsistent:
        route = "general_plan"
        reasons.append("unresolved or inconsistent interpretation requires a general plan, not a specialized template")
    if route == "state_card" and reading["behavior"] == "combinational":
        route = "general_plan"
        reasons.append("state-card selection contradicts the model's combinational interpretation")
    if route == "state_card" and not card_supported:
        route = "general_plan"
        reasons.append("state-card schema cannot safely represent this controller; use the general schema")
    enabled = route != "direct"
    # Preserve factual complexity rather than manufacture a higher effort score.
    updated = replace(decision, enabled=enabled, tier="complex" if enabled else "simple",
                      reasons=decision.reasons + ("model reading: " + reading["reason"],) + tuple(reasons))
    return updated, route, reasons


def route_public_reading(*, prompt, contract, decision, card_supported, client,
                         config, run_dir: Path, timeout_seconds):
    # A failed retry must not inherit coverage from an earlier reading.
    (run_dir / "reading_coverage.json").unlink(missing_ok=True)
    metadata = {"script_decision": decision.to_dict(), "status": "unavailable",
                "selected_route": "script", "semantic_correctness": "not_proven"}
    if timeout_seconds <= 0:
        metadata["error"] = "no routing budget remains"
    else:
        try:
            response = client.generate(
                model=config.model,
                messages=[{"role": "system", "content": ROUTER_PROMPT},
                          {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + prompt
                           + "\nINTERFACE FACTS:\n" + json.dumps([{"name": p.name, "direction": p.direction,
                               "width": p.width if p.width_known else None,
                               "packed_range": p.packed_range, "signed": p.signed}
                               for p in contract.ports])
                           + "\nPROVISIONAL SCRIPT HINTS:\n" + json.dumps(decision.to_dict())}],
                temperature=0.0, top_p=1.0, max_tokens=2048, seed=config.seed,
                reasoning_effort="none", response_format={"type": "json_object"},
                timeout_seconds=timeout_seconds,
            )
            (run_dir / "reading_response.txt").write_text(response.text, encoding="utf-8")
            metadata.update(model=response.model, elapsed_seconds=response.elapsed_seconds,
                            usage=response.usage, finish_reason=response.finish_reason,
                            request_policy=response.request_policy)
            reading = json.loads(response.text)
            errors = validate_reading(reading, prompt, contract)
            if response.finish_reason == "length":
                errors.append("truncated reading")
            metadata.update(reading=reading, validation_errors=errors)
            if not errors:
                coverage = coverage_from_reading(reading, prompt, {p.name for p in contract.ports if p.direction == "output"})
                (run_dir / "reading_coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
                # Invalid optional rows cannot poison established routing or be
                # forwarded as if they were grounded interpretation.
                reading = dict(reading, requirements=coverage["requirements"])
                metadata["coverage_status"] = coverage["status"]
                decision, route, adjustments = apply_reading(decision, reading, card_supported=card_supported)
                metadata.update(status="selected", selected_route=route,
                                adjustments=adjustments, final_decision=decision.to_dict())
                context = ("MODEL PUBLIC READING (provisional; independently check against the full specification):\n"
                           + json.dumps(reading, ensure_ascii=False)
                           + "\nScript classifications are routing hints, not authoritative behavior requirements.")
                (run_dir / "reading.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                record("public_reading", rc=0, **metadata)
                return decision, route, context
            metadata["status"] = "invalid"
        except Exception as error:
            metadata.update(error_type=type(error).__name__, error=str(error))
    # Transport/schema failure is not evidence of behavioral ambiguity. Preserve
    # the old route explicitly, without claiming the model agreed with it.
    (run_dir / "reading.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    record("public_reading", rc=1, **metadata)
    return decision, "script", ""
