"""Evidence-grounded model routing, not a solution or semantic correctness gate."""
from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path

from fpga_agent.trace import record
from fpga_agent.behavior_coverage import coverage_from_reading, canonical_public_quote


ROUTER_PROMPT = """Read the public RTL specification before selecting an execution path.
Return JSON only: {"route":"direct|general_plan|state_card",
"behavior":"combinational|sequential|mixed|uncertain",
"outputs":[{"name":"exact output port", "timing":"current_inputs|stored|state_based|uncertain",
"quote":"exact nonempty excerpt from the public specification",
"explanation":"why that excerpt supports this interpretation"}],
"uncertainties":["unresolved issue"], "reason":"why this route is appropriate"}.
Cover every output exactly once. Put multiple clauses for that output in an
optional behaviors list: [{"timing":"stored", "quote":"exact public clause",
"explanation":"interpretation"}]. Multiple reset/update/hold requirements for
the same output are normal, not duplicate ports. Do not drop any such clause.
A table may describe Boolean values, sampled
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


def normalize_reading_outputs(value):
    """Group same-name rows without choosing, rewriting or discarding behavior."""
    if not isinstance(value, dict) or not isinstance(value.get("outputs"), list):
        return value, []
    groups, rows, notes = {}, [], []
    for row in value["outputs"]:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            rows.append(row)
            continue
        name = row["name"]
        if name not in groups:
            groups[name] = dict(row)
            rows.append(groups[name])
        else:
            target = groups[name]
            if "behaviors" not in target:
                target["behaviors"] = [{k: v for k, v in target.items() if k != "name"}]
            extra = row.get("behaviors", [{k: v for k, v in row.items() if k != "name"}])
            # Invalid nested shapes remain invalid, never silently discarded.
            if isinstance(target["behaviors"], list) and isinstance(extra, list):
                target["behaviors"].extend(extra)
            else:
                target["behaviors"] = None
            notes.append("grouped repeated output " + name + "; all interpretations retained")
    return dict(value, outputs=rows), notes


def output_behaviors(row):
    return row.get("behaviors", [row])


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
        behaviors = output_behaviors(row)
        if not isinstance(behaviors, list) or not behaviors or len(behaviors) > 8:
            errors.append("output behaviors must contain one to eight interpretations")
            continue
        # If both a legacy summary and nested behaviors are present, validate
        # both: adding a list must not hide an invalid quote or timing claim.
        checked = behaviors + ([row] if "behaviors" in row and "quote" in row else [])
        for behavior in checked:
            if not isinstance(behavior, dict):
                errors.append("output behavior must be an object")
                continue
            if canonical_public_quote(behavior.get("quote"), prompt) is None:
                errors.append("output evidence is not an exact public quote")
            if behavior.get("timing") not in {"current_inputs", "stored", "state_based", "uncertain"}:
                errors.append("unsupported output timing")
            if not isinstance(behavior.get("explanation"), str) or not behavior["explanation"].strip():
                errors.append("missing output interpretation")
    if len(seen) != len(expected) or set(x for x in seen if isinstance(x, str)) != expected:
        errors.append("each public output must occur exactly once")
    return errors


def apply_reading(decision, reading, *, card_supported):
    """Validated interpretation can override either direction of script scoring."""
    route = reading["route"]
    reasons = []
    uncertain = bool(reading["uncertainties"] or reading["behavior"] == "uncertain"
                     or any(b["timing"] == "uncertain" for r in reading["outputs"] for b in output_behaviors(r)))
    inconsistent = (reading["behavior"] == "combinational"
                    and any(b["timing"] in {"stored", "state_based"} for r in reading["outputs"] for b in output_behaviors(r)))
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
    started = time.monotonic()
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
            try:
                reading, normalizations = normalize_reading_outputs(json.loads(response.text))
                metadata["normalizations"] = normalizations
                errors = validate_reading(reading, prompt, contract)
            except (ValueError, TypeError):
                reading, errors = None, ["reading must be one complete valid JSON object"]
            if response.finish_reason == "length":
                errors.append("truncated reading")
            metadata.update(reading=reading, validation_errors=errors)
            metadata["attempts"] = [{"validation_errors": errors, "finish_reason": response.finish_reason}]
            remaining = timeout_seconds - (time.monotonic() - started)
            # Repair the reading's own representation, not a circuit or a plan.
            # Missing/conflicting public interface facts cannot be repaired by
            # silently changing port directions; retain that uncertainty.
            if (errors and remaining > 5
                    and "public output interface could not be verified" not in errors):
                corrected = client.generate(
                    model=config.model,
                    messages=[{"role": "system", "content": ROUTER_PROMPT},
                              {"role": "user", "content": "PUBLIC SPECIFICATION:\n" + prompt
                               + "\nPUBLIC OUTPUT NAMES:\n" + json.dumps([p.name for p in contract.ports if p.direction == "output"])
                               + "\nPREVIOUS READING:\n" + response.text
                               + "\nREADING FORMAT/EVIDENCE ERRORS:\n" + json.dumps(errors)
                               + "\nFix only the reading schema and quotations. Preserve interpretations supported by the public text. "
                                 "Use actual public excerpts; do not invent interface facts or silently resolve ambiguity. "
                                 "If interpretation is unsupported, record uncertainty rather than force a route."}],
                    temperature=0.0, top_p=1.0, max_tokens=2048, seed=config.seed,
                    reasoning_effort="none", response_format={"type": "json_object"},
                    timeout_seconds=remaining,
                )
                (run_dir / "reading_repair_response.txt").write_text(corrected.text, encoding="utf-8")
                reading, normalizations = normalize_reading_outputs(json.loads(corrected.text))
                metadata["normalizations"] = normalizations
                errors = validate_reading(reading, prompt, contract)
                if corrected.finish_reason == "length": errors.append("truncated reading")
                metadata["attempts"].append({"validation_errors": errors, "finish_reason": corrected.finish_reason})
                metadata.update(reading=reading, validation_errors=errors)
            if not errors:
                for row in reading["outputs"]:
                    for behavior in output_behaviors(row) + ([row] if "behaviors" in row and "quote" in row else []):
                        behavior["quote"] = canonical_public_quote(behavior["quote"], prompt)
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
            metadata["failure_kind"] = ("public_interface_unverified" if "public output interface could not be verified" in errors
                                        else "reading_schema_or_evidence_invalid")
        except Exception as error:
            metadata.update(error_type=type(error).__name__, error=str(error))
            metadata["failure_kind"] = "reading_call_or_protocol_failure"
    # Transport/schema failure is not evidence of behavioral ambiguity. Preserve
    # the old route explicitly, without claiming the model agreed with it.
    (run_dir / "reading.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    record("public_reading", rc=1, **metadata)
    return decision, "script", ""
