"""Public-evidence specification conflicts; never an inferred replacement API."""
from __future__ import annotations

from fpga_agent.behavior_coverage import canonical_public_quote


def interface_conflicts(reading, prompt, ports):
    from fpga_agent.rtl_checks import public_interface_evidence
    explicit = [dict(row, status='unresolved_public_specification', resolved=False,
                     direction_change_authorized=False)
                for row in public_interface_evidence(prompt)['conflicts']]
    if not isinstance(reading, dict):
        return explicit
    by_name = {p.name: p for p in ports}
    # Consume the router's program-generated validation status, not keywords in
    # its explanation. A missing output contract cannot authorize deleting the
    # candidate's output behavior. This is an uncertainty, NOT a replacement API.
    metadata = reading
    reading = metadata.get('reading', metadata)
    if not isinstance(reading, dict):
        reading = {}
    unverified = (metadata.get('failure_kind') == 'public_interface_unverified'
                  and not any(p.direction == 'output' for p in ports))
    rows = reading.get('interface_conflicts', [])
    if not isinstance(rows, list):
        rows = []
    result = [dict(port=p.name, declared_direction=p.direction,
        status='unresolved_public_specification', resolved=False,
        kind='public_interface_unverified', direction_change_authorized=False)
        for p in ports if unverified and p.direction == 'input']
    for row in rows[:8]:
        if not isinstance(row, dict):
            continue
        # Revalidate program state when passed through check_candidate. A model
        # cannot use this kind to waive an established output interface.
        if (row.get('kind') == 'public_interface_unverified'
                and row.get('port') in by_name
                and not any(p.direction == 'output' for p in ports)):
            result.append(dict(port=row['port'], declared_direction=by_name[row['port']].direction,
                status='unresolved_public_specification', resolved=False,
                kind='public_interface_unverified', direction_change_authorized=False))
            continue
        port = by_name.get(row.get('port'))
        quote = canonical_public_quote(row.get('behavior_quote'), prompt)
        proposed = row.get('proposed_direction')
        explanation = row.get('explanation')
        if (port is None or row.get('declared_direction') != port.direction
                or proposed not in {'input', 'output', 'inout'} or proposed == port.direction
                or quote is None or len(quote.strip()) < 8
                or not isinstance(explanation, str) or not explanation.strip()):
            continue
        result.append(dict(port=port.name, declared_direction=port.direction,
            proposed_direction=proposed, behavior_quote=quote, explanation=explanation,
            status='unresolved_public_specification', resolved=False,
            direction_change_authorized=False))
    return explicit + result
