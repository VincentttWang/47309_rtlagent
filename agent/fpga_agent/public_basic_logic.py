"""Small complete public Boolean contracts; generates tests, never DUT RTL."""
from __future__ import annotations

import itertools
import re

from fpga_agent.public_storage_tests import _header


def basic_logic_testbench(contract, prompt):
    """Exhaust scalar primitives only when the whole behavior is explicit.

    A gate word somewhere in a long specification is NOT enough. Extra clauses,
    contradictory behavior, examples, clocking and unknown ports abstain.
    Signal spelling and input ordering do not define functionality.
    """
    if (contract.clock_ports or contract.reset_ports
            or any(not p.width_known or p.width != 1 or p.signed for p in contract.ports)):
        return None
    declarations=list(re.finditer(r'^\s*-\s*(?:input|output)\s+\w+[^\n]*',prompt,re.M))
    if not declarations:
        return None
    body=re.sub(r'\s+',' ',prompt[declarations[-1].end():]).strip().rstrip('.').strip()
    prefix=r'(?:the\s+)?(?:module|circuit|design)\s+(?:should|must|shall)\s+'
    constant=re.fullmatch(prefix+r'always\s+(?:drive|outputs?|produce)\s+(?:a\s+)?'
        r'(?:constant\s+)?(?:logic\s+)?(0|1|low|high)(?:\s*\(or logic (low|high)\))?',body,re.I)
    wire=re.fullmatch(prefix+r'behave\s+like\s+a\s+wire',body,re.I)
    gate=re.fullmatch(prefix+r'implement\s+(?:a|an)\s+(?:(?P<count>2|two)[- ]input\s+)?'
        r'(?P<gate>and|or|xor|nand|nor|xnor|not|buffer)\s+gate',body,re.I)
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(outputs)!=1 or len(inputs)>2:
        return None
    kind='buffer' if wire else gate['gate'].lower() if gate else None
    if gate and gate['count'] and len(inputs)!=2:
        return None
    if constant:
        if inputs:
            return None
        value=int(constant[1].lower() in {'1','high'})
        if constant[2] and int(constant[2].lower()=='high')!=value:
            return None
    elif kind in {'not','buffer'}:
        if len(inputs)!=1:
            return None
    elif kind in {'and','or','xor','nand','nor','xnor'}:
        if len(inputs)!=2:
            return None
    else:
        return None
    lines=_header(contract)+['  initial begin']
    count=0
    for values in itertools.product((0,1),repeat=len(inputs)):
        if not constant:
            if kind in {'not','buffer'}:
                value=values[0] ^ int(kind=='not')
            else:
                base=kind[1:] if kind in {'nand','nor'} else 'xor' if kind=='xnor' else kind
                value=(values[0]&values[1] if base=='and' else values[0]|values[1] if base=='or' else values[0]^values[1])
                if kind in {'nand','nor','xnor'}:value ^= 1
        for port,bit in zip(inputs,values):lines.append(f"    {port.name}=1'b{bit};")
        lines+=['    #1;',
            f'    $display("PUBLIC_POINT basic_logic {count} %0d", ({outputs[0].name} === 1\'b{value}));',
            f'    if ({outputs[0].name} !== 1\'b{value}) begin',
            f'      $display("SELFTEST_FAIL basic_logic point={count} output={outputs[0].name} expected={value} actual=%b",{outputs[0].name}); $finish;',
            '    end']
        count+=1
    lines += [f'    $display("PUBLIC_POINTS_DONE basic_logic {count}");',
              '    $display("SELFTEST_PASS"); $finish;', '  end', 'endmodule']
    return '\n'.join(lines)+'\n'
