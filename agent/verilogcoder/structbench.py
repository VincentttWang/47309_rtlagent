"""A bench that asserts only what can be asserted without knowing the answer.

A model that cannot solve the problem cannot write an oracle for it either: the
expected values it invents are its own misunderstanding, restated. So this bench
does not invent any. It drives the interface and asserts the one thing that is
true regardless of the answer — an output must never be X:

* combinational: every input combination (or a sample when the space is large);
* sequential: a reset pulse, then clocked cycles with varied inputs.

That catches undriven ports, missing assignments and latches. It cannot tell a
right design from a wrong one, and it never claims to. A pass here means "the
design responds", which is worth knowing before delivering it as verified.
"""
from __future__ import annotations

import random

from verilogcoder import interface

CLOCK = {"clk", "clock", "clk_i", "clock_i"}


def _is_reset(port: interface.Port) -> bool:
    return port.name.lower().startswith(("reset", "rst", "areset"))


def build(ports: tuple[interface.Port, ...], top: str = "TopModule") -> str:
    inputs = [port for port in ports if port.direction == "input"]
    outputs = [port for port in ports if port.direction == "output"]
    if not inputs or not outputs:
        return ""
    clock = next((port for port in inputs if port.name.lower() in CLOCK), None)
    reset = next((port for port in inputs if _is_reset(port)), None)
    data = [port for port in inputs if port is not clock and port is not reset]

    lines = ["`timescale 1ps/1ps", "module tb();"]
    for port in inputs + outputs:
        lines.append(f"  logic [{port.width - 1}:0] {port.name};" if port.width > 1
                     else f"  logic {port.name};")
    lines.append("  integer errors;")
    connections = [f".{port.name}({port.name})" for port in inputs + outputs]
    lines.append(f"  {top} dut (" + ", ".join(connections) + ");")
    if clock:
        lines.append(f"  always #5 {clock.name} = ~{clock.name};")

    def checks() -> list[str]:
        block = []
        for port in outputs:
            block.append(f"    if ({port.name} === 1'bx) begin")
            block.append(f'      $display("MISMATCH t=%0t signal={port.name} '
                         f'expected=known actual=x", $time);')
            block.append("      errors = errors + 1;")
            block.append("    end")
        return block

    lines.append("  initial begin")
    lines.append("    errors = 0;")
    if clock:
        lines.append(f"    {clock.name} = 0;")
    if reset:
        level = "0" if reset.name.lower().endswith("n") else "1"
        lines.append(f"    {reset.name} = {level};")
    for port in data:
        lines.append(f"    {port.name} = {port.width}'d0;")
    if clock:
        for _ in range(2):
            lines.append(f"    @(posedge {clock.name}); #1;")
        if reset:
            level = "1" if reset.name.lower().endswith("n") else "0"
            lines.append(f"    {reset.name} = {level};")
        rng = random.Random(11)
        for _ in range(16):
            assignments = " ".join(f"{port.name} = {port.width}'d{rng.randrange(1 << port.width)};"
                                   for port in data)
            if assignments:
                lines.append("    " + assignments)
            lines.append(f"    @(posedge {clock.name}); #1;")
            lines += checks()
    else:
        width = sum(port.width for port in data)
        total = 1 << width
        if total <= 256:
            combos = range(total)
        else:
            rng = random.Random(11)
            combos = [rng.randrange(total) for _ in range(64)]
        for value in combos:
            assignments, cursor = [], width
            for port in data:
                cursor -= port.width
                part = (value >> cursor) & ((1 << port.width) - 1)
                assignments.append(f"{port.name} = {port.width}'d{part};")
            lines.append("    " + " ".join(assignments))
            lines.append("    #1;")
            lines += checks()
    lines.append('    if (errors == 0) $display("TEST PASSED");')
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
