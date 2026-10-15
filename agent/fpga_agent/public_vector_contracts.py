"""Narrow public specification parsers shared by guidance and test generation.

These return parameters, not DUT implementations. Unknown variants abstain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fpga_agent.design_contract import DesignContract


def public_priority_direction(prompt: str) -> str | None:
    """Infer index priority only from explicit clauses or discriminating examples.

    Example widths may differ from the requested interface. One-hot examples
    cannot distinguish priority. Contradictory examples/clauses abstain.
    """
    prose = re.sub(r"\s+", " ", prompt).lower()
    if not re.search(r"priority encoder|priority encoding", prose):
        return None
    directions: set[str] = set()
    if re.search(r"least significant|lowest[- ](?:index|bit|position)", prose):
        directions.add("lowest")
    if re.search(r"most significant|highest[- ](?:index|bit|position)", prose):
        directions.add("highest")
    for example in re.finditer(
        r"\b(?:given|input)\b[^.]{0,80}?(\d+)'b([01_]+)[^.]{0,100}?"
        r"\b(?:output|outputs|return|returns)\b[^.]{0,20}?(\d+)'d(\d+)", prose
    ):
        width, bits, out_width, position = example.groups()
        bits = bits.replace("_", "")
        if len(bits) != int(width) or int(width) > 512 or int(position) >= 2 ** min(int(out_width), 16):
            return None
        indices = [index for index, bit in enumerate(reversed(bits)) if bit == "1"]
        if not indices or int(position) not in indices:
            return None
        if len(indices) < 2:
            continue
        if int(position) == min(indices): directions.add("lowest")
        elif int(position) == max(indices): directions.add("highest")
        else: return None
    return next(iter(directions)) if len(directions) == 1 else None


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


def _clock_step_clause(prompt: str) -> bool:
    prose = re.sub(r'\s+', ' ', prompt)
    return bool(re.search(
        r'\b(?:advance(?:s)? by one time step each clock cycle|'
        r'(?:update|updates|advance|advances|evolve|evolves) (?:on |at )?(?:each|every) clock(?: cycle)?)\b',
        prose, re.I))


@dataclass(frozen=True)
class GaloisContract:
    width: int
    taps: tuple[int, ...]
    state: str
    clock: str
    reset: str
    reset_value: int
    indices: tuple[int, ...] = ()
    direction: str = 'right'
    numbering: str = 'one_based'

    @property
    def mask(self):
        return sum(1 << index for index in self.indices)


def extract_galois_contract(contract: DesignContract, prompt: str) -> GaloisContract | None:
    behavior = _feedback_clauses(prompt)
    if (behavior is None
            or re.search(r'\b(?:active low|asynchronous|falling edge|negative edge)\b', prompt, re.I)
            or contract.design_type != 'sequential' or contract.clock_edge != 'posedge'
            or contract.reset_style != 'synchronous' or contract.reset_polarity != 'active_high'
            or len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1):
        return None
    outputs = [p for p in contract.ports if p.direction == 'output']
    if len(outputs) != 1:
        return None
    width = outputs[0].width
    direction, state, source_index, taps, location_kind = behavior
    clock, reset = contract.clock_ports[0], contract.reset_ports[0]
    if (not 2 <= width <= 512 or outputs[0].name != state
            or source_index != (0 if direction == 'right' else width-1)
            or {p.name for p in contract.ports if p.direction == 'input'} != {clock, reset}):
        return None
    zero_based = bool(re.search(r'\bzero[- ]based\b', prompt, re.I)) or location_kind == 'indices'
    one_based = bool(re.search(r'\bone[- ]based\b', prompt, re.I)) or width in taps
    if zero_based == one_based:  # ambiguous/conflicting convention, never guess
        return None
    indices = taps if zero_based else tuple(n-1 for n in taps)
    if len(set(indices)) != len(indices) or any(not 0 <= n < width for n in indices):
        return None
    value = re.fullmatch(r"(\d+)'([hbd])([0-9a-fA-F_]+)", contract.reset_target or '', re.I)
    if not value or int(value[1]) != width:
        return None
    try:
        reset_value = int(value[3].replace('_', ''), {'h':16, 'b':2, 'd':10}[value[2].lower()])
    except ValueError:
        return None
    if reset_value >= 1 << width:
        return None
    return GaloisContract(width, taps, state, clock, reset, reset_value,
                          indices, direction, 'zero_based' if zero_based else 'one_based')


@dataclass(frozen=True)
class CellContract:
    width: int
    clock: str
    load: str
    data: str
    state: str
    table: tuple[int, ...]


def extract_cell_contract(contract: DesignContract, prompt: str) -> CellContract | None:
    # Require an explicit complete local truth table, finite zero boundaries,
    # load initialization and one positive-edge update. No rule-number lookup.
    if (contract.design_type != 'sequential' or contract.clock_edge != 'posedge'
            or len(contract.clock_ports) != 1 or contract.reset_ports
            or not any(item['feature'] == 'local_state_update' for item in vector_behavior_evidence(prompt))
            or not re.search(r'Left\s*\|\s*Center\s*\|\s*Right\s*\|\s*Center.s next state', prompt, re.I)
            or not re.search(r'\b(?:positive edge|posedge)\b', prompt, re.I)
            or not _clock_step_clause(prompt)):
        return None
    outputs = [p for p in contract.ports if p.direction == 'output']
    if len(outputs) != 1 or not 2 <= outputs[0].width <= 512:
        return None
    state, width, clock = outputs[0].name, outputs[0].width, contract.clock_ports[0]
    sizes = re.findall(r'\b(\d+)[- ]cell system\b', prompt, re.I)
    if any(int(size) != width for size in sizes):
        return None
    inputs = [p for p in contract.ports if p.direction == 'input' and p.name != clock]
    loads = [p for p in inputs if p.width == 1]
    data = [p for p in inputs if p.width == width]
    if len(inputs) != 2 or len(loads) != 1 or len(data) != 1:
        return None
    load, data_name = loads[0].name, data[0].name
    prose = re.sub(r'\s+', ' ', prompt)
    load_clauses = (
        rf'\b{re.escape(load)} input indicates the state of the system should be loaded with {re.escape(data_name)}\[{width-1}:0\]',
        rf'\bwhen {re.escape(load)} (?:is 1|is high|=\s*1),? (?:load|set) {re.escape(state)} (?:from|to) {re.escape(data_name)}\b',
    )
    boundary_clauses = (
        rf'boundaries\s*\(\s*{re.escape(state)}\[-1\]\s+and\s+{re.escape(state)}\[{width}\]\s*\)\s+are both zero',
        rf'{re.escape(state)}\[-1\]\s*=\s*{re.escape(state)}\[{width}\]\s*=\s*0\b',
    )
    if (not any(re.search(pattern, prose, re.I) for pattern in load_clauses)
            or not any(re.search(pattern, prose, re.I) for pattern in boundary_clauses)):
        return None
    rows = re.findall(r'^\s*([01])\s*\|\s*([01])\s*\|\s*([01])\s*\|\s*([01])\s*$', prompt, re.M)
    table = {}
    for left, center, right, value in rows:
        key = int(left)*4 + int(center)*2 + int(right)
        if key in table:
            return None
        table[key] = int(value)
    if len(table) != 8:
        return None
    # The public header does not by itself define which packed-vector direction
    # is "left". Abstain on asymmetric rules rather than silently choose one.
    if any(table[left*4+center*2+right] != table[right*4+center*2+left]
           for left in (0, 1) for center in (0, 1) for right in (0, 1)):
        return None
    if re.search(r'\b(?:active low|falling edge|negative edge|wrap\w*|asynchronous)\b', prompt, re.I):
        return None
    return CellContract(width, clock, load, data_name, state, tuple(table[i] for i in range(8)))
