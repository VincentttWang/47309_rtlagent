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


def _sticky_event_contract(contract: DesignContract, prompt: str):
    """Recognize explicit per-bit falling/rising capture with synchronous reset.

    The public relation is between adjacent sampled INPUT values. Reset clears
    the captured output; known sampled input values remain public observations.
    Additional explicit history/reset qualifications abstain.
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
        or re.search(r'\b(?:enable|mask|toggle|clear|asynchronous|latency|delayed|history)\b', prose)
        or any(p.signed or not p.canonical_indexing for p in contract.ports)):
        return None
    transitions = set(re.findall(r'from ([01]) in one clock cycle to ([01]) the next', prose))
    if len(transitions) != 1 or next(iter(transitions)) not in {('1','0'),('0','1')}:
        return None
    before, after = next(iter(transitions))
    return clock, reset, inputs, output, active, drive, before, after


def sticky_bit_event_testbench(contract: DesignContract, prompt: str) -> str | None:
    facts = _sticky_event_contract(contract, prompt)
    if facts is None:
        return None
    clock, reset, inputs, output, active, drive, before, after = facts
    data, n, edge = inputs[0].name, output.width, contract.clock_edge
    event_value = '~pattern' if before == '1' else 'pattern'
    before_all = "'1" if before == '1' else "'0"
    after_all = "'0" if after == '0' else "'1"
    # Release and drive the transition on one inactive edge. There must not be
    # an unobserved active edge that hides a lost reset-boundary input sample.
    expression = 'previous & ~value' if before == '1' else '~previous & value'
    lines = _header(contract) + [
        f'  logic [{n-1}:0] previous, expected, pattern;', '  integer i; bit drive_ready=0;',
        f"  initial {clock}=0; always #5 {clock}=~{clock};",
        '  task automatic tick;', f'    input logic [{n-1}:0] value;', '    begin',
        f'      if (!drive_ready) @({drive} {clock}); drive_ready=0; {data}=value;',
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
        f'      @({drive} {clock}); {reset}={1-active}; drive_ready=1;',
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


def canonical_sticky_rtl(contract, prompt):
    """Realize the same literal per-bit input-history relation as the checker."""
    facts = _sticky_event_contract(contract, prompt)
    if facts is None:
        return None
    clock, reset, inputs, output, active, _, before, _ = facts
    data = inputs[0].name
    previous = 'public_previous'
    while previous in {p.name for p in contract.ports}:
        previous += '_'
    ports = []
    for port in contract.ports:
        packed = port.packed_range or (f'[{port.width-1}:0]' if port.width > 1 else '')
        ports.append(f'    {port.direction} logic {packed} {port.name}')
    event = f'{previous} & ~{data}' if before == '1' else f'~{previous} & {data}'
    asserted = reset if active else '~'+reset
    return '\n'.join([f'module {contract.design_top} (', ',\n'.join(ports), ');',
        f'  logic [{output.width-1}:0] {previous};',
        f'  always @({contract.clock_edge} {clock}) begin', f'    {previous} <= {data};',
        f'    if ({asserted}) {output.name} <= \'0;',
        f'    else {output.name} <= {output.name} | ({event});', '  end', 'endmodule'])+'\n'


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
