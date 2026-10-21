"""Public-only storage checks. These builders never generate DUT implementations.

Unsupported control, timing, mapping or reset semantics abstain. Tests avoid
asserting unspecified power-up/reset values and history during reset.
"""
from __future__ import annotations

import re
from fpga_agent.design_contract import DesignContract


def _signals(contract: DesignContract, prompt: str):
    polarities = {p.lower() for p in re.findall(r'\bactive[- ](high|low)\b', prompt, re.I)}
    if len(polarities) != 1 or contract.reset_polarity != 'active_' + next(iter(polarities)).lower():
        return None
    if (len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1
        or contract.clock_edge not in {'posedge', 'negedge'}
        or contract.reset_style != 'synchronous'
        or contract.reset_polarity not in {'active_high', 'active_low'}):
        return None
    ports = {p.name: p for p in contract.ports}
    clock, reset = contract.clock_ports[0], contract.reset_ports[0]
    if any(ports[n].width != 1 or ports[n].direction != 'input' for n in (clock, reset)):
        return None
    inputs = [p for p in contract.ports if p.direction == 'input' and p.name not in (clock, reset)]
    outputs = [p for p in contract.ports if p.direction == 'output']
    if len(outputs) != 1 or outputs[0].width < 2:
        return None
    active = 1 if contract.reset_polarity == 'active_high' else 0
    opposite = 'negedge' if contract.clock_edge == 'posedge' else 'posedge'
    return clock, reset, inputs, outputs[0], active, opposite


def _header(contract):
    lines = ['`timescale 1ns/1ps', 'module fpga_agent_selftest;']
    for p in contract.ports:
        typ = 'logic' if p.width == 1 else f'logic [{p.width-1}:0]'
        lines.append(f'  {typ} {p.name};')
    connections = ', '.join(f'.{p.name}({p.name})' for p in contract.ports)
    return lines + [f'  {contract.design_top} dut({connections});']


def reset_duration_contract(contract: DesignContract, prompt: str):
    """Bind a reset-started, finite output interval with an explicit terminal value.

    Only a clock/reset/scalar-output interface is eligible. No trigger, enable,
    power-up value or deassertion-relative timing is inferred from a family name.
    """
    if (len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1
            or contract.clock_edge not in {'posedge', 'negedge'}
            or contract.reset_style not in {'synchronous', 'asynchronous'}
            or contract.reset_polarity not in {'active_high', 'active_low'}
            or len(contract.ports) != 3 or any(p.width != 1 for p in contract.ports)):
        return None
    outputs = [p for p in contract.ports if p.direction == 'output']
    inputs = [p.name for p in contract.ports if p.direction == 'input']
    if len(outputs) != 1 or set(inputs) != set(contract.clock_ports + contract.reset_ports):
        return None
    output = outputs[0].name
    name = re.escape(output)
    words = dict(zip(('one','two','three','four','five','six','seven','eight'), range(1, 9)))
    number = r'\d+|' + '|'.join(words)
    facts = []
    text = prompt.replace('`', '')
    # Newlines are layout only. Sentence scope prevents a reset declaration or
    # an unrelated illustrative duration from supplying the output assertion.
    for sentence in re.split(r'[.!?]', re.sub(r'\s+', ' ', text)):
        if not re.search(rf'\b{name}\b', sentence):
            continue
        for match in re.finditer(rf'\bfor\s+(?:exactly\s+)?({number})\s+(?:clock\s+)?cycles?\b', sentence, re.I):
            before, after = sentence[:match.start()], sentence[match.end():]
            if (not re.search(r'\b(?:when(?:ever)?|on|upon)\b[^.!?]{0,80}\breset\b', before, re.I)
                    or re.search(r'\b(?:deassert\w*|releas\w*|delay\w*|periodic\w*|repeat\w*)\b', sentence, re.I)
                    or re.search(r'\b(?:not|never)\s+(?:assert|deassert)\b', before, re.I)):
                continue
            active = set()
            for level, commands, states in [(1, 'assert', 'high|1|asserted'), (0, 'deassert', 'low|0|deasserted')]:
                if (re.search(rf'\b(?:{commands})\s+{name}\b', before, re.I)
                        or re.search(rf'\b{name}\b\s*(?:(?:is|stays|remains|=)\s*)?(?:{states})\b', before, re.I)):
                    active.add(level)
            terminal = re.search(rf'\b(?:then|thereafter)\s+(?:{name}\s+)?'
                r'(?:(?:is|stays|remains|holds|at)\s+)*(0|1|low|high)\b'
                r'[^.!?]*(?:\bforever\b|\bindefinitely\b|\buntil\b[^.!?]*\breset\b)', after, re.I)
            if len(active) != 1 or terminal is None:
                return None
            length = words.get(match[1].lower(), int(match[1]) if match[1].isdigit() else 0)
            final = int(terminal[1].lower() in {'1', 'high'})
            value = next(iter(active))
            if not 1 <= length <= 64 or final == value:
                return None
            facts.append((length, value, final))
    if not facts or len(set(facts)) != 1:
        return None
    # Do not reinterpret "assert" if the output itself has inverted polarity.
    if re.search(rf'\b{name}\b[^.!?]{{0,30}}\bactive[- ]low\b', prompt, re.I):
        return None
    length, value, final = facts[0]
    return dict(clock=contract.clock_ports[0], reset=contract.reset_ports[0], output=output,
                length=length, active_value=value, terminal_value=final,
                first_cycle='reset_established_state', whole_spec_coverage='not_proven')


def reset_duration_testbench(contract: DesignContract, prompt: str):
    facts = reset_duration_contract(contract, prompt)
    if facts is None:
        return None
    from fpga_agent.public_arithmetic import _header as header, _failure_flag
    clock, reset, output = (facts[k] for k in ('clock', 'reset', 'output'))
    edge = contract.clock_edge
    inactive, active = int(edge == 'negedge'), int(contract.reset_polarity == 'active_high')
    value, final, length = (facts[k] for k in ('active_value', 'terminal_value', 'length'))
    failed = _failure_flag(contract)
    lines = header(contract) + [f'  bit {failed}=0;', '  initial begin',
                              f'    {clock}={inactive}; {reset}={1-active};']
    count, last_expected = 0, None
    def check(expected, label):
        nonlocal count, last_expected
        lines.extend([f'    $display("PUBLIC_POINT reset_duration {count} %0d", ({output} === 1\'b{expected}));',
            f"    if ({output} !== 1'b{expected}) begin",
            f'      if (!{failed}) $display("SELFTEST_FAIL reset_duration {label} output={output} expected={expected} actual=%b", {output});',
            f'      {failed}=1;', '    end'])
        count += 1
        last_expected = expected
    def tick(reset_value, expected, label):
        # Clock is inactive on entry/exit; do not drive inputs on sampling edges.
        lines.extend([f'    {reset}={reset_value}; #2;', f'    {clock}={1-inactive}; #1;'])
        check(expected, label)
        lines.extend([f'    #1; {clock}={inactive}; #1;'])
    def establish():
        lines.append(f'    {reset}={active}; #1;')
        if contract.reset_style == 'asynchronous':
            check(value, 'asynchronous_reset_without_clock')
        elif last_expected is not None:
            check(last_expected, 'synchronous_reset_before_sampling_edge')
        for i in range(3):
            tick(active, value, f'held_reset_edge={i}')
        lines.append(f'    {reset}={1-active}; #1;')
        check(value, 'reset_released_without_edge')
    # Two full intervals separated by a long terminal hold, then restart in
    # mid-interval. A periodic counter and an off-by-one pulse both fail.
    for run in range(2):
        establish()
        for i in range(1, length):
            tick(1-active, value, f'run={run} released_edges={i}')
        for i in range(length, 3*length + 3):
            tick(1-active, final, f'run={run} terminal_released_edges={i}')
    establish()
    for i in range(1, max(1, length // 2)):
        tick(1-active, value, f'interrupted_interval_edge={i}')
    establish()
    for i in range(1, length + 2):
        tick(1-active, value if i < length else final, f'restarted_interval_edge={i}')
    lines += [f'    $display("PUBLIC_POINTS_DONE reset_duration {count}");',
              f'    if ({failed}) $display("SELFTEST_DONE with failures"); else $display("SELFTEST_PASS");',
              '    $finish;', '  end', 'endmodule']
    return '\n'.join(lines) + '\n'


def edge_output_stability_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Check only inter-edge hold, without guessing an unspecified clock edge.

    A public cycle-delayed edge output cannot change while the clock is held
    fixed. This does not establish pulse values, latency or full correctness.
    Both half cycles are checked, so either active-edge implementation is valid.
    """
    if (contract.design_type != 'sequential' or contract.operation != 'edge_detection'
            or len(contract.clock_ports) != 1 or contract.reset_ports
            or any(p.signed or not p.width_known or not p.canonical_indexing for p in contract.ports)):
        return None
    clock = contract.clock_ports[0]
    inputs = [p for p in contract.ports if p.direction == 'input' and p.name != clock]
    outputs = [p for p in contract.ports if p.direction == 'output']
    prose = re.sub(r'\s+', ' ', prompt).lower()
    if (len(inputs) != 1 or len(outputs) != 1 or inputs[0].width != outputs[0].width
            or not 1 <= outputs[0].width <= 256
            or not re.search(r'\boutput\s+(?:bit\s+)?should be set\s+(?:the|one)\s+(?:clock\s+)?cycle after\b', prose)
            or re.search(r'\b(?:asynchronous|capture|sticky|latched|enable)\b', prose)):
        return None
    # A complete pulse checker already covers this invariant when the active
    # clock edge is explicit. Do not add a redundant suite to those tasks.
    if re.search(r'\b(?:positive|rising)[- ]edge triggered\b|\bposedge\s+\w+\b|'
                 r'\b(?:positive|rising) edge of (?:the )?clock\b', prose):
        return None
    data, output, width = inputs[0].name, outputs[0].name, outputs[0].width
    return '\n'.join(_header(contract) + [
        f'  logic [{width-1}:0] snapshot, pattern;',
        '  integer i, points=0; bit violation=0;',
        '  task automatic probe;', f'    input logic [{width-1}:0] value;', '    begin',
        f'      snapshot={output}; {data}=value; #1;',
        '      if (!$isunknown(snapshot)) begin',
        '        points=points+1;',
        f'        if ({output} !== snapshot) begin',
        f'          $display("SELFTEST_FAIL edge_output_stability clock=%b output={output} held=%h actual=%h", {clock},snapshot,{output});',
        '          violation=1;', '        end', '      end', '    end', '  endtask',
        '  initial begin', f"    {clock}=0; {data}='0;",
        f'    repeat(3) begin #2; {clock}=1; #2; {clock}=0; end #1;',
        f'    for(i=0;i<{width};i=i+1) begin',
        "      pattern='0; pattern[i]=1;",
        '      probe(pattern); probe(~pattern);',
        f'      {clock}=1; #1; probe(pattern); probe(~pattern);',
        f'      {clock}=0; #1;', '    end',
        '    if (violation) $display("SELFTEST_DONE with failures");',
        '    else if(points>0) $display("SELFTEST_PASS");',
        '    else $display("SELFTEST_UNAVAILABLE output never became known");',
        '    $finish;', '  end', 'endmodule']) + '\n'
