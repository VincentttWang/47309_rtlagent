"""Finite state machine: a checked state table in, RTL out.

Same split as the K-map path: the model transcribes the diagram or table, the
rules check it, and the RTL is generated from it. The checks are stricter here
because a state machine has semantics a grid does not:

* every state must define a next state for every combination of the inputs it
  tests — a missing edge is a guess, not a table;
* the reset state, its style (sync/async) and its polarity must be stated in
  the problem, not assumed;
* the output is per-state (Moore). Mealy is refused for now: its output timing
  is easy to get subtly wrong and none of the current table problems need it.
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass

from verilogcoder import interface

CLOCK = {"clk", "clock", "clk_i", "clock_i"}
RESET = {"reset", "rst", "rst_n", "resetn", "reset_n"}
STATE_NAME = re.compile(r"[^A-Za-z0-9_]")


@dataclass
class Fsm:
    states: tuple[str, ...]
    reset_state: str
    reset_style: str            # sync | async
    reset_level: str            # high | low
    inputs: tuple[str, ...]
    transitions: dict[tuple[str, tuple[int, ...]], str]
    outputs: dict[str, dict[str, int]]     # state -> {port: value}
    quote: str = ""

    @property
    def clock(self) -> str:
        return self._clock

    @property
    def reset(self) -> str:
        return self._reset

    _clock: str = ""
    _reset: str = ""

    def summary(self) -> str:
        return (f"{len(self.states)} states, {len(self.transitions)} edges, "
                f"{'sync' if self.reset_style == 'sync' else 'async'} reset")


def quote_has_table(quote: str) -> bool:
    """Only a shown diagram or a shown table may drive this path."""
    if "-->" in (quote or ""):
        return True
    return any(line.count("|") >= 2 for line in (quote or "").splitlines())


def _roles(ports: tuple[interface.Port, ...]) -> tuple[str, str]:
    clock = next((port.name for port in ports
                  if port.direction == "input" and port.name.lower() in CLOCK), "")
    reset = next((port.name for port in ports
                  if port.direction == "input" and port.name.lower() in RESET), "")
    return clock, reset


def _combo_values(inputs: tuple[interface.Port, ...]) -> list[tuple[int, ...]]:
    width = sum(port.width for port in inputs)
    values = []
    for index in range(1 << width):
        row, cursor = [], 0
        for port in inputs:
            chunk = (index >> (width - cursor - port.width)) & ((1 << port.width) - 1)
            row.append(chunk)
            cursor += port.width
        values.append(tuple(row))
    return values


def parse(payload: dict, ports: tuple[interface.Port, ...],
          prompt: str) -> tuple[Fsm | None, list[str]]:
    from verilogcoder.kmap import quote_appears

    if not isinstance(payload, dict):
        return None, ["response is not a JSON object"]
    if str(payload.get("kind", "")).lower() != "fsm":
        return None, [f"kind is {payload.get('kind')!r}, not a state machine"]

    problems: list[str] = []
    quote = str(payload.get("quote") or "")
    if not quote_appears(quote, prompt):
        problems.append("the quoted diagram/table does not appear in the problem")
    elif not quote_has_table(quote):
        problems.append("the quote contains neither a state diagram nor a state table")

    states = tuple(str(item).strip() for item in payload.get("states") or ()
                   if str(item).strip())
    if not states:
        problems.append("states are missing")
    if len(set(states)) != len(states):
        problems.append("states repeat")

    reset_state = str(payload.get("reset_state") or "").strip()
    if reset_state not in states:
        problems.append(f"reset_state {reset_state!r} is not one of the states")
    style = str(payload.get("reset_style") or "").strip().lower()
    level = str(payload.get("reset_level") or "").strip().lower()
    if style not in {"sync", "async"}:
        problems.append("reset_style is not stated in the problem (sync/async)")
    if level not in {"high", "low"}:
        problems.append("reset_level is not stated in the problem (high/low)")

    if payload.get("moore") is not True:
        problems.append("only Moore machines are supported")

    clock, reset = _roles(ports)
    if not clock:
        problems.append("the design has no clock port")
    if not reset:
        problems.append("the design has no reset port")

    by_name = {port.name: port for port in ports if port.direction == "input"}
    names = tuple(str(item).strip() for item in payload.get("inputs") or ())
    if not names:
        problems.append("inputs are missing")
    if set(names) & {clock, reset}:
        problems.append("inputs must not include the clock or reset")
    inputs = tuple(by_name[name] for name in names
                   if name in by_name and name not in {clock, reset})
    if len(inputs) != len(names):
        problems.append("inputs contain names that are not data input ports")

    transitions: dict[tuple[str, tuple[int, ...]], str] = {}
    if inputs and states:
        expected = _combo_values(inputs)
        for state in states:
            seen: set[tuple[int, ...]] = set()
            for edge in payload.get("transitions") or ():
                if str(edge.get("from", "")).strip() != state:
                    continue
                condition = edge.get("when")
                if not isinstance(condition, dict):
                    problems.append(f"transition from {state} has no 'when'")
                    continue
                if set(condition) != set(names):
                    problems.append(f"transition from {state} does not test every input")
                    continue
                values = tuple(int(condition[name]) for name in names)
                if values in seen:
                    problems.append(f"state {state} has two edges for {values}")
                seen.add(values)
                target = str(edge.get("to", "")).strip()
                if target not in states:
                    problems.append(f"transition from {state} goes to unknown {target!r}")
                    continue
                transitions[(state, values)] = target
            if seen != set(expected):
                problems.append(f"state {state} does not define every input combination")

    outputs: dict[str, dict[str, int]] = {}
    output_ports = [port for port in ports if port.direction == "output"]
    state_outputs = payload.get("state_outputs")
    if not isinstance(state_outputs, dict):
        problems.append("state_outputs are missing")
    else:
        for state in states:
            values = state_outputs.get(state)
            if not isinstance(values, dict):
                problems.append(f"state {state} has no output")
                continue
            row = {}
            for port in output_ports:
                if port.name not in values:
                    problems.append(f"state {state} does not set {port.name}")
                    continue
                number = int(values[port.name])
                if not 0 <= number < (1 << port.width):
                    problems.append(f"state {state} output {port.name}={number} does not fit")
                    continue
                row[port.name] = number
            outputs[state] = row

    if problems:
        return None, problems[:8]
    machine = Fsm(states=states, reset_state=reset_state, reset_style=style,
                  reset_level=level, inputs=names, transitions=transitions,
                  outputs=outputs, quote=quote)
    machine._clock, machine._reset = clock, reset
    return machine, []


def _state_id(state: str) -> str:
    return "S_" + STATE_NAME.sub("_", state)


def _width(machine: Fsm) -> int:
    return max(1, math.ceil(math.log2(max(2, len(machine.states)))))


def _condition(name: str, width: int, value: int) -> str:
    return f"{name}" if width == 1 and value == 1 else f"{name} == {width}'d{value}"


def module(machine: Fsm, ports: tuple[interface.Port, ...], top: str = "TopModule") -> str:
    width = _width(machine)
    lines = [interface.canonical(ports, top)]
    for index, state in enumerate(machine.states):
        lines.append(f"  localparam logic [{width - 1}:0] {_state_id(state)} = "
                     f"{width}'d{index};")
    lines.append(f"  logic [{width - 1}:0] state, next;")
    lines.append("")

    edge = "posedge" if machine.reset_level == "high" else "negedge"
    if machine.reset_style == "async":
        sensitivity = f"posedge {machine.clock} or {edge} {machine.reset}"
    else:
        sensitivity = f"posedge {machine.clock}"
    condition = machine.reset if machine.reset_level == "high" else f"!{machine.reset}"
    lines.append(f"  always_ff @({sensitivity}) begin")
    lines.append(f"    if ({condition}) state <= {_state_id(machine.reset_state)};")
    lines.append("    else state <= next;")
    lines.append("  end")
    lines.append("")

    lines.append("  always_comb begin")
    lines.append("    next = state;")
    lines.append("    case (state)")
    widths = {name: next(p.width for p in ports
                         if p.direction == "input" and p.name == name)
              for name in machine.inputs}
    for state in machine.states:
        lines.append(f"      {_state_id(state)}: begin")
        edges = {values: target for (source, values), target
                 in machine.transitions.items() if source == state}
        first = True
        for values, target in sorted(edges.items()):
            keyword = "if" if first else "else if"
            guard = " && ".join(_condition(name, widths[name], value)
                                for name, value in zip(machine.inputs, values))
            lines.append(f"        {keyword} ({guard}) next = {_state_id(target)};")
            first = False
        lines.append("      end")
    lines.append(f"      default: next = {_state_id(machine.reset_state)};")
    lines.append("    endcase")
    lines.append("  end")
    lines.append("")

    lines.append("  always_comb begin")
    lines.append("    case (state)")
    for state in machine.states:
        assignments = " ".join(f"{name} = {next(p.width for p in ports if p.name == name)}'d{value};"
                               for name, value in machine.outputs[state].items())
        lines.append(f"      {_state_id(state)}: {assignments}")
    defaults = " ".join(f"{port.name} = {port.width}'d0;" for port in ports
                        if port.direction == "output")
    lines.append(f"      default: {defaults}")
    lines.append("    endcase")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def bench(machine: Fsm, ports: tuple[interface.Port, ...], *, top: str = "TopModule",
          cycles: int = 60) -> str:
    """Drive a deterministic input sequence and check the output after each edge."""
    widths = [next(port.width for port in ports
                   if port.direction == "input" and port.name == name)
              for name in machine.inputs]
    rng = random.Random(7)
    out_ports = [port for port in ports if port.direction == "output"]
    lines = ["`timescale 1ps/1ps", "module tb();",
             f"  logic {machine.clock};", f"  logic {machine.reset};"]
    for name, width in zip(machine.inputs, widths):
        lines.append(f"  logic [{width - 1}:0] {name};" if width > 1 else f"  logic {name};")
    for port in out_ports:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};" if port.width > 1
                     else f"  logic {port.name};")
    lines.append("  integer errors;")
    connections = [f".{p.name}({p.name})" for p in ports if p.direction == "input"]
    connections += [f".{p.name}({p.name})" for p in out_ports]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    lines.append(f"  always #5 {machine.clock} = ~{machine.clock};")
    lines.append("  initial begin")
    lines.append(f"    {machine.clock} = 0; {machine.reset} = "
                 f"{1 if machine.reset_level == 'high' else 0};")
    for name, width in zip(machine.inputs, widths):
        lines.append(f"    {name} = {width}'d0;")
    lines.append("    errors = 0;")
    lines.append(f"    @(posedge {machine.clock}); #1;")
    lines.append(f"    {machine.reset} = {0 if machine.reset_level == 'high' else 1};")

    state = machine.reset_state
    for _ in range(cycles):
        values = [rng.randrange(1 << width) for width in widths]
        assignments = " ".join(f"{name} = {width}'d{value};"
                               for name, width, value in zip(machine.inputs, widths, values))
        lines.append("    " + assignments)
        lines.append(f"    @(posedge {machine.clock}); #1;")
        state = machine.transitions[(state, tuple(values))]
        for port in out_ports:
            expected = machine.outputs[state].get(port.name, 0)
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
