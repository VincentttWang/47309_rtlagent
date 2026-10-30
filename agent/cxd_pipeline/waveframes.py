"""Waveform problems: frames in, a state machine out.

A timing diagram is a trace, and a trace is one path through a state machine.
Read as a table it invites hard-coding the sequence; read as frames it gives
edges. One row per time step, one edge per rising clock, and the output vector
of a frame is the state that frame is in — provided the circuit exposes enough
state in its outputs.

    t:   5    15    25    35
    a:   0     0     0     1
    q:   x     1     1     1
                \\____/  q holds while a=0
                        \\__  a=1 drops it

Two frames with the same outputs but different successors mean the outputs do
not hold the state (a hidden register, or a Mealy output), and the derivation is
refused rather than guessed.

Unobserved (state, input) pairs have no evidence. They default to "stay", the
only choice that invents nothing, and the count is reported so a mostly-invented
machine gets rejected.
"""
from __future__ import annotations

from dataclasses import dataclass

from cxd_pipeline import boolmin, interface

CLOCK = {"clk", "clock", "clk_i", "clock_i"}
UNKNOWN = {-1}


@dataclass
class Frames:
    step: int
    clock: tuple[int, ...]
    values: dict[str, tuple[int, ...]]      # every non-clock port, row by row
    quote: str = ""

    def rising(self) -> list[int]:
        return [index for index in range(1, len(self.clock))
                if self.clock[index] == 1 and self.clock[index - 1] == 0]

    def summary(self) -> str:
        rows = len(self.clock) or (len(next(iter(self.values.values())))
                                   if self.values else 0)
        return (f"{rows} rows, step {self.step}ns, {len(self.rising())} rising "
                f"edges, {len(self.values)} signals")


@dataclass
class WaveMachine:
    states: list[tuple[int, ...]]           # output vector per state
    codes: dict[tuple[int, ...], int]
    transitions: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[int, ...]]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    missing: int
    coverage: float
    quote: str = ""

    def summary(self) -> str:
        return (f"{len(self.states)} states, {len(self.transitions)} edges, "
                f"coverage {self.coverage:.0%}, {self.missing} assumed")


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[Frames | None, list[str]]:
    from cxd_pipeline.kmap import quote_appears

    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    if str(payload.get("kind", "")).strip().lower() != "waveform":
        return None, [f"kind is {payload.get('kind')!r}, not a waveform"]

    problems: list[str] = []
    quote = str(payload.get("quote") or "")
    if not quote_appears(quote, prompt):
        problems.append("the quoted waveform does not appear in the problem")

    try:
        stamps = [int(item) for item in payload.get("time") or ()]
    except (TypeError, ValueError):
        return None, ["time column is not numeric"]
    if len(stamps) < 3:
        problems.append("fewer than three rows")
    elif stamps != sorted(stamps) or len(set(stamps)) != len(stamps):
        problems.append("time does not increase strictly")
    else:
        steps = {b - a for a, b in zip(stamps, stamps[1:])}
        if len(steps) != 1:
            problems.append(f"time step is not uniform: {sorted(steps)}")

    clock = str(payload.get("clock") or "").strip()
    if clock not in {port.name for port in ports if port.direction == "input"}:
        problems.append(f"clock {clock!r} is not an input port")

    values: dict[str, tuple[int, ...]] = {}
    for port in ports:
        if port.name == clock or port.direction == "inout":
            continue
        column = payload.get(port.name)
        if not isinstance(column, list) or len(column) != len(stamps):
            problems.append(f"column {port.name!r} is missing or misaligned")
            continue
        cleaned = []
        for item in column:
            text = str(item).strip().lower()
            if text in {"x", "z", "-", "?"}:
                cleaned.append(-1)
            elif text in {"0", "1"}:
                cleaned.append(int(text))
            else:
                problems.append(f"column {port.name!r} has value {item!r}")
                cleaned.append(-1)
        values[port.name] = tuple(cleaned)

    column = payload.get(clock)
    if not isinstance(column, list) or len(column) != len(stamps):
        problems.append("the clock column is missing or misaligned")
        clock_values: tuple[int, ...] = ()
    else:
        clock_values = tuple(1 if str(item).strip() in {"1", "true"} else 0
                             for item in column)

    if problems:
        return None, problems[:6]
    return Frames(step=stamps[1] - stamps[0], clock=clock_values, values=values,
                  quote=quote), []


def _input_widths(machine_inputs: tuple[str, ...],
                  ports: tuple[interface.Port, ...]) -> list[int]:
    by_name = {port.name: port.width for port in ports}
    return [by_name[name] for name in machine_inputs]


def derive(frames: Frames, ports: tuple[interface.Port, ...]
           ) -> tuple[WaveMachine | None, list[str]]:
    clock = next((port.name for port in ports
                  if port.direction == "input" and port.name.lower() in CLOCK), "")
    inputs = tuple(port.name for port in ports
                   if port.direction == "input" and port.name != clock)
    outputs = tuple(port.name for port in ports if port.direction == "output")
    if not inputs or not outputs:
        return None, ["a waveform machine needs one input and one output at least"]
    edges = frames.rising()
    if len(edges) < 3:
        return None, ["fewer than three rising edges"]

    def vector(index: int, names: tuple[str, ...]) -> tuple[int, ...] | None:
        row = tuple(frames.values[name][index] for name in names)
        return None if any(value in UNKNOWN for value in row) else row

    observed: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[int, ...]] = {}
    conflicts = 0
    for previous, following in zip(edges, edges[1:]):
        current = vector(previous, outputs)
        stimulus = vector(previous, inputs)
        target = vector(following, outputs)
        if current is None or stimulus is None or target is None:
            continue
        key = (current, stimulus)
        if key in observed and observed[key] != target:
            conflicts += 1
            continue
        observed[key] = target
    if conflicts:
        return None, [f"{conflicts} (state, input) pairs go different ways: the outputs "
                      f"do not hold the state"]
    if not observed:
        return None, ["no complete transition in the trace"]

    found: set[tuple[int, ...]] = set()
    for (current, _), target in observed.items():
        found.add(current)
        found.add(target)
    # Sorted, so state 0 is the all-zero output vector: the encoding is free,
    # but a stable one keeps the emitted equations readable.
    states = sorted(found)
    codes = {state: index for index, state in enumerate(states)}

    widths = _input_widths(inputs, ports)
    combos = _combos(widths)
    missing = 0
    transitions: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[int, ...]] = {}
    for state in states:
        for stimulus in combos:
            if (state, stimulus) in observed:
                transitions[(state, stimulus)] = observed[(state, stimulus)]
            else:
                transitions[(state, stimulus)] = state     # no evidence: stay
                missing += 1
    coverage = 1 - missing / max(1, len(transitions))
    if coverage < 0.5:
        return None, [f"only {coverage:.0%} of the transition table is observed"]
    return WaveMachine(states=states, codes=codes, transitions=transitions,
                       inputs=inputs, outputs=outputs, missing=missing,
                       coverage=coverage, quote=frames.quote), []


def _combos(widths: list[int]) -> list[tuple[int, ...]]:
    total = sum(widths)
    rows = []
    for index in range(1 << total):
        values, cursor = [], total
        for size in widths:
            cursor -= size
            values.append((index >> cursor) & ((1 << size) - 1))
        rows.append(tuple(values))
    return rows


def _names(machine: WaveMachine, widths: list[int], width: int) -> list[str]:
    names = [f"state[{bit}]" for bit in range(width - 1, -1, -1)]
    for name, size in zip(machine.inputs, widths):
        names += [name if size == 1 else f"{name}[{bit}]" for bit in range(size - 1, -1, -1)]
    return names


def _minimise(ones: set[int], dont_cares: set[int], names: list[str]) -> str:
    size = len(names)
    if not ones:
        return "1'b0"
    if len(ones) + len(dont_cares) >= (1 << size):
        return "1'b1"
    primes = boolmin.prime_implicants(ones, dont_cares, size)
    cover = boolmin.minimum_cover(primes, ones, size)
    return " | ".join(boolmin.render(item, names) for item in cover) if cover else "1'b0"


def equations(machine: WaveMachine, ports: tuple[interface.Port, ...]) -> dict[str, str]:
    """next[k] and each output, minimised over (state, inputs)."""
    width = max(1, (len(machine.states) - 1).bit_length())
    widths = _input_widths(machine.inputs, ports)
    input_bits = sum(widths)
    names = _names(machine, widths, width)

    rows: dict[int, int] = {}
    for (state, stimulus), target in machine.transitions.items():
        low = 0
        for value, size in zip(stimulus, widths):
            low = (low << size) | value
        rows[(machine.codes[state] << input_bits) | low] = machine.codes[target]

    out: dict[str, str] = {}
    for bit in range(width):
        ones = {index for index, code in rows.items() if (code >> bit) & 1}
        out[f"next[{bit}]"] = _minimise(ones, set(), names)
    for position, name in enumerate(machine.outputs):
        block: set[int] = set()
        for state in machine.states:
            if state[position]:
                block |= {(machine.codes[state] << input_bits) | low
                          for low in range(1 << input_bits)}
        out[name] = _minimise(block, set(), names)
    return out


def module(machine: WaveMachine, ports: tuple[interface.Port, ...],
           top: str = "TopModule") -> str:
    table = equations(machine, ports)
    if not table:
        return ""
    width = max(1, (len(machine.states) - 1).bit_length())
    clock = next(port.name for port in ports
                 if port.direction == "input" and port.name.lower() in CLOCK)
    lines = [interface.canonical(ports, top),
             f"  logic [{width - 1}:0] state, next;",
             f"  always_ff @(posedge {clock}) state <= next;"]
    for bit in range(width):
        lines.append(f"  assign next[{bit}] = {table[f'next[{bit}]']};")
    for name in machine.outputs:
        lines.append(f"  assign {name} = {table[name]};")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def bench(machine: WaveMachine, frames: Frames, ports: tuple[interface.Port, ...], *,
          top: str = "TopModule") -> str:
    """Replay the trace: one stimulus per rising edge, compare the recorded outputs."""
    clock = next(port.name for port in ports
                 if port.direction == "input" and port.name.lower() in CLOCK)
    data = [port for port in ports if port.direction == "input" and port.name != clock]
    outs = [port for port in ports if port.direction == "output"]
    lines = ["`timescale 1ps/1ps", "module tb();", f"  logic {clock};"]
    for port in data + outs:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};" if port.width > 1
                     else f"  logic {port.name};")
    lines.append("  integer errors;")
    connections = [f".{port.name}({port.name})" for port in ports
                   if port.direction in {"input", "output"}]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append(f"  always #5 {clock} = ~{clock};")
    lines.append("  initial begin")
    lines.append(f"    {clock} = 0;")
    for port in data:
        lines.append(f"    {port.name} = {port.width}'d0;")
    lines.append("    errors = 0;")
    for index in frames.rising():
        stimulus = [f"{port.name} = {port.width}'d{frames.values[port.name][index]};"
                    for port in data if frames.values[port.name][index] >= 0]
        if stimulus:
            lines.append("    " + " ".join(stimulus))
        lines.append(f"    @(posedge {clock}); #1;")
        for port in outs:
            expected = frames.values[port.name][index]
            if expected < 0:
                continue
            lines.append(f"    if ({port.name} !== {port.width}'d{expected}) begin")
            lines.append(f'      $display("MISMATCH t=%0t signal={port.name} '
                         f'expected=%0d actual=%0d", $time, {port.width}\'d{expected}, {port.name});')
            lines.append("      errors = errors + 1;")
            lines.append("    end")
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
