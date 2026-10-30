"""Combinational waveform tables: one row per input vector, minimise to SOP.

Some timing diagrams have no clock column at all. They are not state machines —
they are a truth table drawn as a trace: drive one input combination, read the
outputs, next row. Eight of the thirteen waveform problems in the pool look
like this, and seven of them sweep the whole input space, so the table is a
complete specification rather than a sample.

    time  a  b  c  d  q
    15ns  0  0  0  0  1
    20ns  0  0  0  1  0

Two things make these tables awkward to read mechanically:

* values are printed as hex, not binary — ``1232`` is a 16-bit output and ``2c``
  an 8-bit input;
* a signal that never changes is printed as its own name (``a`` in column ``a``),
  which is not the hex value 10.

Both are handled here: a column is read as hex with the port width as the
bound, and a column that holds one letter equal to its own column name is
treated as "unknown but constant" — it says nothing about the function and is
never used to derive one.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from verilogcoder import boolmin, interface

UNKNOWN = {"x", "z", "-", "?"}
HOLD = "hold"
MAX_VARS = 12


@dataclass
class ComboTable:
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    rows: list[dict[str, int | None]] = field(default_factory=list)
    holds: tuple[str, ...] = ()
    step: int = 0
    quote: str = ""

    def summary(self) -> str:
        held = f", {len(self.holds)} held ({', '.join(self.holds)})" if self.holds else ""
        return (f"{len(self.rows)} rows, in={' '.join(self.inputs)}, "
                f"out={' '.join(self.outputs)}{held}")


def _width(name: str, ports: tuple[interface.Port, ...]) -> int:
    for port in ports:
        if port.name == name:
            return port.width
    return 1


def _cell(text, width: int) -> int | None | str:
    """A cell is a number, ``None`` for x, or ``HOLD`` for an unreadable letter."""
    body = str(text).strip().lower()
    if body in UNKNOWN:
        return None
    try:
        value = int(body, 16)
    except (TypeError, ValueError):
        return HOLD
    return value if 0 <= value < (1 << width) else HOLD


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[ComboTable | None, list[str]]:
    from verilogcoder.kmap import quote_appears

    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in {"table", "waveform"}:
        return None, [f"kind is {kind!r}, not a table"]

    problems: list[str] = []
    quote = str(payload.get("quote") or "")
    if not quote_appears(quote, prompt):
        problems.append("the quoted table does not appear in the problem")
    if payload.get("clock"):
        problems.append("the table has a clock column; it is not combinational")

    inputs = tuple(port.name for port in ports
                   if port.direction == "input" and port.name.lower() not in
                   {"clk", "clock", "reset", "rst", "areset"})
    outputs = tuple(port.name for port in ports if port.direction == "output")
    if not inputs or not outputs:
        problems.append("the table needs at least one input and one output")

    columns: dict[str, list] = {}
    raw: dict[str, list[str]] = {}
    empty = None
    for name in inputs + outputs:
        column = payload.get(name)
        if not isinstance(column, list) or not column:
            problems.append(f"column {name!r} is missing")
            continue
        empty = empty if empty is not None else len(column)
        if len(column) != empty:
            problems.append(f"column {name!r} has {len(column)} rows, expected {empty}")
            continue
        width = _width(name, ports)
        raw[name] = [str(item).strip().lower() for item in column]
        columns[name] = [_cell(item, width) for item in column]
    if problems:
        return None, problems[:6]

    holds = []
    for name in list(columns):
        column = columns[name]
        letters = {str(v) for v in column if v == HOLD}
        # A column printing its own name (``a`` under ``a``) is the waveform
        # placeholder for "this signal never changes", not the hex value 10.
        # 130 prints all four of its constant inputs this way, and reading them
        # as 10/11/13/14 would invent a function.
        column_text = raw.get(name) or []
        self_named = len(set(column_text)) == 1 and column_text[0] == name.lower()
        if (letters and len(letters) == len(column)) or self_named:
            holds.append(name)          # unknown but constant
            columns[name] = [None] * len(column)

    # A held column is only harmless when nothing else mentions it. 130 prints
    # ``q = b`` in the output column: that is a reference, so the input is not
    # free to be dropped, and its value is unknown — the table cannot be used.
    used = sorted(name for name in holds
                  if any(name.lower() in raw[other] for other in raw if other != name))
    if used:
        return None, [f"the table refers to {', '.join(used)} but never gives its value"]

    inputs = tuple(name for name in inputs if name not in holds)
    if not inputs:
        return None, ["every input column is unreadable; nothing can be derived"]

    rows = []
    for index in range(len(next(iter(columns.values())))):
        row: dict[str, int | None] = {}
        for name, column in columns.items():
            value = column[index]
            if value == HOLD:
                problems.append(f"{name} row {index} is an unreadable value")
                value = None
            row[name] = value
        rows.append(row)

    stamps = payload.get("time") or []
    step = 0
    if len(stamps) > 1:
        try:
            step = int(stamps[1]) - int(stamps[0])
        except (TypeError, ValueError):
            step = 0
    if problems:
        return None, problems[:6]
    return ComboTable(inputs=inputs, outputs=outputs, rows=rows, holds=tuple(holds),
                      step=step, quote=quote), []


def cases(table: ComboTable) -> list[tuple[dict[str, int], dict[str, int]]]:
    """One stimulus per row, keeping only rows where every input is known."""
    out = []
    for row in table.rows:
        stimulus = {name: row.get(name) for name in table.inputs}
        if any(value is None for value in stimulus.values()):
            continue
        expected = {name: row[name] for name in table.outputs if row.get(name) is not None}
        if not expected:
            continue
        out.append((stimulus, expected))
    return out


def _variables(table: ComboTable, ports: tuple[interface.Port, ...]) -> list[str]:
    names = []
    for name in table.inputs:
        width = _width(name, ports)
        names += [name] if width == 1 else [f"{name}[{bit}]" for bit in range(width - 1, -1, -1)]
    return names


def exhaustive(table: ComboTable, ports: tuple[interface.Port, ...]) -> bool:
    bits = sum(_width(name, ports) for name in table.inputs)
    if bits > MAX_VARS:
        return False
    seen = set()
    for row in table.rows:
        index = 0
        for name in table.inputs:
            value = row.get(name)
            if value is None:          # a row with x covers nothing
                index = None
                break
            index = (index << _width(name, ports)) | value
        if index is not None:
            seen.add(index)
    return len(seen) == (1 << bits)


def facts(table: ComboTable, ports: tuple[interface.Port, ...]) -> tuple[str, list[str]]:
    """Every observed row as ``inputs -> outputs``, for the model to write RTL from.

    The table is the problem's own data, already proved consistent by
    ``exhaustive``. Handing the rows over and letting the model write the module
    keeps the arithmetic and moves the RTL back to the model, which is the part
    the contest asks it to do.
    """
    rows = cases(table)
    if not rows:
        return "", ["no row with every input and output known"]
    widths = {name: _width(name, ports) for name in table.inputs + table.outputs}

    def cell(name: str, value: int) -> str:
        return (f"{name}={value:0{widths[name]}b}" if widths[name] > 1
                else f"{name}={value}")

    lines = []
    for stimulus, expected in rows:
        left = " ".join(cell(name, stimulus[name]) for name in table.inputs)
        right = " ".join(cell(name, expected[name]) for name in table.outputs
                         if name in expected)
        lines.append(f"{left} -> {right}")
    return "\n".join(lines), []


def module(table: ComboTable, ports: tuple[interface.Port, ...],
           top: str = "TopModule") -> str:
    """A case table over the inputs.

    Every input combination was observed (that is what ``exhaustive`` checks),
    so a lookup is the shortest exact form — and unlike a minimised SOP it stays
    readable when the output is 16 bits wide.
    """
    if not exhaustive(table, ports):
        return ""
    widths = {name: _width(name, ports) for name in table.inputs}
    key = (table.inputs[0] if len(table.inputs) == 1
           else "{" + ", ".join(table.inputs) + "}")
    total = sum(widths.values())

    lines = [interface.canonical(ports, top), "  always_comb begin", f"    case ({key})"]
    seen = set()
    for row in table.rows:
        pattern = 0
        for name in table.inputs:
            value = row[name]
            if value is None:
                pattern = None
                break
            pattern = (pattern << widths[name]) | int(value)
        if pattern is None or pattern in seen:
            continue
        if any(row[name] is None for name in table.outputs):
            continue
        seen.add(pattern)
        body = "; ".join(f"{name} = {_width(name, ports)}'h{int(row[name]):x}"
                         for name in table.outputs)
        lines.append(f"      {total}'h{pattern:x}: begin {body}; end")
    if not seen:
        return ""
    fallback = "; ".join(f"{name} = '0" for name in table.outputs)
    lines.append(f"      default: begin {fallback}; end")
    lines += ["    endcase", "  end", "endmodule"]
    return "\n".join(lines) + "\n"


def bench(table: ComboTable, ports: tuple[interface.Port, ...],
          top: str = "TopModule") -> str:
    from verilogcoder import tablebench

    rows = cases(table)
    if not rows:
        return ""
    stimulus = {name for pair in rows for name in pair[0]}
    expected = {name for pair in rows for name in pair[1]}
    inputs = [port for port in ports if port.name in stimulus and port.direction == "input"]
    outputs = [port for port in ports if port.name in expected and port.direction == "output"]
    if not inputs or not outputs:
        return ""
    return tablebench.render_cases(rows, inputs, outputs, top)
