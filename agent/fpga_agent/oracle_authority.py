"""Authority of bounded public checks, independent of how they are executed.

A deterministic driver is not necessarily a literal public oracle. Inferred
family recurrences remain useful probes, but cannot directly authorize edits.
Unknown/new builders fail closed until their evidence contract is audited.
"""
from __future__ import annotations


# These readers consume public observations/relations, rather than supplying a
# conventional implementation for a recognized family. Authority is local to
# the emitted observations, never the entire specification.
LITERAL_CHECKS = frozenset({
    'basic_scalar_logic_public_contract',
    'complete_public_karnaugh_map', 'literal_combinational_waveform',
    'explicit_external_state_logic', 'literal_partial_graph_histories',
    'complete_combinational_moore_table',
    'complete_reachable_sequential_moore_table', 'literal_sequential_graph',
})


def check_authority(item: dict) -> dict:
    name = item.get('check')
    eligible = name in LITERAL_CHECKS
    reason = ('literal public observations; bounded comparisons only' if eligible
              else 'family-derived expectation requires failed-witness adjudication')
    if item.get('binding_confirmed') is False or item.get('semantic_authority') == 'unconfirmed_axis_mapping':
        eligible, reason = False, 'public variable-to-port binding is not confirmed'
    if item.get('conflicts') or item.get('blocked_states'):
        eligible, reason = False, 'public graph contains conflicting or unsupported edges'
    return dict(repair_eligible=eligible,
                semantic_authority='literal_public_contract' if eligible else 'unconfirmed_public_interpretation',
                authority_reason=reason, authority_scope='emitted_observations_only',
                whole_spec_coverage='not_proven')
