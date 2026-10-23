"""Constrain reading representation, never choose the design's semantics.

All type-compatible public role bindings are alternatives. The model can emit
no relation; a syntactically valid choice still needs semantic confirmation.
Only stdlib is used at runtime. Existing non-vector protocols stay available.
"""
from __future__ import annotations

import itertools
import re
import copy
import hashlib


def obj(properties, *, required=None, extra=False):
    return dict(type='object',properties=properties,
                required=list(properties) if required is None else list(required),additionalProperties=extra)


def enum(*values):
    return {'enum':list(values)}


def integer(low,high):
    # Decoder schema converters may store numeric bounds as double / int64.
    # Wide RTL constants remain Python integers: omit unsupported grammar
    # bounds, never clamp the legal value range. validate_vector still checks
    # the exact declared bit width after decoding, before any execution.
    result = dict(type='integer')
    safe = (1 << 53) - 1
    if -safe <= low <= safe:
        result['minimum'] = low
    if -safe <= high <= safe:
        result['maximum'] = high
    return result


def array(items,low,high):
    return dict(type='array',items=items,minItems=low,maxItems=high)


TEXT={'type':'string','minLength':1}
EXPLANATION={'type':'string','minLength':1,'maxLength':240}
QUOTES=array(dict(type='string',minLength=1,maxLength=1600),1,4)
BIT=integer(0,1)


def _role_sets(kind):
    if kind=='priority_encode':return [('data','output')]
    if kind=='sticky_event':return [('clock','reset','data','output')]
    if kind=='galois_feedback':return [('clock','reset','output'),('clock','reset','enable','output')]
    if kind=='enabled_slices':return [('clock','data','enable','output'),('clock','reset','data','enable','output')]
    result=[]
    for reset,load,enable,selector in itertools.product((False,True),repeat=4):
        if not (reset or load) or kind=='cell_update' and selector:continue
        roles=['clock','output']
        if reset:roles+=['reset']
        if load:roles+=['load','data']
        if enable:roles+=['enable']
        if selector:roles+=['selector']
        result.append(tuple(roles))
    return result


def _bindings(kind,contract):
    ports=contract.ports
    outputs=[p for p in ports if p.direction=='output']
    inputs=[p for p in ports if p.direction=='input']
    if (len(outputs)!=1 or len(inputs)>6 or len(inputs)+1!=len(ports)
            or any(not p.width_known or not 1<=p.width<=512 for p in ports)):return
    n=outputs[0].width
    for roles in _role_sets(kind):
        if len(roles)!=len(ports):continue
        input_roles=[r for r in roles if r!='output']
        for assigned in itertools.permutations(inputs):
            s=dict(zip(input_roles,(p.name for p in assigned)));s['output']=outputs[0].name
            widths={r:p.width for r,p in zip(input_roles,assigned)}
            if any(widths[r]!=1 for r in ('clock','reset','load') if r in s):continue
            if 'data' in s and kind!='priority_encode' and widths['data']!=n:continue
            if 'enable' in s and kind!='enabled_slices' and widths['enable']!=1:continue
            if 'selector' in s and widths['selector']>4:continue
            if contract.clock_ports and tuple(contract.clock_ports)!=((s['clock'],) if 'clock' in s else ()):continue
            if contract.reset_ports and tuple(contract.reset_ports)!=((s['reset'],) if 'reset' in s else ()):continue
            yield s


def _parameters(kind,s,contract):
    from fpga_agent.vector_relations import _indices
    ports={p.name:p for p in contract.ports};n=ports[s['output']].width
    if kind=='priority_encode':
        return obj(dict(direction=enum('lowest','highest'),
            empty={'anyOf':[integer(0,(1<<n)-1),{'type':'null'}]},index_origin=enum('physical','zero_based')))
    event={'clock_edge':enum(contract.clock_edge) if contract.clock_edge else enum('posedge','negedge')}
    if 'reset' in s:
        event.update(reset_style=enum(contract.reset_style) if contract.reset_style else enum('synchronous','asynchronous'),
            reset_polarity=enum(contract.reset_polarity) if contract.reset_polarity else enum('active_high','active_low'))
    branches=[r for r in ('reset','load') if r in s]
    fields=dict(event=obj(event),priority=enum(*[list(order)+['update'] for order in itertools.permutations(branches)]))
    if 'reset' in s:
        fields['reset_value']={'anyOf':[
            obj(dict(encoding=enum('whole_value'),value=integer(0,(1<<n)-1))),
            obj(dict(encoding=enum('bit_fill'),value=BIT))],
            'description':'Exact reset data value from the public specification, NOT a default. whole_value is the complete unsigned integer; bit_fill repeats one bit across the output. For multi-bit vectors, "set/reset to 1" without explicit words like "all bits" or replication means whole_value with value 1, NOT bit_fill. Include the value clause in quotes.'}
    if 'load' in s:
        fields['load_active']=dict(BIT,description='Control logic level selecting the separate load_expression branch, regardless of modes.')
    if 'enable' in s:fields['enable_value']=BIT
    if kind=='vector_modes':
        m=ports[s['selector']].width if 'selector' in s else 0
        mode=obj(dict(code=integer(0,(1<<m)-1),operation=enum('hold','rotate_left','rotate_right','logical_left','logical_right','arithmetic_right'),distance=integer(0,512)))
        fields['modes']=dict(array(mode,1<<m,1<<m),description='Only the update branch AFTER higher-priority reset/load branches. A load is not a mode operation. Without a selector, use one code=0 mode; hold is distance=0.')
    elif kind=='sticky_event':
        fields.update({'from':BIT,'to':BIT,'history_reset':enum('sample','zero','one','preserve','unspecified')})
    elif kind=='enabled_slices':
        width=ports[s['enable']].width
        if n%width:raise ValueError('nonintegral slice width')
        fields.update(slice_width=enum(n//width),lane_order=dict(array(enum(*_indices(ports[s['enable']])),width,width),uniqueItems=True))
    elif kind=='galois_feedback':
        fields.update(direction=enum('left','right'),taps=dict(array(enum(*_indices(ports[s['output']])),1,n),uniqueItems=True))
    elif kind=='cell_update':
        fields.update(table=array(BIT,8,8),boundary=enum('zero','one','wrap'))
    if 'load' in s and kind in {'vector_modes','cell_update'}:
        fields['load_expression']=dict(type='string',minLength=1,maxLength=512,
            description='Next output word when load==load_active. Bounded expression over the actual data port, at output width. Separate from the modes/update branch; use the bare port only for unchanged loading.')
    return obj(fields)


def vector_alternatives(contract, kinds=None):
    from fpga_agent.vector_relations import KINDS
    result=[]
    for kind in sorted(KINDS if kinds is None else kinds):
        for signals in _bindings(kind,contract):
            try:parameters=_parameters(kind,signals,contract)
            except ValueError:continue
            result.append(obj(dict(kind=enum(kind),signals=obj({r:enum(n) for r,n in signals.items()}),quotes=QUOTES,parameters=parameters)))
            # Bound grammar compilation, not sampling time or model semantics.
            # Do not silently choose a subset of possible role assignments.
            if len(result)>128:return []
    return result


def counter_alternatives(contract):
    """Mirror the existing finite-counter interface; never infer its recurrence."""
    if (len(contract.clock_ports)!=1 or len(contract.reset_ports)!=1
            or len(set(contract.clock_ports+contract.reset_ports))!=2
            or contract.clock_edge not in {'posedge','negedge'}
            or contract.reset_style not in {'synchronous','asynchronous'}
            or contract.reset_polarity not in {'active_high','active_low'}
            or any(not p.width_known or p.signed for p in contract.ports)):return []
    outputs=[p for p in contract.ports if p.direction=='output']
    inputs=[p for p in contract.ports if p.direction=='input']
    controls=[p for p in inputs if p.name not in contract.clock_ports+contract.reset_ports]
    if len(outputs)!=1 or len(controls)>1 or any(p.width!=1 for p in inputs):return []
    if len(inputs)+len(outputs)!=len(contract.ports):return []
    signals=dict(clock=enum(contract.clock_ports[0]),reset=enum(contract.reset_ports[0]),output=enum(outputs[0].name))
    value=integer(0,(1<<min(20,outputs[0].width))-1)
    parameters=dict(lower=value,upper=value,step=enum(-1,1),reset_value=value)
    if controls:
        signals['enable']=enum(controls[0].name)
        parameters.update(enable_value=BIT,reset_priority=enum('reset'))
    return [obj(dict(kind=enum('counter'),signals=obj(signals),quotes=QUOTES,parameters=obj(parameters)))]


def public_quote_choices(prompt):
    """Exact source spans for constrained selection, not inferred evidence."""
    pieces = re.split(r'\n\s*\n|(?<=[.!?])\s+', prompt)
    choices = list(dict.fromkeys(p.strip() for p in pieces if p.strip() and len(p.strip()) <= 1600))
    return choices if 0 < len(choices) <= 128 else []


def public_evidence_catalog(prompt):
    return {'@public:'+hashlib.sha256(quote.encode()).hexdigest()[:16]:quote
            for quote in public_quote_choices(prompt)}


def expand_evidence_references(value,catalog):
    """Bind model-selected IDs to source text, without repairing its meaning."""
    if isinstance(value,dict):
        return {key:(catalog.get(item,item) if key=='quote' and isinstance(item,str)
                     else [catalog.get(q,q) if isinstance(q,str) else q for q in item]
                     if key=='quotes' and isinstance(item,list)
                     else expand_evidence_references(item,catalog)) for key,item in value.items()}
    if isinstance(value,list):return [expand_evidence_references(item,catalog) for item in value]
    return value


def reading_response_format(contract, system_prompt, public_prompt=None):
    """The grammar mirrors supported protocols; validation remains mandatory."""
    from fpga_agent.vector_relations import KINDS
    choices=vector_alternatives(contract,{kind for kind in KINDS if re.search(r'\b'+kind+r'\b',system_prompt)})
    if re.search(r'\bcounter\s*[:(]',system_prompt):choices+=counter_alternatives(contract)
    if re.search(r'\bcombinational:',system_prompt):
        output_names=[p.name for p in contract.ports if p.direction=='output']
        expressions=obj({name:dict(type='string',minLength=1,maxLength=512) for name in output_names},required=[])
        expressions['minProperties']=1
        choices.append(obj(dict(kind=enum('combinational'),signals=obj({}),quotes=QUOTES,
            parameters=obj(dict(expressions=expressions)))))
    # These pre-existing schemas retain their own Python validators. Do not
    # remove FSM/counter support merely because vector decoding is constrained.
    names=[name for name in ('index_binding','state_machine','sequence_match','window_count')
           if re.search(r'\b'+name+r'\s*[:(]',system_prompt)]
    if names:
        choices.append(obj(dict(kind=enum(*names),signals={'type':'object'},quotes=QUOTES,parameters={'type':'object'})))
    relations=array({'anyOf':choices},0,3) if choices else array({},0,0)
    behavior=obj(dict(timing=enum('current_inputs','stored','state_based','uncertain'),quote=TEXT,explanation=EXPLANATION))
    outputs=[p.name for p in contract.ports if p.direction=='output']
    output=obj(dict(name=enum(*outputs),**behavior['properties'],behaviors=array(behavior,1,8)),
               required=['name','timing','quote','explanation'])
    requirement=obj(dict(kind=enum('state_update','hold','reset','output_relation','priority','boundary','handshake'),
        outputs=array(enum(*outputs),1,max(1,len(outputs))),timing=enum('combinational','clocked','asynchronous','uncertain'),quote=TEXT))
    properties=dict(route=enum('direct','general_plan','state_card'),behavior=enum('combinational','sequential','mixed','uncertain'),
        outputs=array(output,len(outputs),len(outputs)),uncertainties=array(TEXT,0,8),reason=EXPLANATION,
        relation_assessment=obj(dict(status=enum('extracted','no_supported_relation','uncertain','not_representable'),
            quotes=array(dict(type='string',minLength=1,maxLength=1600),0,4),reason=EXPLANATION)),
        behavior_relations=relations,
        requirements=array(requirement,0,8),
        interface_conflicts=array(obj(dict(port=enum(*[p.name for p in contract.ports]),
            declared_direction=enum('input','output','inout'),proposed_direction=enum('input','output','inout'),
            behavior_quote=TEXT,explanation=TEXT)),0,8))
    # An empty/unresolved public interface must stay representable without an
    # invalid empty enum. The routing validator will report missing facts.
    if not outputs:
        properties['outputs']=array({},0,0)
        properties['requirements']=array({},0,0)
    if not contract.ports:properties['interface_conflicts']=array({},0,0)
    # QUOTES/TEXT are shared templates; per-task source enums must never leak
    # into a subsequent request or a different public specification.
    schema=copy.deepcopy(obj(properties))
    quotes=list(public_evidence_catalog(public_prompt)) if public_prompt else []
    if quotes:
        def bind(node):
            if isinstance(node,dict):
                props=node.get('properties',{})
                if 'quote' in props:props['quote']=enum(*quotes)
                if 'quotes' in props:props['quotes']['items']=enum(*quotes)
                for value in node.values():bind(value)
            elif isinstance(node,list):
                for value in node:bind(value)
        bind(schema)
    return dict(type='json_schema',json_schema=dict(name='public_reading',strict=True,schema=schema))
