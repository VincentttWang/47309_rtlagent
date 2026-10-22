"""Bounded public behavior relations, shared by literal and reading extraction.

Optional model relations establish provenance/type safety, NOT semantic truth.
They cannot invalidate routing, authorize an RTL edit or establish a pass.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, replace
import hashlib
import json
import re

from fpga_agent.behavior_coverage import canonical_public_quote


@dataclass(frozen=True)
class BehaviorRelation:
    kind: str
    signals: dict
    parameters: dict
    quotes: tuple[str, ...]
    source: str = 'model_reading_unconfirmed'

    def to_dict(self):
        return dict(asdict(self), semantic_correctness='not_proven',
                    repair_authorized=False, whole_spec_coverage='not_proven')


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _numeric_parameters(parameters,signals,contract):
    literal=parameters.get('reset_value')
    if not isinstance(literal,dict):return parameters,None
    name=signals.get('output')
    port=next((p for p in contract.ports if p.name==name and p.direction=='output' and p.width_known),None)
    if port is None:raise ValueError('numeric value representation lacks a public output width')
    from fpga_agent.test_scenarios import decode_value_representation
    resolved=decode_value_representation(literal,port.width)
    if resolved is None:raise ValueError('invalid numeric value encoding or operand')
    return dict(parameters,reset_value=resolved),dict(field='reset_value',output=name,width=port.width,
        encoding=literal['encoding'],operand=literal['value'],resolved_value=resolved,semantic_correctness='not_proven')


def validate_relation(row, prompt, contract):
    if not isinstance(row, dict):raise ValueError('relation is not an object')
    kind,signals,parameters,quotes=(row.get(k) for k in ('kind','signals','parameters','quotes'))
    if not isinstance(signals,dict) or not isinstance(parameters,dict):raise ValueError('missing typed roles/parameters')
    parameters,_=_numeric_parameters(parameters,signals,contract)
    if not isinstance(quotes,(tuple,list)) or not 1<=len(quotes)<=4:raise ValueError('one to four public excerpts required')
    quotes=tuple(canonical_public_quote(q,prompt) for q in quotes)
    if any(q is None or len(q)>1600 for q in quotes):raise ValueError('evidence is not a bounded public excerpt')
    ports={p.name:p for p in contract.ports}
    if any(not isinstance(n,str) or n not in ports for n in signals.values()):raise ValueError('unbound signal role')
    if len(set(signals.values()))!=len(signals):raise ValueError('conflicting signal roles')
    from fpga_agent.vector_relations import KINDS, validate_vector
    if kind in KINDS:
        validate_vector(kind,signals,parameters,contract)
        from fpga_agent.public_numeric_evidence import relation_numeric_conflicts
        conflicts=relation_numeric_conflicts(row,prompt)
        if conflicts:raise ValueError('; '.join(conflicts))
    elif kind=='combinational':
        if signals or set(parameters)!={'expressions'}:
            raise ValueError('combinational expressions bind public ports directly')
        from fpga_agent.expression_relations import compile_expressions
        compile_expressions(parameters['expressions'], contract)
    elif kind=='index_binding':
        if set(signals)!={'vector'} or set(parameters)!={'logical_indices','physical_indices'}:raise ValueError('unsupported binding relation')
        port=ports[signals['vector']];logical,physical=(parameters[k] for k in ('logical_indices','physical_indices'))
        if (port.direction!='input' or not port.width_known or port.packed_range is not None
                or not 2<=port.width<=8 or not isinstance(logical,list) or not isinstance(physical,list)
                or len(logical)!=port.width or len(physical)!=port.width
                or any(type(x) is not int for x in logical+physical)
                or len(set(logical))!=port.width or set(physical)!=set(range(port.width))):
            raise ValueError('binding must be a full width-only input bijection; explicit ranges are immutable')
        referenced={int(n) for n in re.findall(rf'\b{re.escape(port.name)}\[\s*(-?\d+)\s*\]',prompt)}
        if set(logical)!=referenced:raise ValueError('logical labels do not match the public references')
    elif kind=='counter':
        from fpga_agent.public_counter import validate_counter
        validate_counter(signals,parameters,contract)
    elif kind=='state_machine':
        from fpga_agent.state_relations import compile_state_machine
        # Input domains are interface facts, not another semantic answer for
        # the reader to duplicate. Explicitly supplied mismatches still fail.
        if 'inputs' not in parameters:
            excluded=set(signals.values())
            if set(signals)=={'state'}:excluded.update(contract.clock_ports)
            parameters=dict(parameters,inputs=[p.name for p in contract.ports
                if p.direction=='input' and p.name not in excluded])
        compile_state_machine(signals,parameters,contract)
    elif kind in {'sequence_match','window_count'}:
        # Output polarity is behavior, not a property of the port name. Old
        # reading packets omit it and remain advisory with their original value.
        if 'output_active_value' in parameters:
            if type(parameters['output_active_value']) is not int or parameters['output_active_value'] not in (0,1):
                raise ValueError('unsupported output value')
            parameters=dict(parameters)
            active=parameters.pop('output_active_value')
        else:active=None
        required={'clock','reset','sample','output'} | ({'start'} if kind=='window_count' else set())
        if set(signals)!=required:raise ValueError('unsupported temporal roles')
        if any(ports[n].width!=1 or not ports[n].width_known for n in signals.values()):raise ValueError('temporal roles must be scalar')
        if (tuple(contract.clock_ports)!=(signals['clock'],) or tuple(contract.reset_ports)!=(signals['reset'],)
                or contract.clock_edge not in {'posedge','negedge'}
                or contract.latency_cycles not in {None,0}
                or contract.reset_style not in {'synchronous','asynchronous'}
                or contract.reset_polarity not in {'active_high','active_low'}):raise ValueError('unestablished public clock/reset contract')
        if (ports[signals['output']].direction!='output' or any(ports[n].direction!='input' for role,n in signals.items() if role!='output')
                or set(signals.values())!=set(ports)):raise ValueError('unmodeled interface behavior')
        if kind=='sequence_match':
            if (set(parameters)!={'pattern','overlap','timing'} or parameters['timing'] not in {'mealy','moore'}
                    or type(parameters['overlap']) is not bool or not isinstance(parameters['pattern'],str)
                    or not re.fullmatch('[01]{2,8}',parameters['pattern'])):raise ValueError('unsupported sequence relation')
        else:
            if (set(parameters)!={'length','count','value','repeat','start_once'}
                    or not _integer(parameters['length'],2,8)
                    or not _integer(parameters['count'],0,parameters['length'])
                    or parameters['value'] not in (0,1) or type(parameters['value']) is not int
                    or parameters['repeat'] is not True or parameters['start_once'] is not True):raise ValueError('unsupported window relation')
        if active is not None:parameters=dict(parameters,output_active_value=active)
    else:raise ValueError('unsupported relation kind')
    return BehaviorRelation(kind,dict(signals),dict(parameters),quotes)


def reading_relations(reading, prompt, contract):
    rows=reading.get('behavior_relations',[]) if isinstance(reading,dict) else []
    accepted,rejected,encodings=[],[],[]
    if not isinstance(rows,list):rows=[];rejected.append('optional relations must be a list')
    for i,row in enumerate(rows[:3]):
        try:
            if isinstance(row,dict) and isinstance((row.get('parameters') or {}).get('reset_value'),dict):
                parameters,encoding=_numeric_parameters(row['parameters'],row.get('signals') or {},contract)
                row=dict(row,parameters=parameters)
                encodings.append(dict(relation=i,**encoding))
            if (isinstance(row,dict) and row.get('kind') in {'vector_modes','cell_update'}
                    and 'load' in (row.get('signals') or {})
                    and 'load_expression' not in (row.get('parameters') or {})):
                raise ValueError('reading load relation requires an explicit load_expression; no default data formula')
            relation=validate_relation(row,prompt,contract)
            if relation not in accepted:accepted.append(relation)
        except (ValueError,TypeError,KeyError) as error:
            rejected.append(f'relation {i}: {error}')
    if len(rows)>3:rejected.append('additional optional relations omitted by bounded extraction')
    return {'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(),
            'relations':[r.to_dict() for r in accepted],'rejected':rejected,'value_encodings':encodings,
            'semantic_correctness':'not_proven','affects_route':False,'repair_authorized':False}


def _number(text):
    words=('zero','one','two','three','four','five','six','seven','eight')
    return int(text) if text.isdigit() else words.index(text.lower()) if text.lower() in words else None


def _literal_output_value(prompt, output, kind, pattern=None, count_condition=None):
    """Recognize a complete output clause; unexplained mentions deny authority.

    This is deliberately not a keyword vote. Unsupported qualifications remain
    advisory rather than silently inheriting the matcher's active-high oracle.
    """
    body=re.sub(r'^\s*[-*]?\s*(?:input|output)\s+[^\n]+$', '', prompt, flags=re.M|re.I)
    text=re.sub(r'\s+',' ',body)
    name=re.escape(output)
    if kind=='sequence_match':
        clause=rf'\b(?:Output\s+)?{name}\s+is\s+(?:active-(?:low|high):\s*it is\s+)?([01])\s+on a match\s+and\s+([01])\s+otherwise\s*\.'
    else:
        clause=rf'\bIf\s+\w+\s*=\s*[01]\s+in exactly\s+\w+\s+of these clock cycles,\s*(?:assert\s+{name}|set\s+{name}\s+to\s+([01]))\s+in the following clock cycle,\s*otherwise\s+(zero|one|[01])\s*\.'
    matches=[(m, int(m[1]) if m[1] is not None else 1, _number(m[2].lower()))
             for m in re.finditer(clause,text,re.I)]
    if kind=='sequence_match' and pattern:
        asserted=rf'\b(?:Your FSM should have an output signal,\s*)?{name},\s*that is asserted to logic-([01]) when the ["\']{re.escape(pattern)}["\'] sequence is detected\s*\.'
        matches += [(m,int(m[1]),1-int(m[1])) for m in re.finditer(asserted,text,re.I)]
    if kind=='window_count':
        separate=rf'\bIf\s+\w+\s*=\s*[01]\s+in exactly\s+\w+\s+of these clock cycles,\s*then the FSM has to set an output\s+{name}\s+to\s+([01])\s+in the following clock cycle\.\s*Otherwise\s+{name}\s+has to be\s+([01])\s*\.'
        matches += [(m,int(m[1]),int(m[2])) for m in re.finditer(separate,text,re.I)]
    if len(matches)!=1:return None
    match,active,idle=matches[0]
    if count_condition and not match[0].lower().startswith('if '+count_condition.lower()+','):
        return None
    if idle!=1-active:return None
    # Contradictory polarity annotations are not ignored.
    annotation=re.search(r'active-(low|high)',match[0],re.I)
    if annotation and active!=int(annotation[1].lower()=='high'):return None
    remainder=text[:match.start()]+' '+text[match.end():]
    if re.search(rf'\b{name}\b',remainder):return None
    return active


def literal_temporal_relation(prompt, contract):
    """Read complete explicit relations, not a family label alone."""
    from fpga_agent.public_counter import literal_counter_relation
    counter=literal_counter_relation(prompt,contract)
    if counter:return counter
    ports={p.name:p for p in contract.ports}
    if len(contract.clock_ports)!=1 or len(contract.reset_ports)!=1:return None
    outputs=[p.name for p in ports.values() if p.direction=='output']
    data=[p.name for p in ports.values() if p.direction=='input' and p.name not in contract.clock_ports+contract.reset_ports]
    if len(outputs)!=1:return None
    roles={'clock':contract.clock_ports[0],'reset':contract.reset_ports[0],'output':outputs[0]}
    text=re.sub(r'\s+',' ',prompt)
    # Keep source fragments intact for provenance; relations below are finite
    # algorithms, not equations or expected values supplied by a model.
    if len(data)==1:
        pattern=re.search(r'\b(?:recognizes?|detects?)\s+(?:the\s+)?(?:sequence|pattern)\s+["\']([01]{2,8})["\']',text,re.I)
        if pattern and re.search(r'\b(?:not|never)\s*$',text[max(0,pattern.start()-14):pattern.start()],re.I):pattern=None
        timing=set(m.lower() for m in re.findall(r'\b(Mealy|Moore)(?:-type)?\b',text,re.I))
        overlaps=list(re.finditer(r'\b(?:recognize|detect|allow|support)\w*\s+overlapping\s+(?:sequences|matches|patterns)\b',text,re.I))
        positive=any(not re.search(r'\bnot\s*$',text[max(0,m.start()-12):m.start()],re.I) for m in overlaps)
        negative=bool(re.search(r'\b(?:non[- ]overlapping|without overlaps?|no overlapping|not\s+(?:recognize|detect|allow|support)\w*\s+overlapping)\b',text,re.I))
        if pattern and len(timing)==1 and positive!=negative and re.search(rf'\b{re.escape(data[0])}\b',text):
            row={'kind':'sequence_match','signals':dict(roles,sample=data[0]),
                 'parameters':{'pattern':pattern[1],'overlap':positive,'timing':timing.pop()},
                 'quotes':[prompt[prompt.find('The module should'):] if 'The module should' in prompt else prompt.strip()]}
            active=_literal_output_value(prompt,outputs[0],'sequence_match',pattern[1])
            if active is not None:row['parameters']['output_active_value']=active
            try:return replace(validate_relation(row,prompt,contract),source='literal_public_relation' if active is not None else 'literal_relation_unconfirmed_output')
            except ValueError:return None
    if len(data)==2:
        if re.search(r'\b(?:sliding|overlapping)\s+windows?\b',text,re.I):return None
        for sample in data:
            other=next(n for n in data if n!=sample)
            window=re.search(rf'\b(?:examines?|samples?|checks?|observes?)\s+(?:the value of\s+)?(?:the\s+)?(?:input\s+)?{re.escape(sample)}\s+(?:in|over|during)\s+the\s+next\s+(\w+)\s+(?:clock\s+)?cycles',text,re.I)
            count=re.search(rf'\b{re.escape(sample)}\s*=\s*([01])\s+in\s+exactly\s+(\w+)\s+of\s+these\s+(?:clock\s+)?cycles',text,re.I)
            start=re.search(rf'\bmoves?\s+to\s+state\s+\w+\s+when\s+{re.escape(other)}\s*=\s*1\b',text,re.I)
            if (window and count and start and re.search(r'\bfollowing clock cycle\b',text,re.I)
                    and re.search(r'\bcontinues checking\b',text,re.I)
                    and re.search(rf'\b{re.escape(other)}\s+input is used only in state\b',text,re.I)):
                row={'kind':'window_count','signals':dict(roles,sample=sample,start=other),
                     'parameters':{'length':_number(window[1]),'count':_number(count[2]),
                                   'value':int(count[1]),'repeat':True,'start_once':True},
                     'quotes':[prompt[prompt.find('The module should'):] if 'The module should' in prompt else prompt.strip()]}
                active=_literal_output_value(prompt,outputs[0],'window_count',count_condition=count[0])
                if active is not None:row['parameters']['output_active_value']=active
                try:return replace(validate_relation(row,prompt,contract),source='literal_public_relation' if active is not None else 'literal_relation_unconfirmed_output')
                except ValueError:return None
    return None


def resolve_relations(rows, prompt, contract):
    packet=reading_relations({'behavior_relations':rows or []},prompt,contract)
    relations=[validate_relation(row,prompt,contract) for row in packet['relations']]
    bindings={};conflicts=[];ambiguous=set()
    for r in relations:
        if r.kind!='index_binding':continue
        name=r.signals['vector'];mapping=dict(zip(r.parameters['logical_indices'],r.parameters['physical_indices']))
        if name in bindings and bindings[name]!=mapping:ambiguous.add(name)
        bindings[name]=mapping
    for name in ambiguous:
        bindings.pop(name,None);conflicts.append('competing input label interpretations: '+name)
    literal=literal_temporal_relation(prompt,contract)
    proposals=[r for r in relations if r.kind in {'sequence_match','window_count','counter'}]
    if literal and (literal.source=='literal_public_relation' or not proposals):
        for r in proposals:
            if (r.kind,r.signals,r.parameters)!=(literal.kind,literal.signals,literal.parameters):
                conflicts.append('reading interpretation differs from an explicit literal relation; no override')
        temporal=literal
    else:
        identities={json.dumps([r.kind,r.signals,r.parameters],sort_keys=True) for r in proposals}
        temporal=proposals[0] if len(identities)==1 else None
        if len(identities)>1:conflicts.append('competing temporal interpretations remain unverified')
    state_rows=[r for r in relations if r.kind=='state_machine']
    identities={json.dumps([r.signals,r.parameters],sort_keys=True) for r in state_rows}
    state_relation=state_rows[0] if len(identities)==1 else None
    if len(identities)>1:conflicts.append('competing state relations remain unverified')
    from fpga_agent.vector_relations import KINDS
    vector_rows=[r for r in relations if r.kind in KINDS]
    identities={json.dumps([r.kind,r.signals,r.parameters],sort_keys=True) for r in vector_rows}
    vector=vector_rows[0] if len(identities)==1 else None
    if len(identities)>1:conflicts.append('competing vector interpretations remain unverified')
    combinational = [r for r in relations if r.kind=='combinational']
    definitions={}
    for relation in combinational:
        for output,expression in relation.parameters['expressions'].items():
            definitions.setdefault(output,set()).add(re.sub(r'\s+','',expression))
    for output,values in definitions.items():
        if len(values)>1:conflicts.append('competing combinational interpretations remain unverified: '+output)
    return bindings,temporal,dict(packet,conflicts=conflicts,
        selected_vector=vector.to_dict() if vector else None,
        selected_combinational=[r.to_dict() for r in combinational],
        selected_state_machine=state_relation.to_dict() if state_relation else None,
        selected_temporal=temporal.to_dict() if temporal else None,
        binding_authority='unconfirmed',adds_model_calls=False)
