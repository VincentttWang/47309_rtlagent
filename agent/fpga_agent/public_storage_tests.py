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


def sticky_bit_event_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Recognize explicit per-bit falling/rising capture with synchronous reset.

    Reset history is deliberately not specified. A constant all-one input for
    falling events (all-zero for rising) suppresses events regardless of prior
    history, then primes sampling before observations.
    """
    signals = _signals(contract, prompt)
    if signals is None:
        return None
    clock, reset, inputs, output, active, drive = signals
    prose = re.sub(r'\s+', ' ', prompt).lower()
    # A generic reset-target extractor can mistake the sampled transition's
    # "to 1" for a reset assignment. Abstain on additional explicit reset-value
    # clauses instead of allowing that unrelated extraction to pick an oracle.
    if re.search(r'\breset\s+(?:sets|initializes|loads)\b', prose):
        return None
    if (len(inputs) != 1 or inputs[0].width != output.width
        or not re.search(r'\beach bit\b', prose)
        or not re.search(r'\bcapture\b', prose)
        or not re.search(r'output will remain 1 until .*?reset', prose)
        or not re.search(r'from [01] in one clock cycle to [01] the next', prose)
        or re.search(r'\b(?:enable|mask|toggle|clear|asynchronous|latency|delayed)\b', prose)):
        return None
    transitions = set(re.findall(r'from ([01]) in one clock cycle to ([01]) the next', prose))
    if len(transitions) != 1 or next(iter(transitions)) not in {('1','0'),('0','1')}:
        return None
    before, after = next(iter(transitions))
    data, n, edge = inputs[0].name, output.width, contract.clock_edge
    event_value = '~pattern' if before == '1' else 'pattern'
    before_all = "'1" if before == '1' else "'0"
    after_all = "'0" if after == '0' else "'1"
    # Only bound the output reset with settled history; never reset input history
    # on the DUT's behalf or assume that the DUT freezes it under reset.
    expression = 'previous & ~value' if before == '1' else '~previous & value'
    lines = _header(contract) + [
        f'  logic [{n-1}:0] previous, expected, pattern;', '  integer i;',
        f"  initial {clock}=0; always #5 {clock}=~{clock};",
        '  task automatic tick;', f'    input logic [{n-1}:0] value;', '    begin',
        f'      @({drive} {clock}); {data}=value;',
        f'      expected = expected | ({expression});',
        f'      @({edge} {clock}); #1;',
        f'      if ({output.name} !== expected) begin',
        f'        $display("SELFTEST_FAIL per_bit_capture input=%h previous=%h expected=%h actual=%h", value,previous,expected,{output.name}); $finish;',
        '      end', '      previous=value;',
        f'      {data}=~value; #1;',
        f'      if ({output.name} !== expected) begin $display("SELFTEST_FAIL midcycle capture output"); $finish; end',
        '    end', '  endtask',
        '  task automatic establish;', f'    input logic [{n-1}:0] value;', '    begin',
        f'      @({drive} {clock}); {reset}={active}; {data}=value;',
        f'      repeat(2) begin @({edge} {clock}); #1; end',
        f'      @({drive} {clock}); {reset}={1-active};',
        f'      repeat(2) begin @({edge} {clock}); #1; end',
        f'      @({drive} {clock}); {reset}={active};',
        f'      @({edge} {clock}); #1;',
        f'      @({drive} {clock}); {reset}={1-active};',
        "      previous=value; expected='0;",
        '    end', '  endtask', '  initial begin',
        f"    {reset}={active}; {data}='0;",
        f'    for(i=0;i<{n};i=i+1) begin',
        "      pattern='0; pattern[i]=1;",
        f'      establish({before_all});',
        f'      tick({event_value});',
        '      tick(previous);',
        f'      tick({before_all});',
        f'      tick({event_value});',
        '    end',
        f'    establish({before_all});',
        f'    pattern={before_all};',
        f'    for(i=0;i<{n};i=i+1) begin pattern[i]={after}; tick(pattern); end',
        f'    tick({after_all}); tick(previous);',
        '    $display("SELFTEST_PASS"); $finish;', '  end', 'endmodule',
    ]
    return '\n'.join(lines) + '\n'


def independently_enabled_slices_testbench(contract: DesignContract, prompt: str) -> str | None:
    """Exercise explicit enable-to-data-slice mappings, never a guessed byte order."""
    signals = _signals(contract, prompt)
    if signals is None:
        return None
    clock, reset, inputs, output, active, drive = signals
    prose = re.sub(r'\s+', ' ', prompt)
    if (len(inputs) != 2 or not re.search(r'flip.flops|registers', prose, re.I)
        or not re.search(r'control.*?whether.*?written.*?(?:cycle|clock)', prose, re.I)
        or re.search(r'\b(?:priority|else|rotate|shift|asynchronous)\b', prose, re.I)):
        return None
    mappings = re.findall(
        r'\b(\w+)\[(\d+)\]\s+controls\s+(?:the\s+)?(?:\w+\s+)?(?:byte|lane|slice)\s+(\w+)\[(\d+):(\d+)\]', prose, re.I)
    if len(mappings) < 2:
        return None
    control_names = {m[0] for m in mappings}; data_names = {m[2] for m in mappings}
    if len(control_names) != 1 or len(data_names) != 1:
        return None
    ports = {p.name:p for p in inputs}
    control_name, data_name = next(iter(control_names)), next(iter(data_names))
    if control_name not in ports or data_name not in ports or control_name == data_name:
        return None
    control, data = ports[control_name], ports[data_name]
    n = output.width
    if data.width != n or not 2 <= control.width <= 8:
        return None
    lanes = [(int(m[1]),int(m[3]),int(m[4])) for m in mappings]
    if len(lanes) != control.width or {m[0] for m in lanes} != set(range(control.width)):
        return None
    covered = []
    for _,hi,lo in lanes:
        if not 0 <= lo <= hi < n:
            return None
        covered.extend(range(lo,hi+1))
    if sorted(covered) != list(range(n)):
        return None
    edge = contract.clock_edge
    lines = _header(contract) + [
        f'  logic [{n-1}:0] expected, pattern;', '  integer mask, i;',
        f'  initial {clock}=0; always #5 {clock}=~{clock};',
        f'  task automatic tick(input logic [{control.width-1}:0] enables, input logic [{n-1}:0] value);',
        '    begin', f'      @({drive} {clock}); {control.name}=enables; {data.name}=value;',
    ]
    for index, hi, lo in lanes:
        lines.append(f'      if (enables[{index}]) expected[{hi}:{lo}]=value[{hi}:{lo}];')
    lines += [f'      @({edge} {clock}); #1;',
        f'      if ({output.name} !== expected) begin $display("SELFTEST_FAIL enabled_slices mask=%h data=%h expected=%h actual=%h", enables,value,expected,{output.name}); $finish; end',
        f'      {data.name}=~value; #1;',
        f'      if ({output.name} !== expected) begin $display("SELFTEST_FAIL midcycle slice update"); $finish; end',
        '    end', '  endtask', '  initial begin',
        f"    {reset}={active}; {control.name}=0; {data.name}=0; expected='0;",
        f'    repeat(2) begin @({edge} {clock}); #1; end',
        f'    @({drive} {clock}); {reset}={1-active};',
        '    // Establish known state by writing all slices; reset value is unspecified.',
        "    tick('1,'0);",
        f'    for(mask=0;mask<{2**control.width};mask=mask+1) begin',
        f'      for(i=0;i<{n};i=i+1) begin',
        "        pattern='0; pattern[i]=1;",
        "        tick('1,~pattern); tick(mask,pattern); tick(0,~pattern);",
        '      end', '    end',
        '    $display("SELFTEST_PASS"); $finish;', '  end', 'endmodule']
    return '\n'.join(lines) + '\n'
