"""Bounded current-spec expressions, evaluated independently of the DUT.

The reader supplies relations, never test values or a replacement module.
Type checking does not certify the reader's interpretation. Output aliases
refer to already computed EXPECTED values, never observed DUT outputs.
"""
from __future__ import annotations

import itertools
import re

from fpga_agent.rtl_frontend import constant_expression


def compile_expressions(expressions, contract):
    inputs = {p.name:p.width for p in contract.ports if p.direction=='input'}
    outputs = {p.name:p.width for p in contract.ports if p.direction=='output'}
    if (contract.clock_ports or contract.reset_ports or len(inputs)>6 or len(outputs)>8
            or any(not p.width_known or not 1<=p.width<=4096 or p.signed for p in contract.ports)
            or not isinstance(expressions,dict) or not 1<=len(expressions)<=8
            or not set(expressions)<=set(outputs)):
        raise ValueError('unsupported combinational relation interface')
    widths = dict(inputs, **outputs)
    ranges = {p.name:p.packed_range for p in contract.ports}
    dependencies = {}
    for name, expression in expressions.items():
        if (not isinstance(expression,str) or not expression.strip() or len(expression)>512
                or re.search(r'(?<![=!<>])=(?!=)|;|`|\$|//|/\*',expression)):
            raise ValueError('unsupported public expression')
        dependencies[name] = {other for other in outputs if re.search(r'\b'+re.escape(other)+r'\b',expression)}
        if not dependencies[name]<=set(expressions):
            raise ValueError('expected output dependency is not defined')
    order, pending = [], set(expressions)
    while pending:
        ready = sorted(n for n in pending if dependencies[n]<=set(order))
        if not ready:
            raise ValueError('cyclic expected-output dependency')
        order.extend(ready); pending.difference_update(ready)
    # Native expression validation uses public widths and constants only.
    for initial in (0,1):
        values = {name:((1<<width)-1)*initial for name,width in inputs.items()}
        for name in order:
            values[name] = constant_expression(expressions[name], widths, values, context_width=outputs[name], packed_ranges=ranges)[0]
    return inputs, outputs, widths, order, dependencies, ranges


def expression_scenarios(relation, contract):
    expressions = relation.parameters['expressions']
    inputs, outputs, widths, order, _, ranges = compile_expressions(expressions, contract)
    total = sum(inputs.values())
    if total<=6:
        codes = range(1<<total)
    else:
        codes = dict.fromkeys([0,(1<<total)-1]+[1<<i for i in range(total)]+
                              [((1<<total)-1)^(1<<i) for i in range(total)])
    steps = []
    for code in itertools.islice(codes,72):
        shift, values = 0, {}
        for name,width in inputs.items():
            values[name] = (code>>shift)&((1<<width)-1); shift += width
        stimulus = dict(values)
        for name in order:
            values[name] = constant_expression(expressions[name], widths, values, context_width=outputs[name], packed_ranges=ranges)[0]
        steps.append(dict(inputs=stimulus, phase='settled', cycles=0,
                          expect={name:values[name] for name in expressions}, spec_quote=relation.quotes[0]))
    return dict(schema_version=1, supported=True,
        traces=[dict(name=f'expression_{i//24}',steps=steps[i:i+24]) for i in range(0,len(steps),24)],
        limitations=['Expressions are fallible public interpretations; bounded inputs, not whole-spec proof.'])


def expected_values(expressions, stimulus, compiled):
    inputs, outputs, widths, order, _, ranges = compiled
    if set(stimulus)!=set(inputs):
        raise ValueError('a complete public combinational input is required')
    values = dict(stimulus)
    for name in order:
        values[name] = constant_expression(expressions[name], widths, values, context_width=outputs[name], packed_ranges=ranges)[0]
    return {name:values[name] for name in expressions}


def literal_expression_authority(relation, contract, prompt):
    expressions = relation.parameters['expressions']
    _, _, _, order, dependencies, _ = compile_expressions(expressions, contract)
    from fpga_agent.rtl_checks import BUG_FIX_REQUEST
    if BUG_FIX_REQUEST.search(prompt):
        return {name:False for name in expressions}
    # Only a complete literal equation can automatically corroborate this
    # expression. Prose interpretation stays advisory, regardless of family.
    authority = {}
    from fpga_agent.public_arithmetic import addition_result_evidence
    sum_evidence=addition_result_evidence(contract,prompt)
    for name in order:
        lines = [m[1].strip() for m in re.finditer(r'^\s*'+re.escape(name)+r'\s*=\s*([^;\n]+);?\s*$',prompt,re.M)]
        exact = len(lines)==1 and re.sub(r'\s+','',lines[0])==re.sub(r'\s+','',expressions[name])
        if exact:
            remaining=re.sub(r'^\s*'+re.escape(name)+r'\s*=\s*[^;\n]+;?\s*$', '', prompt, flags=re.M)
            if re.search(r'\b'+re.escape(name)+r'\b\s*(?:is|must|should|always)\b',remaining,re.I):
                exact=False
        if name in sum_evidence:
            a,b=sum_evidence[name]['inputs']
            reduced=re.sub(r'[\s()]','',expressions[name])
            exact = exact or reduced in {a+'+'+b,b+'+'+a}
        authority[name] = exact and all(authority.get(other,False) for other in dependencies[name])
    return authority
