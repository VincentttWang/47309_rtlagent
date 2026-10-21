"""Narrow public specification parsers shared by guidance and test generation.

These return parameters, not DUT implementations. Unknown variants abstain.
"""
from __future__ import annotations

import re



def _feedback_clauses(prompt: str):
    """Recognize distributed feedback behavior, not an algorithm's name."""
    prose = re.sub(r'\s+', ' ', prompt)
    directions = set(re.findall(r'\b(?:shifts?|shifted)\s+(?:to\s+the\s+)?(right|left)\b', prose, re.I))
    directions.update(re.findall(r'\b(right|left)[- ]shift(?:ing)?\b', prose, re.I))
    directions = {item.lower() for item in directions}
    if len(directions) != 1:
        return None
    # Both phrasings explicitly distribute XOR at taps, rather than combine
    # multiple taps into one endpoint. No family label supplies missing facts.
    feedback = re.search(
        r'\btap\W+(?:is|gets)\s+XORed\s+with\s+the\s+(?:LSB|MSB|least[- ]significant|most[- ]significant)'
        r'(?:\s+output)?\s+bit\s*\(([A-Za-z_]\w*)\[(\d+)\]\)', prose, re.I)
    if feedback is None:
        feedback = re.search(
            r'\beach\s+(?:tap|tapped destination)\s+(?:is|gets)\s+XORed\s+with\s+'
            r'(?:the\s+old\s+)?([A-Za-z_]\w*)\[(\d+)\]', prose, re.I)
    taps = re.search(r'\btaps?\s+(?:at\s+)?(?:bit\s+)?(positions|indices)\s*[:=]?\s*([\d\s,and]+)\.', prose, re.I)
    if not feedback or not taps:
        return None
    text = taps[2].strip()
    if not re.fullmatch(r'\d+(?:\s*,\s*\d+)*(?:\s*,?\s*and\s*\d+)?', text, re.I):
        return None
    return (directions.pop(), feedback[1], int(feedback[2]),
            tuple(int(n) for n in re.findall(r'\d+', text)), taps[1].lower())


def vector_behavior_evidence(prompt: str) -> tuple[dict, ...]:
    """Routing evidence only; interface/reset/boundary checks still gate tests."""
    evidence = []
    feedback = _feedback_clauses(prompt)
    if feedback:
        evidence.append({'feature': 'feedback_shift', 'source': 'public_behavior',
                         'direction': feedback[0], 'state': feedback[1],
                         'feedback_index': feedback[2], 'tap_locations': list(feedback[3]),
                         'location_kind': feedback[4]})
    prose = re.sub(r'\s+', ' ', prompt)
    temporal = re.search(r'\b(?:advance(?:s)? by one time step each clock cycle|'
                         r'(?:update|updates|advance|advances|evolve|evolves) (?:on |at )?(?:each|every) (?:clock|cycle)|'
                         r'(?:each|every) time step)\b', prose, re.I)
    local = re.search(r'\b(?:next state|next value)\b', prose, re.I)
    neighbours = re.search(r'\b(?:neighbou?rs?|adjacent (?:bits?|cells?))\b', prose, re.I)
    table = re.search(r'Left\s*\|\s*Center\s*\|\s*Right\s*\|\s*Center.s next state', prose, re.I)
    if temporal and (table or (local and neighbours)):
        evidence.append({'feature': 'local_state_update', 'source': 'public_behavior',
                         'temporal_clause': temporal[0], 'local_clause': table[0] if table else local[0]})
    return tuple(evidence)
