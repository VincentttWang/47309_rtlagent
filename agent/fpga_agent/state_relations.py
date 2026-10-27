"""Finite public state relations: one interpreter, independent of extraction.

Typed/model relations are hypotheses, not authoritative specifications. No code,
Python expression, private state or reference implementation is evaluated here.
"""
from dataclasses import dataclass
from itertools import product
from collections import deque


@dataclass
class StateMachine:
    signals: dict
    states: dict
    transitions: list
    inputs: tuple
    next_outputs: dict
    reset_state: str | None
    domains: tuple
    missing: list

    def step(self, state, stimulus):
        rows=[r for r in self.transitions if r['from']==state and
              all(stimulus[n]==v for n,v in r['when'].items())]
        if len(rows)!=1:return None
        row=rows[0]
        values=dict(self.states[state]['outputs'],**row['outputs'])
        for name,bit in self.next_outputs.items():
            code=self.states[row['to']]['code']
            values[name]=code if bit is None else (code>>bit)&1
        return row['to'],values


def compile_state_machine(signals, parameters, contract, *, max_states=16, max_transitions=128):
    """Validate structure/coverage, NOT whether a model read the prose correctly."""
    ports={p.name:p for p in contract.ports}
    # width_known=False 有两种来源：(a) 无显式位宽 -> 标量，width=1 本来就是对的；
    # (b) 参数化位宽 [W-1:0] -> 真的未知。只有 (b) 才该拒绝，否则像 Prob138 这种
    # “all ports are one bit unless otherwise specified” 的题会被整题判死（0 字节）。
    def _unknown_vector(p):
        return p.packed_range is not None and not p.width_known
    if any(_unknown_vector(p) or not 1<=p.width<=4096 or p.direction=='inout' for p in ports.values()):
        raise ValueError('unsupported public interface')
    if not isinstance(signals,dict) or any(not isinstance(n,str) or n not in ports for n in signals.values()):
        raise ValueError('unbound public state/event roles')
    if set(parameters)-{'states','inputs','transitions','next_outputs','reset_state'}:
        raise ValueError('unsupported state relation parameters')
    states=parameters.get('states');inputs=parameters.get('inputs');rows=parameters.get('transitions')
    next_outputs=parameters.get('next_outputs',{});reset_state=parameters.get('reset_state')
    if (not isinstance(states,dict) or not 2<=len(states)<=max_states or
            any(not isinstance(s,str) or not s or len(s)>64 for s in states) or
            not isinstance(inputs,list) or len(set(inputs))!=len(inputs) or
            any(not isinstance(n,str) or n not in ports or ports[n].direction!='input' for n in inputs)):
        raise ValueError('unsupported states/input roles')
    external='state' in signals
    if external:
        if set(signals)!={'state'} or contract.reset_ports:
            raise ValueError('external state must not infer a reset/history')
        state_port=ports[signals['state']]
        if state_port.direction!='input' or (state_port.packed_range is not None and not state_port.width_known) or state_port.width>16:
            raise ValueError('invalid current state input')
        if reset_state is not None:raise ValueError('external state has no inferred reset')
        excluded={state_port.name,*contract.clock_ports}
    else:
        if (set(signals)!={'clock','reset'} or
                tuple(contract.clock_ports)!=(signals['clock'],) or
                tuple(contract.reset_ports)!=(signals['reset'],) or
                contract.clock_edge not in {'posedge','negedge'} or
                contract.reset_style not in {'synchronous','asynchronous'} or
                contract.reset_polarity not in {'active_high','active_low'} or
                reset_state not in states or next_outputs or contract.latency_cycles not in {None,0}):
            raise ValueError('unestablished sampling/reset relation')
        if ports[signals['reset']].width!=1:raise ValueError('reset must be scalar')
        excluded=set(signals.values())
    if set(inputs)!={p.name for p in ports.values() if p.direction=='input'}-excluded:
        raise ValueError('unmodeled input or event used as data')
    if any((ports[n].packed_range is not None and not ports[n].width_known) or ports[n].signed for n in inputs) or sum(ports[n].width for n in inputs)>4:
        raise ValueError('finite input domain exceeds 16 valuations')
    outputs={p.name:p for p in ports.values() if p.direction=='output'}
    if not outputs or any((p.packed_range is not None and not p.width_known) or p.signed for p in outputs.values()):
        raise ValueError('unestablished output width')
    def output_values(value):
        if not isinstance(value,dict) or any(n not in outputs or type(v) is not int or not 0<=v<(1<<outputs[n].width) for n,v in value.items()):
            raise ValueError('invalid public output value')
        return dict(value)
    if not isinstance(next_outputs,dict):raise ValueError('invalid next-state bindings')
    bound={}
    if external:
        from fpga_agent.public_binary_matrix import _indices
        indices=_indices(state_port)
        for name,index in next_outputs.items():
            if name not in outputs:raise ValueError('undeclared next-state output')
            if index is None:
                if outputs[name].width!=state_port.width:raise ValueError('next-state vector width mismatch')
                bound[name]=None
            else:
                if type(index) is not int or indices is None or index not in indices or outputs[name].width!=1:
                    raise ValueError('invalid declared next-state bit')
                bound[name]=len(indices)-1-indices.index(index)
    clean_states={}
    for name,state in states.items():
        if not isinstance(state,dict) or set(state)-{'code','outputs'}:raise ValueError('invalid state record')
        values=output_values(state.get('outputs',{}));code=state.get('code')
        if set(values)&set(bound):raise ValueError('conflicting state/next-state outputs')
        if external and (type(code) is not int or not 0<=code<(1<<state_port.width)):
            raise ValueError('public external encoding required')
        if not external and code is not None:raise ValueError('do not invent private state encodings')
        clean_states[name]={'code':code,'outputs':values}
    if external and len({s['code'] for s in clean_states.values()})!=len(states):
        raise ValueError('duplicate public encodings')
    if not isinstance(rows,list) or not 1<=len(rows)<=max_transitions:raise ValueError('unsupported transition count')
    clean_rows=[]
    for row in rows:
        if (not isinstance(row,dict) or set(row)-{'from','to','when','outputs'} or
                row.get('from') not in states or row.get('to') not in states or not isinstance(row.get('when'),dict)):
            raise ValueError('invalid transition endpoints/condition')
        when=row['when']
        if any(n not in inputs or type(v) is not int or not 0<=v<(1<<ports[n].width) for n,v in when.items()):
            raise ValueError('condition is a partial public input assignment, not code')
        values=output_values(row.get('outputs',{}));state_values=clean_states[row['from']]['outputs']
        if set(values)&(set(state_values)|set(bound)):raise ValueError('ambiguous Moore/Mealy ownership')
        # A known transition may establish only some outputs. Preserve those
        # observations without inventing values for the remaining ports.
        if not (set(values)|set(state_values)|set(bound)):
            raise ValueError('transition has no observable public output')
        clean_rows.append(dict(row,when=dict(when),outputs=values))
    domains=tuple(dict(zip(inputs,values)) for values in product(*(range(1<<ports[n].width) for n in inputs)))
    missing=[]
    for name in states:
        for values in domains:
            matching=[r for r in clean_rows if r['from']==name and all(values[n]==v for n,v in r['when'].items())]
            if len(matching)>1:raise ValueError('overlapping guards: priority was not established')
            if not matching:missing.append({'state':name,'inputs':values})
    return StateMachine(dict(signals),clean_states,clean_rows,tuple(inputs),bound,reset_state,domains,missing)


def compare_literal_state_logic(proposed, table, contract):
    """Compare interpretations by public codes/observations, never label names."""
    literal=from_state_logic(table,contract)
    if proposed.signals!=literal.signals or set(proposed.inputs)!=set(literal.inputs):
        return {'status':'conflict','reason':'different public state/input bindings'}
    by_code={s['code']:name for name,s in proposed.states.items()};conflicts=[];missing=0
    for state,description in literal.states.items():
        other=by_code.get(description['code'])
        for stimulus in literal.domains:
            expected=literal.step(state,stimulus)
            actual=proposed.step(other,stimulus) if other is not None else None
            if actual is None:missing+=1;continue
            if (proposed.states[actual[0]]['code']!=literal.states[expected[0]]['code'] or actual[1]!=expected[1]):
                conflicts.append({'state_code':description['code'],'inputs':stimulus})
    return {'status':'conflict' if conflicts else 'incomplete' if missing else 'agrees_on_literal_cases',
            'conflicts':conflicts[:16],'missing_literal_cases':missing,
            'whole_spec_coverage':'not_proven','model_authority_promoted':False}


def from_state_logic(table, contract):
    """Adapter for existing literal tables/edge lists; no second state semantics."""
    states={s:{'code':table.encodings[s], 'outputs':{
        name:table.rows[s][2][bit] for name,kind,bit in table.bindings if kind=='moore'}} for s in table.rows}
    parameters={'states':states,'inputs':[table.control], 'next_outputs':{
        name:None if kind=='next_vector' else bit for name,kind,bit in table.bindings if kind!='moore'},
        'transitions':[{'from':s,'to':table.rows[s][value], 'when':{table.control:value}}
                       for s in table.rows for value in (0,1)]}
    return compile_state_machine({'state':table.state},parameters,contract,max_states=1024,max_transitions=2048)


def from_moore_rows(rows,contract):
    """Adapt the established sequential Moore-table shortcut to the interpreter."""
    inputs=[p.name for p in contract.ports if p.direction=='input'
            and p.name not in contract.clock_ports+contract.reset_ports]
    output=next(p.name for p in contract.ports if p.direction=='output')
    return compile_state_machine({'clock':contract.clock_ports[0],'reset':contract.reset_ports[0]},
        {'inputs':inputs,'reset_state':contract.reset_target,
         'states':{r.state:{'outputs':{output:r.output}} for r in rows},
         'transitions':[{'from':r.state,'to':target,'when':{inputs[0]:value}}
                        for r in rows for value,target in ((0,r.next_zero),(1,r.next_one))]},
        contract,max_states=1024,max_transitions=2048)


def semantic_card_relation(card, contract, prompt):
    """Adapt an accepted pure Moore card to the SAME advisory interpreter.

    Caller owns review acceptance. This adapter proves neither interpretation
    nor coverage, and emits no design RTL. Unsupported datapath/predicate or
    priority semantics are not flattened into a different state machine.
    """
    if (not isinstance(card, dict) or card.get('priorities') or card.get('symbols')
            or card.get('unstructured_requirements')
            or len(contract.clock_ports) != 1 or len(contract.reset_ports) != 1):
        raise ValueError('card is not a pure stored Moore relation')
    reset = card.get('reset')
    if (not isinstance(reset, dict) or reset.get('signal') != contract.reset_ports[0]
            or type(reset.get('active_value')) is not int
            or reset['active_value'] != int(contract.reset_polarity == 'active_high')
            or type(reset.get('asynchronous')) is not bool
            or reset['asynchronous'] != (contract.reset_style == 'asynchronous')):
        raise ValueError('card reset differs from public event contract')
    states = card.get('states')
    if not isinstance(states, list) or any(not isinstance(s, dict) for s in states):
        raise ValueError('invalid card states')
    ids = [s.get('id') for s in states]
    if any(not isinstance(s, str) for s in ids) or len(set(ids)) != len(ids):
        raise ValueError('invalid or duplicate card state labels')
    outputs = {p.name:p for p in contract.ports if p.direction == 'output'}
    values = {s:{'outputs':{}} for s in ids}
    seen = set()
    for out in card.get('outputs', []):
        name = out.get('signal')
        if (name not in outputs or name in seen or outputs[name].width != 1
                or out.get('kind') != 'state_decode' or out.get('latency_cycles') != 0
                or 'guard' in out or not isinstance(out.get('asserted_in'), list)
                or not set(out['asserted_in']) <= set(ids)):
            raise ValueError('unsupported card output observation')
        seen.add(name)
        for s in ids:values[s]['outputs'][name] = int(s in out['asserted_in'])
    if seen != set(outputs):raise ValueError('card does not bind every output')
    rows = []
    for row in card.get('transitions', []):
        if (not isinstance(row, dict) or row.get('updates') or 'guard' in row
                or not isinstance(row.get('when'), list)):
            raise ValueError('card transition requires a different interpreter')
        when = {}
        for condition in row['when']:
            if (not isinstance(condition, dict) or set(condition) != {'signal','value'}
                    or condition['signal'] in when):
                raise ValueError('unsupported or duplicate card condition')
            when[condition['signal']] = condition['value']
        if reset['signal'] in when:
            if when.pop(reset['signal']) != 1-reset['active_value']:
                raise ValueError('normal card row includes active reset')
        for source in ids if row.get('from') == '*' else [row.get('from')]:
            rows.append({'from':source,'to':source if row.get('to') == 'hold' else row.get('to'),
                         'when':dict(when)})
    # Keep all public context within the existing four-excerpt protocol. No
    # generated review prose/expected answers are passed off as source text.
    quotes = [prompt[i:i+1600] for i in range(0,len(prompt),1600)]
    if not 1 <= len(quotes) <= 4:raise ValueError('public evidence exceeds relation envelope')
    from fpga_agent.public_relations import validate_relation
    relation = validate_relation(dict(kind='state_machine',
        signals={'clock':contract.clock_ports[0],'reset':contract.reset_ports[0]},
        parameters={'states':values,'transitions':rows,'reset_state':reset.get('state')},
        quotes=quotes),prompt,contract)
    return relation.to_dict()


def state_machine_scenarios(machine, contract, quotes):
    """Bounded public observations and reset-reachable histories, same interpreter.

    Unspecified transitions are never filled with a guessed hold/default. Every
    sequential scenario starts from reset; no DUT state is accessed or forced.
    """
    from fpga_agent.public_temporal import _step, _bounded
    quote=quotes[0];traces=[];covered=set();targets=[]
    if 'state' in machine.signals:
        steps=[]
        for state in machine.states:
            for values in machine.domains:
                result=machine.step(state,values)
                if result is None:continue
                steps.append(_step(dict(values,**{machine.signals['state']:machine.states[state]['code']}),
                                   'settled',0,result[1],quote))
        for index in range(0,min(len(steps),72),24):
            traces.append({'name':f'external_state_{index//24}','steps':steps[index:index+24]})
        omitted=max(0,len(steps)-72)
    else:
        reset=machine.signals['reset'];active=int(contract.reset_polarity=='active_high')
        paths={machine.reset_state:[]};queue=deque([machine.reset_state])
        while queue:
            state=queue.popleft()
            for values in machine.domains:
                result=machine.step(state,values)
                if result and result[0] not in paths:
                    paths[result[0]]=paths[state]+[values];queue.append(result[0])
        # Reachability is derived from the relation, never a forced DUT state.
        # Reposition via public reset + a known path when a walk gets trapped
        # in a closed component; otherwise reachable edges can be missed even
        # for a tiny two-state machine. Keep the existing 3 x 24-step envelope.
        for _ in range(3):
            candidates=[(s,v) for s in paths for v in machine.domains
                        if machine.step(s,v) and (s,tuple(v.items())) not in covered and len(paths[s])<=10]
            if not candidates:break
            state=machine.reset_state
            initial=dict.fromkeys(machine.inputs,0);initial[reset]=active
            steps=[_step(initial,'edge' if contract.reset_style=='synchronous' else 'settled',
                         1 if contract.reset_style=='synchronous' else 0,
                         machine.states[state]['outputs'],quote)]
            while len(steps)+2<=24:
                options=[v for v in machine.domains if machine.step(state,v)
                         and (state,tuple(v.items())) not in covered]
                if options:
                    stream=[options[0]]
                else:
                    candidates=[(s,v) for s in paths for v in machine.domains
                        if machine.step(s,v) and (s,tuple(v.items())) not in covered
                        and len(paths[s])<=10]
                    if not candidates:break
                    target,value=min(candidates,key=lambda pair:len(paths[pair[0]]))
                    stream=paths[target]+[value]
                    if len(steps)+1+2*len(stream)>24:break
                    state=machine.reset_state
                    steps.append(_step(initial,'edge' if contract.reset_style=='synchronous' else 'settled',
                        1 if contract.reset_style=='synchronous' else 0,
                        machine.states[state]['outputs'],quote))
                for value in stream:
                    result=machine.step(state,value)
                    following=machine.step(result[0],value)
                    after=following[1] if following else machine.states[result[0]]['outputs']
                    steps += [_step(dict(value,**{reset:1-active}),'settled',0,result[1],quote),
                              _step(dict(value,**{reset:1-active}),expect=after,quote=quote)]
                    covered.add((state,tuple(value.items())));state=result[0]
            traces.append({'name':f'state_history_{len(traces)}','steps':steps})
        targets=[(s,tuple(v.items())) for s in machine.states for v in machine.domains if machine.step(s,v)]
        omitted=len(set(targets)-covered)
    result=_bounded(traces,'Model extraction remains advisory; encoding/minimum-state/whole-spec correctness not proven.')
    result['supported']=bool(traces)
    if 'state' in machine.signals:result['external_state_input']=machine.signals['state']
    result['limitations'].append(f'Unmodeled state/input cases: {len(machine.missing)}; modeled cases not exercised before representation pruning: {omitted}.')
    public_outputs={p.name for p in contract.ports if p.direction=='output'}
    checked={n for trace in result['traces'] for step in trace['steps'] for n in step.get('expect',{})}
    result['limitations'].append('Outputs without observations: '+', '.join(sorted(public_outputs-checked)))
    return result
