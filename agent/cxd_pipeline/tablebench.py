"""A testbench generated from the problem's own table.

The agent never sees the grader's testbench, and a model-written one is the
weakest link in the loop: in the last full run most "failed" tasks were right
in RTL and wrong in the bench. When the prompt prints a truth table or a
K-map, that table is an oracle — complete, exact, and impossible to write
wrong — so it is used instead of asking the model for one.

Only tables that can be checked by driving inputs once are used: combinational,
no clock or reset port, every input bit accounted for, every listed value 0/1.
Anything else returns ``None`` and the caller falls back to the model bench.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cxd_pipeline import interface, tables

SEQUENTIAL_NAMES = {"clk", "clock", "clk_i", "reset", "rst", "rstn", "rst_n", "resetn"}
VAR = re.compile(r"([A-Za-z_]\w*)(?:\[(\d+)\])?")
ROW_LIMIT = 512


@dataclass(frozen=True)
class Bench:
    text: str
    rows: int
    detail: str


def _split_vars(text: str) -> list[str] | None:
    """``bc`` -> ['b','c']; ``x[2]x[3]`` -> ['x[2]','x[3]']; anything else -> None."""
    compact = (text or "").replace(" ", "")
    if not compact:
        return None
    if compact.isalpha():
        return list(compact)
    parts = VAR.findall(compact)
    if parts and "".join(f"{name}[{index}]" for name, index in parts) == compact:
        return [f"{name}[{index}]" for name, index in parts]
    return None


def _slots(parsed: tables.TableParse,
           inputs: list[interface.Port]) -> list[tuple[str, int]] | None:
    """Input signals in the order the mapping key lists their bits, MSB first."""
    if parsed.kind == "kmap":
        row = _split_vars(parsed.columns[0] if parsed.columns else "")
        column = _split_vars(parsed.columns[1] if len(parsed.columns) > 1 else "")
        if row is None and column is None:
            return None
        names = (row or []) + (column or [])
        by_name = {port.name: port for port in inputs}
        # A K-map column label such as `x[2]` addresses one bit of a vector.
        # Driving that from a bench means composing values per bit; refuse
        # rather than emit something subtly wrong.
        if any(name not in by_name or by_name[name].width != 1 for name in names):
            return None
        if len(names) != len(inputs):
            return None
        return [(name, 1) for name in names]

    if parsed.kind == "truth":
        header = parsed.columns[:-1] if parsed.columns else []
        by_name = {port.name: port for port in inputs}
        named = bool(header) and not (header[0] == "row" and len(header) == 2)
        if named:
            if len(header) != len(inputs) or not all(name in by_name for name in header):
                return None      # columns name signals this design does not have
            return [(name, by_name[name].width) for name in header]
        # Grid truth table without named columns: the key follows the port order.
        return [(port.name, port.width) for port in inputs]

    return None


def _expected(values: dict, outputs: list[interface.Port]) -> int | None:
    if not isinstance(values, dict) or not values:
        return None
    if len(outputs) == 1:
        value = next(iter(values.values()))
    else:
        named = [values[port.name] for port in outputs if values.get(port.name) is not None]
        if len(named) != 1:
            return None
        value = named[0]
    token = str(value).strip().lower()
    return int(token, 2) if token in {"0", "1"} else None


def build(spec: str, ports: tuple[interface.Port, ...], *, top: str = "TopModule") -> Bench | None:
    """A bench that checks every row of the prompt's table, or ``None``."""
    if not ports:
        return None
    inputs = [port for port in ports if port.direction == "input"]
    outputs = [port for port in ports if port.direction == "output"]
    if not inputs or not outputs:
        return None
    if any(port.name.lower() in SEQUENTIAL_NAMES for port in ports):
        return None

    parsed = tables.parse_table(spec, [port.name for port in inputs],
                                [port.name for port in outputs])
    if parsed.kind not in {"kmap", "truth"} or parsed.stateful or not parsed.mapping:
        return None
    slots = _slots(parsed, inputs)
    if not slots:
        return None
    width = sum(size for _, size in slots)
    if width > 16:
        return None

    rows: list[tuple[str, int]] = []
    for key, values in parsed.mapping.items():
        if len(key) != width or any(bit not in "01" for bit in key):
            continue          # don't-care or malformed row: nothing to check
        value = _expected(values, outputs)
        if value is None:
            continue
        rows.append((key, value))
        if len(rows) >= ROW_LIMIT:
            break
    if not rows:
        return None

    return Bench(text=_render(rows, slots, outputs, top), rows=len(rows),
                 detail=f"{parsed.kind}, {len(rows)} rows, {width} input bits")


def _decl(name: str, size: int) -> str:
    return f"  logic {name};" if size == 1 else f"  logic [{size - 1}:0] {name};"


def _render(rows: list[tuple[str, int]],
            slots: list[tuple[str, int]],
            outputs: list[interface.Port],
            top: str) -> str:
    lines = ["`timescale 1ps/1ps", "module tb();"]
    for name, size in slots:
        lines.append(_decl(name, size))
    for port in outputs:
        lines.append(_decl(port.name, port.width))
    lines.append("  integer errors;")

    connections = [f".{port.name}({port.name})" for port in outputs]
    connections += [f".{name}({name})" for name, _ in slots]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")

    lines.append("  initial begin")
    lines.append("    errors = 0;")
    for key, value in rows:
        offset = 0
        assignments = []
        for name, size in slots:
            bits = key[offset:offset + size]
            offset += size
            assignments.append(f"{name} = {size}'d{int(bits, 2)};")
        lines.append("    " + " ".join(assignments))
        lines.append("    #1;")
        for port in outputs:
            lines.append(f"    if ({port.name} !== {port.width}'d{value}) begin")
            lines.append(f'      $display("MISMATCH t=%0t signal={port.name} '
                         f'expected=%0d actual=%0d", $time, {port.width}\'d{value}, {port.name});')
            lines.append("      errors = errors + 1;")
            lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def from_kmap(spec, ports: tuple[interface.Port, ...], *, top: str = "TopModule") -> str:
    """A bench built from a checked K-map: one stimulus per cell.

    The module and this bench come from the same map, so a mismatch here means
    the synthesis is wrong, not the design. The grader's own bench is still the
    only authority on whether the map was read correctly.
    """
    from cxd_pipeline import kmap as kmap_model
    cases = [(values, {spec.output: value})
             for values, value in kmap_model.cases(spec, ports)]
    inputs = [port for port in ports if port.direction == "input"]
    outputs = [port for port in ports
               if port.direction == "output" and port.name == spec.output]
    return render_cases(cases, inputs, outputs, top)


def render_cases(cases: list[tuple[dict[str, int], dict[str, int]]],
                 inputs: list[interface.Port],
                 outputs: list[interface.Port],
                 top: str = "TopModule") -> str:
    """Drive whole signals per case; compare every output that the case sets."""
    lines = ["`timescale 1ps/1ps", "module tb();"]
    for port in inputs + outputs:
        lines.append(_decl(port.name, port.width))
    lines.append("  integer errors;")
    connections = [f".{port.name}({port.name})" for port in inputs + outputs]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append("  initial begin")
    lines.append("    errors = 0;")
    for values, expected in cases:
        assignments = " ".join(
            f"{port.name} = {port.width}'d{values.get(port.name, 0)};" for port in inputs)
        lines.append("    " + assignments)
        lines.append("    #1;")
        for port in outputs:
            want = expected.get(port.name, 0)
            lines.append(f"    if ({port.name} !== {port.width}'d{want}) begin")
            lines.append(f'      $display("MISMATCH t=%0t signal={port.name} '
                         f'expected=%0d actual=%0d", $time, {port.width}\'d{want}, {port.name});')
            lines.append("      errors = errors + 1;")
            lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
