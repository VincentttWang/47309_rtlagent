"""Replay a printed waveform: drive the inputs it shows, check the outputs it shows.

A system problem often describes a multi-cycle protocol in prose and prints one
example trace. Nothing can be derived from the prose without an oracle, but the
trace is data: every column names a port of this module, and the outputs are
given cycle by cycle. 154 (PS/2 three-byte message) is the case that matters —
its trace shows `done` and `out_bytes` for five complete messages, which is a
far stronger check than any sentence the model could turn into an assertion.

The table is read by a script, not by the model, so nothing here can invent a
value the problem does not print.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CLOCK_NAMES = ("clk", "clock", "clk_i", "clock_i")
_TIME = re.compile(r"^\d+(?:\.\d+)?\s*(?:ns|ps|us|ms)?$", re.IGNORECASE)
_HEX = re.compile(r"[a-fA-F]")


@dataclass(frozen=True)
class Trace:
    """A printed waveform: one row per moment, one column per signal."""

    clock: str
    columns: tuple[str, ...]           # signal names, table order
    rows: tuple[tuple[str, ...], ...]  # raw cells, same width as columns
    header: str = ""

    def summary(self) -> str:
        return (f"{len(self.rows)} rows, {len(self.columns)} signals, "
                f"clock {self.clock}")

    def rising(self) -> list[tuple[str, ...]]:
        """Rows whose clock column is high: the moments the outputs are read."""
        index = self.columns.index(self.clock)
        return [row for row in self.rows if row[index].strip() in {"1", "1'b1"}]

    def base(self) -> dict[str, int]:
        """Radix per column: a column with a letter in it is hexadecimal."""
        radix: dict[str, int] = {}
        for index, name in enumerate(self.columns):
            cells = [row[index] for row in self.rows]
            radix[name] = 16 if any(_HEX.search(cell) for cell in cells) else 10
        return radix


def _in_order(short: str, long: str) -> bool:
    """Are the letters of ``short`` a subsequence of ``long``? (rst -> reset)"""
    index = 0
    for char in long:
        if index < len(short) and char == short[index]:
            index += 1
    return index == len(short)


def _resolve(printed: str, names) -> str:
    """The port a printed column names: exact, a unique prefix, or an abbreviation.

    154 prints ``rst`` for the port ``reset`` — not a prefix, because the
    abbreviation keeps the consonants — and ``clk`` for ``clk``. A column that
    matches no port, or matches two, is not something to replay.
    """
    if printed in names:
        return printed
    near = [name for name in names
            if (name.startswith(printed) or printed.startswith(name))
            and min(len(name), len(printed)) >= 2]
    if len(near) == 1:
        return near[0]
    short = [name for name in names
             if len(printed) >= 2 and _in_order(printed.lower(), name.lower())]
    return short[0] if len(short) == 1 else ""


def parse_trace(prompt: str, ports) -> tuple[Trace | None, list[str]]:
    """``(trace, problems)`` — a printed waveform that names only this module.

    Every column has to be a port of the problem: a table that also carries
    signals the module does not have is a protocol illustration (154's own trace
    is the specification; a UART timing sample is not), and replaying it would
    check the wrong thing.
    """
    names = {port.name: port for port in ports}
    lines = [line for line in (prompt or "").splitlines() if "|" not in line]
    header_index = -1
    for index, line in enumerate(lines):
        cells = line.split()
        if len(cells) >= 3 and cells[0].lower() == "time":
            header_index = index
            break
    if header_index < 0:
        return None, ["no time column printed"]
    printed = tuple(lines[header_index].split())
    if printed[0].lower() != "time":
        return None, ["the first column is not time"]
    resolved = [_resolve(name, names) for name in printed[1:]]
    unknown = [name for name, target in zip(printed[1:], resolved) if not target]
    if unknown:
        return None, [f"the trace shows {', '.join(unknown)}, not ports of this module"]
    columns = ("time",) + tuple(resolved)
    clocks = [name for name in columns[1:] if name.lower() in CLOCK_NAMES]
    if not clocks:
        return None, ["the trace has no clock column"]
    rows = []
    for line in lines[header_index + 1:]:
        cells = line.split()
        if not cells or not _TIME.match(cells[0].replace(" ", "")):
            break
        if len(cells) < len(columns):
            cells = cells + ["x"] * (len(columns) - len(cells))
        if len(cells) != len(columns):
            return None, [f"row {cells[0]} has {len(cells)} cells, header has {len(columns)}"]
        rows.append(tuple(cells))
    if len(rows) < 2 * len(clocks) + 2:
        return None, [f"only {len(rows)} rows printed"]
    trace = Trace(clock=clocks[0], columns=columns, rows=tuple(rows),
                  header=lines[header_index])
    if not trace.rising():
        return None, ["the clock never goes high"]
    return trace, []


def _literal(name: str, value: int, width: int) -> str:
    return f"{width}'h{value:x}" if width > 1 else f"1'h{value & 1}"


def _time_of(cell: str) -> float | None:
    match = re.match(r"\s*(\d+(?:\.\d+)?)", cell or "")
    return float(match.group(1)) if match else None


def bench(trace: Trace, ports, top: str = "TopModule") -> str:
    """Drive each input the trace shows, then check every output it prints.

    The row is both the input for the edge it sits on and the output *before*
    that edge: 154 shows ``done`` low at 35ns, the edge that moves the machine
    into DONE, and high at 45ns. Setting the row's inputs and reading the
    outputs in the same instant reproduces what the grader's testbench does —
    blocking drive, then compare, so the compare still sees the state the edge
    is about to leave. A cell of ``x`` is a don't-care: nothing is asserted.
    """
    by_name = {port.name: port for port in ports}
    clock = trace.clock
    signals = [name for name in trace.columns if name != "time"]
    inputs = [name for name in signals
              if name != clock and by_name[name].direction == "input"]
    outputs = [name for name in signals if by_name[name].direction == "output"]
    base = trace.base()
    width = {port.name: port.width for port in ports}

    lines = ["`timescale 1ps/1ps", "module tb();"]
    for name in signals:
        lines.append(f"  logic [{width[name] - 1}:0] {name};" if width[name] > 1
                     else f"  logic {name};")
    lines.append("  integer errors;")
    connections = [f".{name}({name})" for name in signals]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append(f"  initial begin {clock} = 0; forever #5 {clock} = ~{clock}; end")
    lines.append("  initial begin")
    lines.append("    errors = 0;")
    for name in inputs:
        lines.append(f"    {name} = {width[name]}'d0;")

    rows = [(row, _time_of(row[0])) for row in trace.rising()]
    rows = [(row, moment) for row, moment in rows if moment is not None]
    if not rows:
        return ""

    checked = 0
    previous = 0.0
    # The first rising row is the reset edge: drive its inputs (that is what
    # resets the design) but do not compare, because before it the state is x.
    for name in inputs:
        cell = rows[0][0][trace.columns.index(name)].strip()
        if cell.lower() not in {"x", "z", "-"}:
            lines.append(f"    {name} = {width[name]}'h{int(cell, base[name]):x};")
    for row, moment in rows[1:]:
        # A hair before the edge: the inputs of this row are already in place,
        # the state is still the one the edge is about to leave, and no process
        # ordering decides which one the compare sees.
        at = max(moment - 1.0, 0.0)
        delay = at - previous
        if delay > 0:
            lines.append(f"    #{delay:.1f};")
        previous = at
        for name in inputs:
            cell = row[trace.columns.index(name)].strip()
            if cell.lower() in {"x", "z", "-"}:
                continue
            lines.append(f"    {name} = {width[name]}'h{int(cell, base[name]):x};")
        for name in outputs:
            cell = row[trace.columns.index(name)].strip()
            if cell.lower() in {"x", "z", "-"}:
                continue
            want = _literal(name, int(cell, base[name]), width[name])
            lines.append(f"    if ({name} !== {want}) begin")
            lines.append(f'      $display("MISMATCH t=%0t signal={name} '
                         f'expected=%0d actual=%0d", $time, {want}, {name});')
            lines.append("      errors = errors + 1;")
            lines.append("    end")
            checked += 1
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    if not checked:
        return ""
    return "\n".join(lines) + "\n"
