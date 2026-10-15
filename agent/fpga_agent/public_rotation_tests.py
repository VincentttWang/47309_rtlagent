"""Directed tests for complete explicit rotation-mode tables; never DUT RTL."""
from __future__ import annotations

import re
from fpga_agent.design_contract import DesignContract


def explicit_rotation_testbench(contract: DesignContract, prompt: str) -> str | None:
    text = re.sub(r'\s+', ' ', prompt)
    text = re.sub(r'All input and output ports are one bit unless otherwise specified\.', '', text, flags=re.I)
    if (len(contract.clock_ports) != 1 or contract.reset_ports
            or re.search(r'\b(?:reset|asynchronous|priority|mask|arithmetic|unless|except|latency|delayed)\b', text, re.I)):
        return None
    ports = {p.name: p for p in contract.ports}
    clock = contract.clock_ports[0]
    load_clause = re.search(
        r"\b(\w+)\s*:\s*Loads\s+[^.]*?with\s+(\w+)\[(\d+):0\]\s+instead of rotating\.\s*Synchronous active high", text, re.I)
    mode_clause = re.search(
        r"\b(\w+)\[(\d+):0\]:\s*Synchronous\.\s*Chooses whether and which direction to rotate:\s*(.*?)(?=\(\d+\)|$)", text, re.I)
    if not load_clause or not mode_clause:
        return None
    load, data, data_hi = load_clause.groups()
    control, control_hi, body = mode_clause.groups()
    outputs = [p for p in contract.ports if p.direction == 'output']
    if len(outputs) != 1 or len(ports) != 5 or len({clock, load, data, control}) != 4:
        return None
    if any(name not in ports or ports[name].direction != 'input' for name in (clock, load, data, control)):
        return None
    n = outputs[0].width
    m = ports[control].width
    if (n < 3 or ports[data].width != n or int(data_hi) != n-1
            or not 1 <= m <= 4 or int(control_hi) != m-1
            or ports[clock].width != 1 or ports[load].width != 1):
        return None
    modes = {}
    for width, bits, direction, distance in re.findall(
            r"(\d+)'b([01]+)\s+rotates\s+(left|right)\s+by\s+(one|\d+)\s+bits?\b", body, re.I):
        amount = 1 if distance.lower() == 'one' else int(distance)
        value = int(bits, 2)
        if int(width) != m or len(bits) != m or value in modes or not 1 <= amount < n:
            return None
        modes[value] = (direction.lower(), amount)
    if not modes:
        return None
    for group in re.findall(r"((?:\d+'b[01]+\s*(?:and\s*|,\s*)?)+)do not rotate", body, re.I):
        for width, bits in re.findall(r"(\d+)'b([01]+)", group):
            value = int(bits, 2)
            if int(width) != m or len(bits) != m or value in modes:
                return None
            modes[value] = ('hold', 0)
    if set(modes) != set(range(2**m)):
        return None
    # Every selector literal must be accounted for; unsupported extra mode
    # descriptions or duplicate/conflicting tables must not acquire an oracle.
    literals = re.findall(r"\d+'b[01]+", body)
    if len(literals) != len(modes):
        return None
    residual = re.sub(r"\d+'b[01]+\s+rotates\s+(?:left|right)\s+by\s+(?:one|\d+)\s+bits?\b", '', body, flags=re.I)
    residual = re.sub(r"(?:\d+'b[01]+\s*(?:and\s*|,\s*)?)+do not rotate", '', residual, flags=re.I)
    residual = re.sub(r'\([a-z]\)|[\s,.;]', '', residual, flags=re.I)
    if residual:
        return None
    # Keep port-driven signals in a separate namespace from task arguments and
    # reference state. A public port named "writing" must not shadow a task arg.
    aliases = {p.name: 'tb_port_' + p.name for p in contract.ports}
    clock, load, data, control = (aliases[name] for name in (clock, load, data, control))
    output = aliases[outputs[0].name]
    lines = ['`timescale 1ns/1ps', 'module fpga_agent_selftest;']
    for p in contract.ports:
        lines.append(f"  logic {'['+str(p.width-1)+':0] ' if p.width > 1 else ''}{aliases[p.name]};")
    lines += [f"  {contract.design_top} dut(" + ','.join(f'.{p.name}({aliases[p.name]})' for p in contract.ports) + ');',
              f'  logic [{n-1}:0] expected, old_state, next_state, pattern;',
              '  integer mode, i, step; logic primed;', f'  initial {clock}=0; always #5 {clock}=~{clock};',
              f'  task automatic tick(input logic writing, input logic [{m-1}:0] choice, input logic [{n-1}:0] value);',
              '    integer j; begin',
              f'      #1; {load}=writing; {control}=choice; {data}=value;',
              '      old_state=expected; next_state=old_state;',
              '      if(writing) next_state=value;', '      else case(choice)']
    for value, (direction, amount) in sorted(modes.items()):
        if direction == 'hold':
            lines.append(f"        {m}'d{value}: next_state=old_state;")
        else:
            source = f'(j+{amount})%{n}' if direction == 'right' else f'(j+{n}-{amount})%{n}'
            lines.append(f"        {m}'d{value}: for(j=0;j<{n};j=j+1) next_state[j]=old_state[{source}];")
    lines += ['      endcase',
              f'      #1; if(primed && {output} !== old_state) begin $display("SELFTEST_FAIL rotation midcycle update"); $finish; end',
              # A full cycle covers either edge when the public clock edge is
              # unstated. No assertion is made about unspecified power-up state.
              f'      @(posedge {clock}); @(negedge {clock}); #1; expected=next_state; primed=1;',
              f'      if({output} !== expected) begin $display("SELFTEST_FAIL rotation load=%b mode=%h old=%h data=%h expected=%h actual=%h", writing,choice,old_state,value,expected,{output}); $finish; end',
              '    end endtask', '  initial begin',
              f"    {load}=0; {control}=0; {data}=0; expected='0; primed=0;",
              f'    for(mode=0;mode<{2**m};mode=mode+1) begin',
              f'      for(i=0;i<{n};i=i+1) begin',
              "        pattern='0; pattern[i]=1; tick(1,mode,pattern);",
              '        for(step=0;step<3;step=step+1) tick(0,mode,~pattern);',
              '        tick(1,mode,~pattern); tick(0,mode,pattern);',
              '      end', '    end', '    $display("SELFTEST_PASS"); $finish;', '  end', 'endmodule']
    return '\n'.join(lines)+'\n'
