"""Literal numeric evidence, not a prose classifier or replacement RTL builder."""
from __future__ import annotations

import re


def binary_tables(prompt):
    """Complete 3-input / 1-output binary tables, preserving exact source text."""
    tables=[];block=[]
    def finish():
        if len(block)==8:
            values={tuple(bits[:3]):bits[3] for _,bits in block}
            if len(values)==8:
                tables.append(dict(quote=''.join(line for line,_ in block).rstrip(),
                    table=[values[((i>>2)&1,(i>>1)&1,i&1)] for i in range(8)]))
        block.clear()
    for line in prompt.splitlines(keepends=True):
        match=re.fullmatch(r'\s*([01])\s*\|\s*([01])\s*\|\s*([01])\s*\|\s*([01])\s*',line)
        if match:block.append((line,[int(x) for x in match.groups()]))
        else:finish()
    finish()
    return tables


def priority_examples(prompt):
    """Arithmetic constraints from explicit sized-input / sized-output examples.

    They constrain only a proposed numeric priority-index interpretation; they
    do not establish port roles, timing, empty-input behavior or full coverage.
    """
    result=[]
    literal=r"(?P<width>\d+)'[bB](?P<bits>[01_]+)"
    output=r"(?P<outwidth>\d+)'(?P<base>[dDbBhH])(?P<value>[0-9a-fA-F_]+)"
    pattern=literal+r'(?P<between>[^.\n]{0,100}?)'+output
    for match in re.finditer(pattern,prompt):
        if not re.search(r'\b(?:output\w*|return\w*|produc\w*)\b',match['between'],re.I):continue
        bits=match['bits'].replace('_','');width=int(match['width'])
        if not 1<=width<=512 or len(bits)>width:continue
        value=int(bits,2);active=[i for i in range(width) if value>>i&1]
        if not active:continue
        base={'d':10,'b':2,'h':16}[match['base'].lower()]
        try:expected=int(match['value'].replace('_',''),base)
        except ValueError:continue
        candidates=[direction for direction,index in [('lowest',min(active)),('highest',max(active))] if index==expected]
        result.append(dict(quote=match[0],input=value,output=expected,
                           input_width=width, output_width=int(match['outwidth']),
                           compatible_numeric_priority_directions=candidates))
    return result


def literal_numeric_facts(prompt):
    return dict(binary_tables=binary_tables(prompt),priority_examples=priority_examples(prompt),
                authority='literal_values_only; roles, events and complete behavior are not proven')


def relation_numeric_conflicts(row,prompt):
    kind=row.get('kind');params=row.get('parameters',{});errors=[]
    if kind=='priority_encode' and params.get('index_origin') in {'physical','zero_based'}:
        for example in priority_examples(prompt):
            if params.get('direction') not in example['compatible_numeric_priority_directions']:
                errors.append('priority direction contradicts explicit input/output example: '+example['quote'])
    if kind=='cell_update':
        tables=binary_tables(prompt)
        # Symmetric neighbor tables are independent of diagram left/right
        # orientation. Asymmetric tables require a separately grounded axis.
        if len(tables)==1:
            table=tables[0]['table']
            if all(table[i]==table[((i&1)<<2)|(i&2)|((i>>2)&1)] for i in range(8)) and params.get('table')!=table:
                errors.append('cell update table contradicts complete public binary table')
    return errors


def priority_witness_expected(prompt,packet):
    """Use only the literal input/output pair, never extrapolate a family rule.

    An example may constrain an extracted direction, but does not establish
    that every other input follows that direction in a modified specification.
    """
    if not re.search(r'\bpriority\s+encoder\b',prompt,re.I):return None
    examples=priority_examples(prompt)
    if not examples:return None
    from fpga_agent.design_contract import extract_design_contract
    c=extract_design_contract(prompt)
    inputs=[p for p in c.ports if p.direction=='input'];outputs=[p for p in c.ports if p.direction=='output']
    if c.clock_ports or c.reset_ports or len(inputs)!=1 or len(outputs)!=1:return None
    inp,out=inputs[0],outputs[0]
    if not inp.width_known or out.name!=packet.get('output') or inp.packed_range not in (None,f'[{inp.width-1}:0]'):return None
    history=packet.get('history',[])
    if not history or history[-1].get('phase')!='settled':return None
    value=history[-1].get('inputs',{}).get(inp.name)
    if type(value) is not int or not 0<=value<(1<<inp.width):return None
    active=[i for i in range(inp.width) if value>>i&1]
    if not active:return None  # Empty-input behavior is a separate obligation.
    matching=[e for e in examples if e['input']==value and e['input_width']==inp.width
              and e['output_width']==out.width]
    values={e['output'] for e in matching}
    return next(iter(values)) if len(values)==1 else None
