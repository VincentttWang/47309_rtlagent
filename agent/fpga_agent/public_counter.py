"""Finite counter relations: typed behavior, no RTL synthesis or family-name gate."""
import re


def validate_counter(signals, parameters, contract):
    ports={p.name:p for p in contract.ports}
    required={'clock','reset','output'}
    if set(signals) not in (required,required|{'enable'}):raise ValueError('unsupported counter roles')
    if (tuple(contract.clock_ports)!=(signals['clock'],) or tuple(contract.reset_ports)!=(signals['reset'],)
            or contract.clock_edge not in {'posedge','negedge'}
            or contract.reset_style not in {'synchronous','asynchronous'}
            or contract.reset_polarity not in {'active_high','active_low'}):
        raise ValueError('counter sampling/reset contract is not established')
    if (set(signals.values())!=set(ports) or ports[signals['output']].direction!='output'
            or any(ports[n].direction!='input' or ports[n].width!=1 for role,n in signals.items() if role!='output')
            or any(not p.width_known or p.signed for p in ports.values())):
        raise ValueError('unmodeled counter interface')
    fields={'lower','upper','step','reset_value'}|({'enable_value','reset_priority'} if 'enable' in signals else set())
    if set(parameters)!=fields or any(type(parameters[k]) is not int for k in ('lower','upper','step','reset_value')):
        raise ValueError('counter requires typed bounds, direction and reset value')
    lo,hi=parameters['lower'],parameters['upper']
    if not 0<=lo<=parameters['reset_value']<=hi<(1<<min(20,ports[signals['output']].width)) or parameters['step'] not in (-1,1):
        raise ValueError('counter bounds/reset do not fit output or supported finite domain')
    if 'enable' in signals and (type(parameters['enable_value']) is not int or parameters['enable_value'] not in (0,1)
                               or parameters['reset_priority']!='reset'):
        raise ValueError('counter enable/reset precedence not represented')


def literal_counter_relation(prompt, contract):
    """Conservative literal relation; alternative prose uses model typed extraction.

    A label alone never selects a checker. All numeric range/reset/event facts
    are required, extra controls or qualifications decline literal authority.
    """
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(outputs)!=1 or len(contract.clock_ports)!=1 or len(contract.reset_ports)!=1:return None
    text=re.sub(r'\s+',' ',prompt)
    counts=list(re.finditer(r'\bcounts? from (\d+) to (\d+),? inclusive\b',text,re.I))
    resets=list(re.finditer(r'\breset (?:the counter|'+re.escape(outputs[0].name)+r') to (\d+)\b',text,re.I))
    if len(counts)!=1 or len(resets)!=1:return None
    # These clauses may express a different recurrence or a conditional hold.
    if re.search(r'\b(?:by \d+|steps? of|except|unless|pause|holds?|stops?|saturat\w*|until|every \d+ cycles)\b',text,re.I):return None
    start,end=map(int,counts[0].groups());step=1 if end>=start else -1
    lo,hi=min(start,end),max(start,end)
    periods=[int(x) for x in re.findall(r'\bperiod of (\d+) cycles\b',text,re.I)]
    # A finite range alone does not distinguish wrapping from stopping there.
    if len(periods)!=1 or periods[0]!=hi-lo+1:return None
    row=dict(kind='counter',signals=dict(clock=contract.clock_ports[0],reset=contract.reset_ports[0],output=outputs[0].name),
        parameters=dict(lower=lo,upper=hi,step=step,reset_value=int(resets[0][1])),
        quotes=[counts[0][0],resets[0][0]])
    from fpga_agent.public_relations import validate_relation
    from dataclasses import replace
    try:return replace(validate_relation(row,prompt,contract),source='literal_public_relation')
    except (ValueError,TypeError,KeyError):return None


def counter_scenarios(relation, contract):
    """Reset, edge/hold, boundary and wrap observations via existing scheduler."""
    from fpga_agent.public_temporal import _step,_bounded
    s,p=relation.signals,relation.parameters;reset=int(contract.reset_polarity=='active_high')
    stimulus={n:0 for role,n in s.items() if role not in {'clock','output'}}
    stimulus[s['reset']]=reset
    if 'enable' in s:stimulus[s['enable']]=1-p['enable_value']
    quote=relation.quotes[0];phase='edge' if contract.reset_style=='synchronous' else 'settled'
    steps=[_step(stimulus,phase,1 if phase=='edge' else 0,{s['output']:p['reset_value']},quote)]
    stimulus=dict(stimulus);stimulus[s['reset']]=1-reset
    steps.append(_step(stimulus,'settled',0,{s['output']:p['reset_value']},quote))
    if 'enable' in s:
        steps.append(_step(stimulus,'edge',2,{s['output']:p['reset_value']},quote))
        stimulus=dict(stimulus);stimulus[s['enable']]=p['enable_value']
    period=p['upper']-p['lower']+1
    until_wrap=(p['upper']-p['reset_value']+1 if p['step']==1 else p['reset_value']-p['lower']+1)
    targets=sorted({1,2,until_wrap-1,until_wrap,until_wrap+1})
    elapsed=0;current=p['reset_value']
    for target in targets:
        if target<=elapsed or target>4000:continue
        cycles=target-elapsed
        while cycles:
            chunk=min(cycles,1024);current=p['lower']+(current-p['lower']+p['step']*chunk)%period
            steps.append(_step(stimulus,'edge',chunk,{s['output']:current},quote))
            cycles-=chunk
        steps.append(_step(stimulus,'settled',0,{s['output']:current},quote));elapsed=target
    if 'enable' in s:
        stimulus=dict(stimulus);stimulus[s['enable']]=1-p['enable_value']
        steps.append(_step(stimulus,'edge',2,{s['output']:current},quote))
    stimulus=dict(stimulus);stimulus[s['reset']]=reset
    steps.append(_step(stimulus,phase,1 if phase=='edge' else 0,{s['output']:p['reset_value']},quote))
    return _bounded([dict(name='counter_boundaries',steps=steps)],
        'Only explicit bounded counter behavior; large periods may omit wrap. Model extraction remains advisory unless literal public facts establish it.')
