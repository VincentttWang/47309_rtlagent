"""Public-spec coverage hints; never an answer oracle or a correctness gate."""
from __future__ import annotations

import hashlib
import json
import re


KINDS = {"state_update", "hold", "reset", "output_relation", "priority", "boundary", "handshake"}

# A capability is a review aid, not a promise that every requirement of that
# kind is covered. Applicability is still established by each public parser.
CHECK_CAPABILITIES = {
    "basic_scalar_logic_public_contract": ["output_relation"],
    "reset_duration_public_contract": ["state_update", "reset", "hold", "boundary"],
    "signed_addition_boundaries": ["output_relation", "boundary"],
    "literal_partial_graph_histories": ["state_update", "output_relation"],
    "sticky_event_public_history": ["state_update", "hold", "reset"],
    "enabled_slices_public_history": ["state_update", "hold", "reset", "priority"],
    "vector_modes_public_history": ["state_update", "hold", "priority", "boundary"],
    "neighbor_vectors_public_contract": ["output_relation", "boundary"],
    "direct_dff_public_sampling_contract": ["state_update", "hold"],
    "population_count_public_contract": ["output_relation"],
    "bit_reverse_public_contract": ["output_relation"],
    "priority_encode_public_history": ["output_relation", "priority"],
    "complete_public_karnaugh_map": ["output_relation"],
    "literal_combinational_waveform": ["output_relation"],
    "explicit_external_state_logic": ["output_relation"],
    "serial_load_modular_decrement": ["state_update", "hold", "boundary"],
    "decimal_counter_recurrence": ["state_update", "output_relation", "boundary"],
    "sequence_match_public_history": ["state_update", "output_relation", "boundary"],
    "window_count_public_history": ["state_update", "output_relation", "hold", "boundary"],
    "counter_public_history": ["state_update", "hold", "reset", "boundary"],
    "state_machine_public_history": ["state_update", "output_relation", "hold"],
    "registered_edge_public_contract": ["state_update", "hold"],
    "edge_output_stability_public_contract": ["hold"],
    "serial_shift_mux_public_contract": ["state_update", "hold", "output_relation"],
    "galois_feedback_public_history": ["state_update", "reset"],
    "cell_update_public_history": ["state_update", "boundary"],
    "complete_combinational_moore_table": ["output_relation"],
    "complete_reachable_sequential_moore_table": ["state_update", "reset", "output_relation"],
    "literal_sequential_graph": ["state_update", "reset", "output_relation"],
}


def canonical_public_quote(quote, prompt: str) -> str | None:
    """Match public text allowing only whitespace layout differences.

    Do not case-fold, paraphrase, repair punctuation or change port names.
    Return the actual source substring so downstream exact-provenance checks
    still receive original public text rather than a model reconstruction.
    """
    if not isinstance(quote, str) or not quote.strip():
        return None
    match = re.search(r"\s+".join(re.escape(word) for word in quote.split()), prompt)
    return match.group(0) if match else None


def comparison_scope(source, contract):
    """Describe comparisons in FRAMEWORK-built drivers, not semantic coverage.

    Missing or dynamic bit selections stay unknown. Never infer coverage from a
    port declaration, connection, family name, or the number of passing points.
    """
    outputs = {p.name: p for p in contract.ports if p.direction == 'output'}
    source = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', ' ', source, flags=re.S)
    observed = {}
    for name, port in outputs.items():
        pattern = rf'(?<![\w$]){re.escape(name)}\s*(\[[^\]\n]+\])?\s*(?:===|!==|==|!=)'
        selections = [m[1] or '' for m in re.finditer(pattern, source)]
        aggregate=bool(re.search(rf'\$countones\(\s*{re.escape(name)}\s*\)\s*(?:==|!=)',source))
        if aggregate and not selections:
            observed[name]=dict(compared_bits=[],aggregate='enabled_bit_count_only; bit_order_not_proven',
                                condition_and_timing_coverage='not_proven')
        if not selections:
            continue
        from fpga_agent.public_binary_matrix import _indices
        indices = _indices(port)
        bits = set(indices or []) if '' in selections else set()
        dynamic = False
        for selection in selections:
            if not selection:
                continue
            match = re.fullmatch(r'\[\s*(-?\d+)\s*\]', selection)
            if match and indices is not None and int(match[1]) in indices:
                bits.add(int(match[1]))
            else:
                dynamic = True
        observed[name] = dict(compared_bits=sorted(bits), dynamic_selection=dynamic,
                              condition_and_timing_coverage='not_proven')
    return dict(output_comparisons=observed,
                outputs_without_identified_comparison=sorted(set(outputs)-set(observed)),
                whole_spec_coverage='not_proven', source='framework_driver_comparisons_only')


def coverage_summary(contract, inventory, selected_checks):
    """Keep applicability, execution, and behavioral completeness separate."""
    outputs = {p.name for p in contract.ports if p.direction == 'output'}
    compared = set()
    for item in inventory:
        if item.get('check') in selected_checks:
            compared.update(item.get('scope', {}).get('output_comparisons', {}))
    return dict(outputs_with_identified_comparisons=sorted(compared),
                outputs_without_identified_comparison=sorted(outputs-compared),
                conditions='only_generated_cases', timing='only_generated_sampling_phases',
                execution_status='not_yet_executed', whole_spec_coverage='not_proven')


def coverage_from_reading(reading: dict, prompt: str, output_names: set[str]) -> dict:
    accepted, rejected = [], []
    rows = reading.get("requirements", [])
    if not isinstance(rows, list):
        rows = []
        rejected.append("requirements must be a list")
    for index, row in enumerate(rows[:8]):
        if not isinstance(row, dict):
            rejected.append(f"requirement {index}: not an object")
            continue
        quote, targets, kind = row.get("quote"), row.get("outputs"), row.get("kind")
        quote = canonical_public_quote(quote, prompt)
        timing = row.get("timing")
        if (quote is None or len(quote) > 400
                or not isinstance(targets, list) or not targets
                or any(not isinstance(x, str) or x not in output_names for x in targets)
                or not isinstance(kind, str) or kind not in KINDS
                or not isinstance(timing, str) or timing not in {"combinational", "clocked", "asynchronous", "uncertain"}):
            rejected.append(f"requirement {index}: unsupported shape, output or public quote")
            continue
        item = {"kind": kind, "outputs": sorted(set(targets)), "timing": timing, "quote": quote}
        if item not in [{k: r[k] for k in item} for r in accepted]:
            item["id"] = "req_" + hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:12]
            accepted.append(item)
    if len(rows) > 8:
        rejected.append("additional requirements omitted by bounded coverage budget")
    # Shared observable output is only a reason to consider an interaction,
    # never proof of priority, shared storage, or expected values.
    interactions = []
    for i, left in enumerate(accepted):
        for right in accepted[i+1:]:
            shared = sorted(set(left["outputs"]) & set(right["outputs"]))
            if shared and left["kind"] != right["kind"]:
                interactions.append({"requirements": [left["id"], right["id"]],
                                     "outputs": shared, "status": "interaction_to_consider_not_proven"})
    return {"schema_version": 1, "source": "model_public_reading",
            "status": "hints_available" if accepted else "unavailable",
            "requirements": accepted, "interactions": interactions[:8],
            "rejected": rejected, "completeness": "not_proven", "affects_pass_verdict": False}


def coverage_cues(coverage: dict | None) -> list[dict]:
    """Send exact public quotes, not model-invented conditions or expected values."""
    if not isinstance(coverage, dict):
        return []
    rows = coverage.get("requirements", [])
    cues = [{"requirement_id": row["id"], "public_quote": row["quote"],
             "outputs": row["outputs"], "instruction": "Independently check the public requirement and related simultaneous controls/timing boundaries; do not assume a priority."}
            for row in rows]
    by_id = {r["id"]: r for r in rows}
    for pair in coverage.get("interactions", []):
        cues.append({"public_quotes": [by_id[i]["quote"] for i in pair["requirements"]],
                     "outputs": pair["outputs"], "instruction": "Check whether these public clauses interact through timing or simultaneous controls; if they do not, omit this interaction. Do not invent priority."})
    return cues


def public_coverage_targets(cues, prompt: str, output_names: set[str]) -> list[dict]:
    """Project hints to public quotations/ports, never export proposed answers."""
    targets = [];used_chars=0
    if not isinstance(cues, list):
        return targets
    for cue in cues:
        if not isinstance(cue, dict):
            continue
        quotes = cue.get('public_quotes', [cue.get('public_quote', cue.get('spec_quote'))])
        if not isinstance(quotes, list) or not 1 <= len(quotes) <= 4:
            continue
        quotes = [canonical_public_quote(q, prompt) for q in quotes]
        if any(q is None or len(q) > 800 for q in quotes):
            continue
        outputs = cue.get('outputs', [])
        if not isinstance(outputs, list) or any(not isinstance(n, str) or n not in output_names for n in outputs):
            continue
        target = {'public_quotes': list(dict.fromkeys(quotes)), 'outputs': sorted(set(outputs))}
        size=len(json.dumps(target))
        if target not in targets and used_chars+size<=4000:
            targets.append(target)
            used_chars+=size
        if len(targets) == 12:
            break
    return targets


def combine_deterministic_tests(checks: list[tuple[str, str]]) -> str:
    """Compose trusted built-in TBs, each with its own DUT, into one simulation.

    A failed component retains its original failure/finish. A successful one
    signals completion and parks; only the coordinator emits global success.
    This adapter is deliberately unavailable to model-generated test code.
    """
    if len(checks) == 1:
        return checks[0][0]
    modules = []
    completion_ports = []
    for index, (source, reason) in enumerate(checks):
        header = r"\bmodule\s+fpga_agent_selftest\s*;"
        marker = r'\$display\(\s*"SELFTEST_PASS"\s*\)\s*;'
        if len(re.findall(header, source)) != 1 or len(re.findall(marker, source)) != 1:
            raise ValueError("Unsupported built-in test shape for composition")
        completed=f'coverage_finished_{index}'
        while re.search(rf'\b{completed}\b',source):completed+='_'
        completion_ports.append(completed)
        source = re.sub(header, f"module coverage_check_{index}(output reg {completed});\ninitial {completed}=0;", source)
        source = re.sub(marker, f"begin {completed} = 1'b1; wait (1'b0); end", source)
        source = source.replace('"SELFTEST_FAIL', f'"SELFTEST_FAIL [{reason}]')
        source = source.replace('"PUBLIC_POINT ', f'"PUBLIC_POINT check_{index}_')
        source = source.replace('"PUBLIC_POINTS_DONE ', f'"PUBLIC_POINTS_DONE check_{index}_')
        modules.append(source)
    count = len(modules)
    coordinator = ["module fpga_agent_selftest;", f"wire [{count-1}:0] completed;"]
    coordinator += [f"coverage_check_{i} check_{i}(.{completion_ports[i]}(completed[{i}]));" for i in range(count)]
    coordinator += ["initial begin", "wait (&completed);", '$display("SELFTEST_PASS");', "$finish;", "end", "endmodule"]
    return "\n".join(modules + coordinator) + "\n"
