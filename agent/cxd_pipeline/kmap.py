"""Karnaugh map: a checked table in, a minimal SOP module out.

The map is transcribed by the model; everything after the transcription is
arithmetic. A transcription that fails a check is rejected rather than used,
because a wrong map produces a wrong answer that looks perfectly derived.

What is checked, and why each one matters:

* the quoted block really appears in the problem (a hallucinated map is the
  cheapest failure to catch);
* labels are distinct, the grid is exactly ``2**n`` rows by ``2**n`` columns,
  and adjacent labels differ in one bit (a real K-map is drawn in Gray order,
  whatever the rotation);
* every label addresses exactly one input bit, and the labels together cover
  every input bit once — this is what lets a map on ``x[1]x[2]`` work without
  guessing whether the numbering is 0-based or 1-based: the set decides.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cxd_pipeline import boolmin, interface

DONT_CARE = {"x", "d", "-", "?", "z"}
LABEL = re.compile(r"([A-Za-z_]\w*)(?:\[\s*(\d+)\s*\])?$")
NUMERIC = {"0", "1"}


@dataclass
class Kmap:
    rows: tuple[str, ...]
    cols: tuple[str, ...]
    row_vars: tuple[str, ...]
    col_vars: tuple[str, ...]
    cells: dict[tuple[str, str], str]
    output: str
    quote: str = ""

    @property
    def variables(self) -> tuple[str, ...]:
        return self.row_vars + self.col_vars

    def summary(self) -> str:
        ones = sum(1 for value in self.cells.values() if value == "1")
        return (f"{len(self.variables)} vars, {len(self.rows)}x{len(self.cols)} grid, "
                f"{ones} ones, {len(self.cells) - ones} other")


def normalize(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()
            if line.strip()]


def quote_appears(quote: str, prompt: str) -> bool:
    """Every quoted line appears in the problem, in order."""
    quoted = normalize(quote)
    if not quoted:
        return False
    remaining = iter(normalize(prompt))
    return all(any(line == candidate for candidate in remaining) for line in quoted)


def _cell_value(cell: dict, output: str) -> str | None:
    value = cell.get("value")
    if value is None and isinstance(cell.get("values"), dict):
        values = cell["values"]
        value = values.get(output) if output in values else (
            next(iter(values.values())) if len(values) == 1 else None)
    return None if value is None else str(value).strip().lower()


def _labels_ok(labels, variables: tuple[str, ...], axis: str) -> list[str]:
    problems = []
    if len(labels) != 2 ** len(variables):
        problems.append(f"{axis} has {len(labels)} labels, expected {2 ** len(variables)} "
                        f"for {len(variables)} variables")
    if len(set(labels)) != len(labels):
        problems.append(f"{axis} labels repeat")
    for label in labels:
        if len(label) != len(variables) or any(bit not in "01" for bit in label):
            problems.append(f"{axis} label {label!r} does not fit {len(variables)} binary variables")
            break
    for first, second in zip(labels, labels[1:]):
        if len(first) == len(second) and sum(a != b for a, b in zip(first, second)) != 1:
            problems.append(f"{axis} labels {first!r} and {second!r} differ in more than one bit")
            break
    return problems


def _bit_map(variables: tuple[str, ...],
             ports: tuple[interface.Port, ...]) -> tuple[dict[str, tuple[str, int]], list[str]]:
    """label -> (signal, zero-based bit). Rejects ambiguous numbering."""
    inputs = {port.name: port for port in ports if port.direction == "input"}
    parsed: dict[str, tuple[str, int | None]] = {}
    problems: list[str] = []
    for label in variables:
        match = LABEL.match(label.strip())
        if not match:
            problems.append(f"variable {label!r} is not a signal name")
            continue
        name, index = match.group(1), match.group(2)
        if name not in inputs:
            problems.append(f"variable {label!r} is not an input port")
            continue
        parsed[label] = (name, int(index) if index is not None else None)

    by_signal: dict[str, list[str]] = {}
    for label, (name, _) in parsed.items():
        by_signal.setdefault(name, []).append(label)

    mapping: dict[str, tuple[str, int]] = {}
    for name, labels in by_signal.items():
        width = inputs[name].width
        if width == 1:
            if any(parsed[label][1] is not None for label in labels):
                problems.append(f"{name} is one bit wide but is indexed in {labels}")
                continue
            mapping[labels[0]] = (name, 0)
            continue
        indexes = [parsed[label][1] for label in labels]
        if any(index is None for index in indexes):
            problems.append(f"{name} is {width} bits wide but {labels} do not index it")
            continue
        # The printed numbering is either 1..w or 0..w-1; anything else is
        # ambiguous and gets refused instead of guessed.
        if set(indexes) == set(range(1, width + 1)):
            offset = 1
        elif set(indexes) == set(range(width)):
            offset = 0
        else:
            problems.append(f"{name} bit labels {sorted(indexes)} are neither 1..{width} "
                            f"nor 0..{width - 1}")
            continue
        for label in labels:
            mapping[label] = (name, parsed[label][1] - offset)
    return mapping, problems


def _positions(mapping: dict[str, tuple[str, int]], kmap: Kmap,
               ports: tuple[interface.Port, ...]) -> tuple[dict[tuple[str, int], int], list[str]]:
    """Global bit order = ports in declaration order, each MSB first."""
    order: list[tuple[str, int]] = []
    for port in ports:
        if port.direction != "input":
            continue
        for bit in range(port.width - 1, -1, -1):
            order.append((port.name, bit))
    position = {key: index for index, key in enumerate(order)}

    problems = []
    used = {mapping[label] for label in kmap.variables if label in mapping}
    missing = [key for key in order if key not in used]
    if missing:
        problems.append("the map does not cover every input bit: "
                        + ", ".join(f"{name}[{bit}]" for name, bit in missing))
    spare = [label for label in kmap.variables if label not in mapping]
    if spare:
        problems.append("unmapped variables: " + ", ".join(spare))
    return position, problems


def _indices(kmap: Kmap, ports: tuple[interface.Port, ...]
             ) -> tuple[set[int], set[int], list[str], list[str]]:
    mapping, problems = _bit_map(kmap.variables, ports)
    position, more = _positions(mapping, kmap, ports)
    problems += more
    if problems:
        return set(), set(), [], problems

    names = [None] * len(position)
    for key, slot in position.items():
        width = next(port.width for port in ports
                     if port.direction == "input" and port.name == key[0])
        names[slot] = key[0] if width == 1 else f"{key[0]}[{key[1]}]"

    ones: set[int] = set()
    dont_cares: set[int] = set()
    size = len(position)
    for (row, col), value in kmap.cells.items():
        index = 0
        for variable, bit in zip(kmap.variables, row + col):
            signal, number = mapping[variable]
            index |= int(bit) << (size - 1 - position[(signal, number)])
        if value == "1":
            ones.add(index)
        elif value != "0":
            dont_cares.add(index)
    return ones, dont_cares, [name for name in names if name], problems


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[Kmap | None, list[str]]:
    """Validate a transcribed map. Returns ``(kmap, violations)``."""
    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    if str(payload.get("kind", "")).lower() != "kmap":
        return None, [f"kind is {payload.get('kind')!r}, not a Karnaugh map"]

    quote = str(payload.get("quote") or "")
    row_vars = tuple(str(item).strip() for item in payload.get("row_vars") or ())
    col_vars = tuple(str(item).strip() for item in payload.get("col_vars") or ())
    rows = tuple(str(item).strip() for item in payload.get("rows") or ())
    cols = tuple(str(item).strip() for item in payload.get("cols") or ())
    output = str(payload.get("output") or "").strip()

    problems: list[str] = []
    if not quote_appears(quote, prompt):
        problems.append("the quoted map does not appear in the problem")
    if not row_vars or not col_vars:
        problems.append("row_vars/col_vars are missing")
        return None, problems
    outputs = [port.name for port in ports if port.direction == "output"]
    if len(outputs) > 1:
        problems.append("the map has several outputs; only one is supported")
    elif len(outputs) == 1:
        # With exactly one output the name is not a judgement call: models
        # write "out" out of habit while the port is called "f".
        output = outputs[0]
    else:
        problems.append("the module declares no output port")
    problems += _labels_ok(rows, row_vars, "rows")
    problems += _labels_ok(cols, col_vars, "cols")

    cells: dict[tuple[str, str], str] = {}
    for cell in payload.get("cells") or ():
        if not isinstance(cell, dict):
            continue
        row, col = str(cell.get("row", "")).strip(), str(cell.get("col", "")).strip()
        value = _cell_value(cell, output)
        if row not in rows or col not in cols:
            problems.append(f"cell ({row},{col}) is outside the grid")
            continue
        if value is None or (value not in NUMERIC and value not in DONT_CARE):
            problems.append(f"cell ({row},{col}) has value {value!r}")
            continue
        if (row, col) in cells:
            problems.append(f"cell ({row},{col}) appears twice")
            continue
        cells[(row, col)] = value
    missing = [(row, col) for row in rows for col in cols if (row, col) not in cells]
    if missing:
        problems.append(f"{len(missing)} cells missing, e.g. {missing[0]}")

    if problems:
        return None, problems

    kmap = Kmap(rows=rows, cols=cols, row_vars=row_vars, col_vars=col_vars,
                cells=cells, output=output, quote=quote)
    _, _, _, more = _indices(kmap, ports)
    if more:
        return None, more
    return kmap, []


def synthesize(kmap: Kmap, ports: tuple[interface.Port, ...]) -> tuple[str, list[str]]:
    """Minimal SOP for the map, proved against the map itself."""
    ones, dont_cares, names, problems = _indices(kmap, ports)
    if problems:
        return "", problems
    size = len(names)
    primes = boolmin.prime_implicants(ones, dont_cares, size)
    cover = boolmin.minimum_cover(primes, ones, size)
    covered = {index for index in range(1 << size)
               if any(boolmin.covers(item, index, size) for item in cover)}
    if not ones <= covered or not covered <= (ones | dont_cares):
        return "", ["the minimised cover does not match the map"]
    if not cover:
        return "1'b0", []
    return " | ".join(boolmin.render(item, names) for item in cover), []


def module(kmap: Kmap, ports: tuple[interface.Port, ...], top: str = "TopModule") -> str:
    expression, problems = synthesize(kmap, ports)
    if problems or not expression:
        return ""
    return (interface.canonical(ports, top) + "\n"
            + f"  assign {kmap.output} = {expression};\n" + "endmodule\n")


def cases(kmap: Kmap, ports: tuple[interface.Port, ...]) -> list[tuple[dict[str, int], int]]:
    """One stimulus per checked cell, in grid order, for the table testbench."""
    mapping, problems = _bit_map(kmap.variables, ports)
    position, more = _positions(mapping, kmap, ports)
    if problems or more:
        return []
    size = len(position)
    rows: list[tuple[dict[str, int], int]] = []
    for row in kmap.rows:
        for col in kmap.cols:
            value = kmap.cells.get((row, col), "")
            if value not in NUMERIC:
                continue
            index = 0
            for variable, bit in zip(kmap.variables, row + col):
                signal, number = mapping[variable]
                index |= int(bit) << (size - 1 - position[(signal, number)])
            values: dict[str, int] = {}
            cursor = 0
            for port in ports:
                if port.direction != "input":
                    continue
                number = 0
                for _ in range(port.width):
                    number = (number << 1) | ((index >> (size - 1 - cursor)) & 1)
                    cursor += 1
                values[port.name] = number
            rows.append((values, int(value)))
    return rows
