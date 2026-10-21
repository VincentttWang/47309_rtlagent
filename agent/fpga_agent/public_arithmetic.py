"""Bounded arithmetic checks from an unambiguous public operation/interface.

Operands and outputs are bound by direction/width, never their spelling or DUT
implementation. Signed overflow is computed with Python integers, not DUT carry.
"""
from __future__ import annotations

import re


def signed_addition_contract(contract, prompt):
    text = re.sub(r'\s+', ' ', prompt)
    inputs = [p for p in contract.ports if p.direction == 'input']
    outputs = [p for p in contract.ports if p.direction == 'output']
    if (contract.clock_ports or contract.reset_ports or len(inputs) != 2 or len(outputs) != 2
            or any(not p.width_known for p in contract.ports)):
        return None
    width = inputs[0].width
    sums = [p for p in outputs if p.width == width]
    flags = [p for p in outputs if p.width == 1]
    if (not 2 <= width <= 64 or inputs[1].width != width
            or len(sums) != 1 or len(flags) != 1):
        return None
    if (not re.search(r"\b(?:signed|2['’]?s\s+complement|two['’]?s\s+complement)\b", text, re.I)
            or not re.search(r'\b(?:add|addition|adder)\b', text, re.I)
            or not re.search(r'\boverflow\b', text, re.I)
            or re.search(r'\b(?:subtract\w*|saturat\w*|unsigned|multiply|pipeline\w*|registered|carry[- ]in|inverted|active[- ]low)\b', text, re.I)):
        return None
    # A separately named flag/result must agree with the unique width role.
    # Do not reinterpret a carry or comparison output as signed overflow.
    if re.search(rf'\b{re.escape(flags[0].name)}\b\s*(?:is|=|indicates?)\s+(?:the\s+)?carry', text, re.I):
        return None
    return inputs, sums[0], flags[0], width


def signed_addition_points(width):
    """Exhaust small domains; otherwise cover sign boundaries and bit carries."""
    mask = (1 << width) - 1
    sign = 1 << (width - 1)
    positions = range(width) if width <= 16 else sorted({0, 1, width // 2, width - 2, width - 1})
    values = (range(1 << width) if width <= 4 else sorted({
        0, 1, 2, sign - 2, sign - 1, sign, sign + 1, mask - 1, mask,
        *(1 << i for i in positions), *(mask ^ (1 << i) for i in positions)}))
    # Bounded bit/sign boundaries, never an exponential sweep of large widths.
    for a in values:
        for b in values:
            left = a if a < sign else a - (1 << width)
            right = b if b < sign else b - (1 << width)
            total = left + right
            yield a, b, total & mask, int(not -sign <= total < sign)


def _header(contract):
    lines = ['`timescale 1ns/1ps', 'module fpga_agent_selftest;']
    for p in contract.ports:
        packed = (p.packed_range or f'[{p.width-1}:0]') if p.width > 1 or p.packed_range else ''
        lines.append(f'  logic {packed} {p.name};')
    instance = 'public_dut'
    while instance in {p.name for p in contract.ports}:
        instance += '_'
    lines.append(f'  {contract.design_top} {instance}(' + ','.join(f'.{p.name}({p.name})' for p in contract.ports) + ');')
    return lines


def _failure_flag(contract):
    name = 'public_check_failed'
    while name in {p.name for p in contract.ports}:
        name += '_'
    return name


def signed_addition_testbench(contract, prompt):
    facts = signed_addition_contract(contract, prompt)
    if facts is None:
        return None
    inputs, result, flag, width = facts
    a, b = (p.name for p in inputs)
    failed = _failure_flag(contract)
    lines = _header(contract) + [f'  bit {failed}=0;', '  initial begin']
    count = 0
    for index, (left, right, value, overflow) in enumerate(signed_addition_points(width)):
        condition = f"({result.name} === {width}'d{value} && {flag.name} === 1'b{overflow})"
        lines += [f"    {a}={width}'d{left}; {b}={width}'d{right}; #1;",
            f'    $display("PUBLIC_POINT signed_add {index} %0d", {condition});',
            f"    if ({result.name} !== {width}'d{value} || {flag.name} !== 1'b{overflow}) begin",
            f'      if (!{failed}) $display("SELFTEST_FAIL signed_add {a}={left} {b}={right} expected_sum={value} expected_overflow={overflow} actual_sum=%h actual_overflow=%b", {result.name},{flag.name});',
            f'      {failed}=1;',
            '    end']
        count += 1
    lines += [f'    $display("PUBLIC_POINTS_DONE signed_add {count}");',
              f'    if ({failed}) $display("SELFTEST_DONE with failures"); else $display("SELFTEST_PASS");',
              '    $finish;', '  end', 'endmodule']
    return '\n'.join(lines) + '\n'
