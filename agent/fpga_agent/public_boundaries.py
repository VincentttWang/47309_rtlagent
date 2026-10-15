"""Public-only review obligations, not inferred reference behavior."""
from __future__ import annotations

import re
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_vector_contracts import extract_galois_contract, vector_behavior_evidence, public_priority_direction


def public_boundary_review(prompt: str) -> dict:
    prose = re.sub(r"\s+", " ", prompt).lower()
    behaviors = {item['feature'] for item in vector_behavior_evidence(prompt)}
    obligations: list[str] = []
    contract = extract_design_contract(prompt)
    if any(port.width > 1 for port in contract.ports) or re.search(
        r'\[[^\]]+\]|\b(?:shift\w*|rotat\w*|vector|bus|bytes)\b', prose
    ):
        obligations.append(
            "UNIFIED INDEX AUDIT: For each affected vector output or next-state update, "
            "derive destination index -> source index(es), operation, applicable control "
            "and endpoint behavior separately from the public clauses. Do not reuse one "
            "left/right convention across different outputs. Numeric index order, packed "
            "declaration order, shift direction and serial transmission order are distinct. "
            "Record the declared range and prove any direction convention from public "
            "text/examples; if ambiguous mark it unresolved rather than choosing a default. "
            "In planning boundary_checks (or a repair plan), provide up to three compact "
            "JSON witness objects with keys spec_quote, expression, values, expected "
            "(use INDEX_CHECK-prefixed JSON only in a prose repair plan). "
            "Use an equation also written in the plan, actual signal names, unsigned numeric "
            "values and expected value independently derived from the quoted public clause. "
            "For a bit relation use a scalar expression at a concrete destination index. "
            "Review both endpoints and an interior index with asymmetric/walking-bit inputs; "
            "all-zero, all-one and alternating patterns alone cannot establish direction. "
            "Use pre-edge state for simultaneous updates. Wrap, fill, sign extension, hold "
            "and unspecified endpoints must remain distinct. Test only specified bits; "
            "do not assert arbitrary values for omitted endpoints. Test generation must "
            "derive its own relation without copying DUT/plan equations. Test review must "
            "check each relation against every public index example, not merely accept a "
            "matching direction label. Mechanical witness arithmetic is not semantic proof. "
            "Unsupported calculations and missing witnesses are unknown, not passed checks."
        )
    if re.search(r"\b(?:example|for instance)\b", prose):
        obligations.append(
            "Treat public input/output examples as behavioral constraints, not decoration. "
            "Check the planned mapping against every stated example, even when its illustrative "
            "width differs from the requested interface. Do not infer a priority from one-hot "
            "examples or a default bit convention; record ambiguity or contradiction explicitly."
        )
    priority = public_priority_direction(prompt)
    if priority:
        obligations.append(
            "PUBLIC PRIORITY EVIDENCE: Explicit public prose/examples select the " + priority
            + " set-bit index. Check single-set-bit position encoding independently from "
            "multi-set-bit priority. Preserve the public zero-input behavior; no DUT code is supplied."
        )
    if re.search(r"\b(?:bits?|vector|bus|packed|concatenat\w*|reduction|parity|population|popcount)\b", prose):
        obligations.append(
            "Preserve packed bit-vector ports: put the bit range before the signal "
            "name, not an unpacked array range after it. Check result widths and "
            "both endpoint indices for slices, concatenations and reversal. "
            "Distinguish bitwise, logical and reduction operators; do not invent "
            "a bit ordering absent from the public specification."
        )
    if re.search(r"\b(?:each|every) bit\b", prose):
        obligations.append(
            "Preserve per-bit quantification: an event on one bit affects that bit's "
            "specified state, not the whole vector unless explicitly required. "
            "Trace one bit that changes and another that does not. Separate rising "
            "and falling transitions and sticky capture from one-cycle pulses. "
            "A nonzero vector used as an if/ternary condition becomes a single truth "
            "value; it cannot stand in for independent per-bit updates."
        )
    if re.search(r"\b(?:byte.enable|enables?|write mask)\b", prose) and re.search(
        r"\b(?:parts|byte|lane|slice)\b", prose
    ):
        obligations.append(
            "Derive each enable-to-destination slice and source slice from the public "
            "clauses. Separate independent enables from a priority chain; exercise "
            "all-enabled, none-enabled and each alone. Disabled slices retain their "
            "old values when the specification describes enabled storage writes. "
            "Use different patterns for each slice so reversed destinations or wrong "
            "source slices cannot hide. Derive expected values from the actual driven "
            "bit ranges, not from a hex value's appearance; small numeric literals "
            "may leave the upper slice entirely zero."
        )
    if re.search(r"\b(?:adder|subtract\w*|add\w*|sum|carry|arithmetic|signed|count\w*|bcd)\b", prose):
        obligations.append(
            "Check arithmetic intermediate widths before assignment, explicit "
            "carry/borrow bits and signed versus unsigned extension. For a counter, "
            "derive terminal count, load/reset/enable priority and rollover from "
            "public text; evaluate updates using the old register values. Do not "
            "invent saturation, an extra cycle or a reset value."
        )
    if 'feedback_shift' in behaviors or re.search(r"\b(?:shift\w*|rotat\w*|lfsr|feedback)\b", prose):
        obligations.append(
            "For shifts/rotations/feedback, write the destination-to-source mapping "
            "for both endpoint bits using pre-edge values. Distinguish zero/sign "
            "fill from wraparound. Use an asymmetric old-state value to verify "
            "each direction and hold mode; preserving width or popcount is not "
            "proof of correct rotation. A compiler slice fix must preserve the "
            "public bit mapping, not just reverse the invalid range."
        )
    if 'feedback_shift' in behaviors:
        obligations.append(
            "For distributed feedback, separate one-based tap positions from zero-based "
            "vector indices: position N in an N-bit register can denote index N-1, "
            "not an out-of-range bit N. Establish the numbering convention from the "
            "public description. Distinguish distributed Galois tap feedback from "
            "a Fibonacci XOR feeding one endpoint; do not exchange these recurrences."
        )
    if 'local_state_update' in behaviors:
        obligations.append(
            "Use the stated local truth table and endpoint boundaries, not a remembered "
            "rule number. Every cell's next state uses the SAME old generation. "
            "Compute temporary next-state values before storing the output; a "
            "nonblocking temporary read in the same clocked block reads its OLD value "
            "and may introduce an unstated extra timestep."
        )
    if 'feedback_shift' in behaviors:
        spec = extract_galois_contract(extract_design_contract(prompt), prompt)
        if spec is not None:
            positions = ", ".join(str(tap) for tap in spec.taps)
            indices = ", ".join(str(index) for index in spec.indices)
            obligations.append(
                f"PUBLIC PARAMETER NORMALIZATION: {spec.width}-bit {spec.direction}-shifting "
                f"distributed-feedback register {spec.state}; {spec.numbering} tap locations [{positions}] "
                f"map to packed destination indices [{indices}]. Each tap modifies "
                f"that destination's shifted value with the OLD {spec.state}[{0 if spec.direction == 'right' else spec.width-1}]; "
                "it is not a multi-tap XOR centralized at the LSB. Check all "
                "other destinations and the zero-filled endpoint explicitly."
            )
    if re.search(r"\b(?:mux|multiplexer|decoder|casez|case statement|truth table|combinational)\b", prose):
        obligations.append(
            "For combinational selection/decode, cover every output on every path "
            "without adding storage. Respect public selection polarity and any "
            "wildcard/priority semantics; check selected endpoints and stated "
            "default behavior rather than inventing a default to match a test."
        )
    if re.search(r"\b(?:flip[- ]flops?|dffs?|clock|posedge|negedge)\b", prose):
        obligations.append(
            "Separate specified reset/initialization from unspecified power-up state. "
            "Do not invent initialization or demand a known output before a specified "
            "reset or a sampling edge that establishes its value. Test sampling and "
            "between-edge hold behavior after that point."
        )
    if re.search(r"\b(?:byte stream|message|packet)\b", prose):
        obligations.append(
            "Keep synchronization/start predicates scoped to the search state unless "
            "the public text applies them to payload too. Trace consecutive sampling "
            "edges with state/count BEFORE and output AFTER each edge; distinguish "
            "receipt of the last unit from an invented extra waiting cycle."
        )
    if re.search(r"\breset\b", prose) and re.search(
        r"\b(?:previous|prior|history|capture|changes?|last|edge)\b", prose
    ):
        obligations.append(
            "List output state and input-history state separately. For each register, "
            "quote which public clause specifies its reset and sampling behavior. "
            "An output reset does not by itself specify resetting or freezing history. "
            "Review input changes while reset is asserted and the first edge after "
            "deassertion. If history behavior is unspecified, record alternative "
            "interpretations; do not use one as an authoritative repair oracle."
        )
    if re.search(r"\b(?:mux|multiplexer)\b", prose) and re.search(
        r"\b(?:bug|bugs|fix|repair|incorrect)\b", prose
    ):
        obligations.append(
            "Separate the stated intended function from the supplied buggy example. "
            "Check output width, selection mapping and scalar/vector operator widths "
            "independently. Preserve the example's selection mapping unless public "
            "text specifies changing it; flag missing or contradictory intent rather "
            "than guessing an evaluator convention."
        )
    return {"source": "public_prompt_only", "obligations": obligations,
            "private_assets_supplied": False,
            "scope": "review guidance; not an authoritative behavioral oracle"}


def format_public_boundary_review(review: dict) -> str:
    if not review["obligations"]:
        return ""
    return "PUBLIC BOUNDARY REVIEW (do not invent missing requirements):\n" + "\n".join(
        "- " + item for item in review["obligations"]
    )
