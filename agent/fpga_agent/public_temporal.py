"""Execute typed public temporal relations through the existing scenario driver.

No RTL or expected-value list is requested from the reader. Extraction authority
is separate: model-proposed relations remain advisory even with valid types.
"""
from __future__ import annotations

import json


def _step(inputs, phase='edge', cycles=1, expect=None, quote=''):
    return {'inputs':dict(inputs),'phase':phase,'cycles':cycles,
            'expect':expect or {},'spec_quote':quote}


def _setup(relation,contract):
    s=relation.signals;active=int(contract.reset_polarity=='active_high')
    inputs={name:0 for role,name in s.items() if role not in {'clock','output'}}
    inputs[s['reset']]=active
    initial=_step(inputs, 'edge' if contract.reset_style=='synchronous' else 'settled',
                  1 if contract.reset_style=='synchronous' else 0,quote=relation.quotes[0])
    inputs=dict(inputs);inputs[s['reset']]=1-active
    return initial,inputs


def _prefix(pattern,old,bit,overlap):
    value=pattern[:old]+str(bit);matched=value==pattern
    if matched and not overlap:return 0,matched
    for size in range(len(pattern)-1,-1,-1):
        if value.endswith(pattern[:size]):return size,matched
    return 0,matched


def sequence_scenarios(relation,contract):
    s,p=relation.signals,relation.parameters;pattern=p['pattern'];n=len(pattern)
    border=max((i for i in range(1,n) if pattern[:i]==pattern[-i:]),default=0)
    repeat=pattern+pattern[border if p['overlap'] else 0:]
    near=pattern[:n//2]+str(1-int(pattern[n//2]))+pattern[n//2+1:]+pattern
    streams=list(dict.fromkeys((repeat,near,'01010101')))
    active=p.get('output_active_value',1)
    traces=[];quote=relation.quotes[0]
    for i,stream in enumerate(streams):
        initial,inputs=_setup(relation,contract)
        # A full run of the opposite first bit erases any partial prefix. No
        # assumed power-up value or private state is used as an oracle operand.
        inputs[s['sample']]=1-int(pattern[0])
        steps=[initial,_step(inputs,cycles=n,quote=quote)];prefix=0;previous_match=False
        for position,bit in enumerate(map(int,stream)):
            inputs=dict(inputs);inputs[s['sample']]=bit
            next_prefix,matched=_prefix(pattern,prefix,bit,p['overlap'])
            before=(int(pattern[:prefix]+str(bit)==pattern) if p['timing']=='mealy' else int(previous_match))
            after=(int(pattern[:next_prefix]+str(bit)==pattern) if p['timing']=='mealy' else int(matched))
            # Keep every edge of the full repeated/near-match history. Check
            # pre-edge visibility at match boundaries, not on every filler bit;
            # this fits the existing 24-step driver without truncating history.
            if prefix==n-1 or position==len(stream)-1:
                steps.append(_step(inputs,'settled',0,{s['output']:active if before else 1-active},quote))
            steps.append(_step(inputs,expect={s['output']:active if after else 1-active},quote=quote))
            prefix,previous_match=next_prefix,matched
        traces.append({'name':f'sequence_{i}','steps':steps})
    return _bounded(traces,'Bounded sequence/near-match/overlap histories; not exhaustive.')


def window_scenarios(relation,contract):
    s,p=relation.signals,relation.parameters;n,k=p['length'],p['count'];quote=relation.quotes[0]
    active=p.get('output_active_value',1);idle=1-active
    patterns=[]
    for count in dict.fromkeys((k,max(0,k-1),min(n,k+1))):
        patterns.append([p['value']]*count+[1-p['value']]*(n-count))
    # Rotate the exact-count case to avoid testing only a single placement.
    exact=patterns[0];patterns.append(exact[1:]+exact[:1])
    traces=[]
    for i,first in enumerate(patterns[:3]):
        initial,inputs=_setup(relation,contract);steps=[initial]
        inputs[s['start']]=0
        steps.append(_step(inputs,expect={s['output']:idle},quote=quote))
        inputs=dict(inputs);inputs[s['start']]=1
        steps.append(_step(inputs,expect={s['output']:idle},quote=quote))
        previous=idle
        for window in (first,patterns[(i+1)%len(patterns)]):
            for position,bit in enumerate(window):
                inputs=dict(inputs);inputs[s['sample']]=bit
                # Once started, this control must not restart a partial window.
                inputs[s['start']]=(position+i)%2
                if position==0:
                    steps.append(_step(inputs,'settled',0,{s['output']:previous},quote))
                matched=position==n-1 and sum(b==p['value'] for b in window)==k
                value=active if matched else idle
                steps.append(_step(inputs,expect={s['output']:value},quote=quote))
            previous=value
        traces.append({'name':f'window_{i}','steps':steps})
    return _bounded(traces,'Bounded repeating non-overlapping windows; no minimal-state proof.')


def canonical_window_rtl(contract, prompt):
    """Realize an established repeating-window relation, not an arbitrary FSM.

    Uses the existing literal relation and its validated roles/parameters.
    The result pulse is cleared on every non-result cycle. Internal names and
    widths are derived independently of the rejected candidate/accepted plan.
    """
    from fpga_agent.public_relations import literal_temporal_relation
    relation = literal_temporal_relation(prompt, contract)
    if (relation is None or relation.source != 'literal_public_relation'
            or relation.kind != 'window_count'):
        return None
    s, p = relation.signals, relation.parameters
    n, k, value = p['length'], p['count'], p['value']
    ports, names = [], {port.name for port in contract.ports}
    def local(stem):
        name = stem
        while name in names:
            name += '_'
        names.add(name)
        return name
    started, phase, count = map(local, ('public_started', 'public_phase', 'public_count'))
    for port in contract.ports:
        packed = port.packed_range or (f'[{port.width-1}:0]' if port.width > 1 else '')
        ports.append(f'    {port.direction} logic {packed} {port.name}')
    active = p.get('output_active_value', 1)
    idle = 1-active
    reset = s['reset'] if contract.reset_polarity == 'active_high' else '~'+s['reset']
    event = f'{contract.clock_edge} {s["clock"]}'
    if contract.reset_style == 'asynchronous':
        event += f' or {"posedge" if contract.reset_polarity == "active_high" else "negedge"} {s["reset"]}'
    matched = f'({count} + ({s["sample"]} == 1\'b{value})) == {k}'
    return '\n'.join([f'module {contract.design_top} (', ',\n'.join(ports), ');',
        f'  logic {started};', f'  logic [{max(1,(n-1).bit_length())-1}:0] {phase};',
        f'  logic [{max(1,n.bit_length())-1}:0] {count};',
        f'  always @({event}) begin', f'    if ({reset}) begin',
        f'      {started} <= 0; {phase} <= 0; {count} <= 0; {s["output"]} <= 1\'b{idle};',
        '    end else begin', f'      {s["output"]} <= 1\'b{idle};',
        f'      if (!{started}) begin', f'        if ({s["start"]}) {started} <= 1;',
        f'        {phase} <= 0; {count} <= 0;',
        f'      end else if ({phase} == {n-1}) begin',
        f'        {s["output"]} <= ({matched}) ? 1\'b{active} : 1\'b{idle};',
        f'        {phase} <= 0; {count} <= 0;', '      end else begin',
        f'        {phase} <= {phase} + 1\'b1;',
        f'        {count} <= {count} + ({s["sample"]} == 1\'b{value});',
        '      end', '    end', '  end', 'endmodule']) + '\n'


def _bounded(traces,limitation):
    result={'schema_version':1,'supported':True,'limitations':[limitation],'traces':traces}
    while len(json.dumps(result))>47000 and len(result['traces'])>1:
        result['traces'].pop()
        if 'Additional traces omitted by the fixed representation budget.' not in result['limitations']:
            result['limitations'].append('Additional traces omitted by the fixed representation budget.')
    return result


def temporal_scenarios(relation,contract):
    if relation.kind=='counter':
        from fpga_agent.public_counter import counter_scenarios
        return counter_scenarios(relation,contract)
    return (sequence_scenarios(relation,contract) if relation.kind=='sequence_match'
            else window_scenarios(relation,contract) if relation.kind=='window_count' else None)


def composable_temporal_source(history,contract):
    """Public point markers for an already trusted, program-built history only.

    Do not call this for advisory relations. Composed tests cannot use a single
    scenario sidecar, so preserve complete per-component point accounting.
    """
    import re
    from fpga_agent.test_scenarios import render_scenarios
    source=render_scenarios(history,contract)
    index=0
    def marker(match):
        nonlocal index
        result=match[0]+f'\n$display("PUBLIC_POINT temporal {index} %0d", {match[1]});'
        index+=1
        return result
    source=re.sub(r'\$display\("SCENARIO_POINT \d+ \d+ \w+ %0d", (\([^;]+\))\);',marker,source)
    return source.replace('wait (&completed);',f'wait (&completed);\n$display("PUBLIC_POINTS_DONE temporal {index}");')


def matrix_scenarios(parsed,prompt):
    inputs,output,values=parsed;steps=[]
    for number,expected in sorted(values.items()):
        if expected is None:continue
        offset=sum(p.width for p in inputs);stimulus={}
        for port in inputs:
            offset-=port.width;stimulus[port.name]=(number>>offset)&((1<<port.width)-1)
        steps.append(_step(stimulus,'settled',0,{output.name:expected},prompt.strip()))
    result=_bounded([{'name':f'matrix_{i//24}','steps':steps[i:i+24]}
                     for i in range(0,min(len(steps),72),24)],
                    'Public table values under an unconfirmed input-label binding; no oracle authority.')
    if len(steps)>72:result['limitations'].append('Only the first 72 care points fit the bounded diagnostic history.')
    return result
