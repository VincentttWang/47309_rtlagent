"""Literal combinational waveform observations, never extrapolated equations."""
from __future__ import annotations

import re


def explicit_combinational_observations(contract, prompt):
    """Bind a complete named header to public ports; retain only known bits.

    This checks observed points, not an inferred Boolean function. A partial
    waveform is valid evidence without being a complete specification.
    """
    if contract.clock_ports or contract.reset_ports or not re.search(
            r'\bcombinational\s+(?:circuit|logic)\b', prompt, re.I):
        return None
    ports = {p.name: p for p in contract.ports}
    if not ports or any(not p.width_known or p.signed or not p.canonical_indexing
                        or p.direction not in {'input', 'output'} for p in ports.values()):
        return None
    inputs = [p for p in ports.values() if p.direction == 'input']
    outputs = [p for p in ports.values() if p.direction == 'output']
    if not inputs or not outputs or sum(p.width for p in inputs) > 16:
        return None
    lines = prompt.splitlines()
    found = []
    for i, line in enumerate(lines):
        header = line.strip().split()
        if (not header or header[0].lower() != 'time' or len(header[1:]) != len(ports)
                or len(set(header[1:])) != len(ports) or set(header[1:]) != set(ports)):
            continue
        points, invalid, last_time = {}, False, -1
        rows = 0
        for line in lines[i+1:]:
            fields = line.strip().split()
            if not fields:
                break
            if not re.fullmatch(r'\d+(?:\.\d+)?(?:[pnum]?s)', fields[0], re.I):
                break
            rows += 1
            if len(fields) != len(header) or rows > 4096:
                invalid = True; break
            # Time is a row identifier here, not an assumed propagation delay.
            # Require one unit and strictly increasing timestamps.
            time = re.fullmatch(r'(\d+(?:\.\d+)?)([pnum]?s)', fields[0], re.I)
            if rows == 1: unit = time[2].lower()
            value = float(time[1])
            if time[2].lower() != unit or value <= last_time:
                invalid = True; break
            last_time = value
            values = {}
            for name, token in zip(header[1:], fields[1:]):
                token = token.lower().replace('_', '')
                if len(token) != ports[name].width or not re.fullmatch('[01xz]+', token):
                    invalid = True; break
                values[name] = token
            if invalid: break
            if any(re.search('[xz]', values[p.name]) for p in inputs):
                continue  # Unknown stimulus cannot distinguish a Boolean point.
            key = tuple(int(values[p.name], 2) for p in inputs)
            known = points.setdefault(key, {})
            for p in outputs:
                for bit, value in enumerate(reversed(values[p.name])):
                    if value not in '01': continue
                    target = p.name, bit
                    if target in known and known[target] != int(value):
                        invalid = True; break
                    known[target] = int(value)
            if invalid: break
        points = {key: value for key, value in points.items() if value}
        if not invalid and points:
            found.append((inputs, outputs, points))
    return found[0] if len(found) == 1 else None
