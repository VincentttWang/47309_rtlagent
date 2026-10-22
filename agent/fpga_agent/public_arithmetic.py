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


def signed_addition_scenarios(contract, prompt):
    """Conventional arithmetic probes, NOT a public semantic certificate.

    Use the shared history format so a failed expectation can be adjudicated
    against the current specification without showing RTL or the old answer.
    """
    facts = signed_addition_contract(contract, prompt)
    if facts is None:
        return None
    inputs, result, flag, width = facts
    points = list(signed_addition_points(width))
    sign, mask = 1 << (width-1), (1 << width)-1
    boundary = {0, 1, sign-1, sign, mask}
    selected = [p for p in points if p[0] in boundary and p[1] in boundary]
    # Existing driver limits: three traces, twenty-four steps each. Prefer sign
    # boundaries, then spread remaining probes across the operand domain.
    for i in range(72):
        point = points[i*(len(points)-1)//71]
        if point not in selected:
            selected.append(point)
    selected = selected[:72]
    declarations = list(re.finditer(r'^\s*-\s*(?:input|output)\s+\w+[^\n]*', prompt, re.M))
    quote = prompt[declarations[-1].end():].strip() if declarations else prompt.strip()
    # Large unrelated specifications should not turn this narrow probe into a
    # giant evidence packet. Abstain; leave the legacy advisory probe available.
    if not quote or len(quote) > 1600:
        return None
    steps = [dict(inputs={inputs[0].name: a, inputs[1].name: b}, phase='settled', cycles=0,
                  expect={result.name: value, flag.name: overflow}, spec_quote=quote)
             for a, b, value, overflow in selected]
    return dict(schema_version=1, supported=True,
                traces=[dict(name=f'arithmetic_probe_{i//24}', steps=steps[i:i+24])
                        for i in range(0, len(steps), 24)],
                limitations=['Conventional addition/overflow proposal; modified public output behavior may invalidate expectations.',
                             'Bounded probes; not complete specification coverage.'])


def addition_result_evidence(contract, prompt):
    """Bind only the sum obligation; never borrow authority for a flag output.

    Consume an entire unqualified addition clause or literal equation. Other
    wording remains advisory and can use the normal failed-point review.
    """
    from fpga_agent.rtl_checks import BUG_FIX_REQUEST
    if BUG_FIX_REQUEST.search(prompt):
        return {}
    facts = signed_addition_contract(contract, prompt)
    if facts is None:
        return {}
    inputs, result, _, _ = facts
    a, b = [re.escape(p.name) for p in inputs]
    target = re.escape(result.name)
    literal = rf'{target}(?:\[\d+:\d+\])?\s*=\s*(?:{a}\s*\+\s*{b}|{b}\s*\+\s*{a})'
    natural = rf'(?:(?:the module|it)\s+should\s+)?add\s+these numbers\s+to produce\s+{target}(?:\[\d+:\d+\])?'
    clauses = list(re.finditer(r'[^.!?\n]+[.!?]?', prompt))
    matches = [m[0] for m in clauses if re.fullmatch(r'\s*(?:'+literal+'|'+natural+r')\s*[.;]?\s*', m[0], re.I)]
    if len(matches) != 1:
        return {}
    # A second definition of the result invalidates local automatic authority.
    rest = prompt.replace(matches[0], '', 1)
    if re.search(rf'\b{target}\b(?:\[[^\]]+\])?\s*(?:=|is\b|should\b|must\b)', rest, re.I):
        return {}
    return {result.name: dict(quote=matches[0].strip(), operation='add_modulo_width',
                              width=result.width, inputs=[p.name for p in inputs],
                              scope='sum_output_only_not_overflow_or_whole_spec')}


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
