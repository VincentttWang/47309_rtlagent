"""Public state tables/edge lists with explicit external state bindings.

No private encoding, transition, output or illegal-state value is guessed.
The result describes public combinational logic, never a full sequential FSM.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import re


@dataclass(frozen=True)
class StateLogic:
    state: str
    control: str
    encodings: dict
    rows: dict
    bindings: tuple  # output, 'next' or 'moore', bit index
    one_hot: bool
    multi_hot: bool

    def to_dict(self):
        return dict(asdict(self), source='literal_public_state_logic',
                    illegal_states='not_specified', whole_spec_coverage='not_proven')


def _graph_rows(prompt):
    rows, outputs = {}, {}
    for line in prompt.splitlines():
        m=re.fullmatch(r'\s*([A-Za-z_]\w*)\s*\(\s*([01](?:\s*,\s*[01])*)\s*\)'
                       r'\s*--([01])-->\s*([A-Za-z_]\w*)\s*', line)
        if not m: continue
        state, bits, value, target = m.groups()
        out=tuple(int(x.strip()) for x in bits.split(','))
        if (state,int(value)) in rows or (state in outputs and outputs[state]!=out):
            return None
        rows[state,int(value)]=target;outputs[state]=out
    if len(outputs)<2 or len({len(x) for x in outputs.values()})!=1:
        return None
    if set(rows)!={(state,value) for state in outputs for value in (0,1)}:
        return None
    if any(target not in outputs for target in rows.values()): return None
    return rows,outputs


def audit_state_plan(ir, contract, prompt):
    """Compare separately observable graph facts; no reset/encoding inference.

    Only a complete literal graph and matching public labels have authority.
    Unsupported plan predicates abstain instead of accepting or inventing them.
    """
    graph=_graph_rows(prompt)
    outputs=[p for p in contract.ports if p.direction=='output']
    controls=[p for p in contract.ports if p.direction=='input'
              and p.name not in contract.clock_ports+contract.reset_ports]
    if (graph is None or len(outputs)!=1 or outputs[0].width!=1 or
            len(controls)!=1 or controls[0].width!=1 or not contract.clock_ports):return []
    edges,values=graph
    if any(len(v)!=1 for v in values.values()):return []
    states={s.get('id') for s in ir.get('states',[]) if isinstance(s,dict) and isinstance(s.get('id'),str)}
    if states!=set(values):return []  # Renamed/private encodings are not equated by guess.
    issues=[];output=outputs[0].name;control=controls[0].name
    expected=sorted(s for s,v in values.items() if v==(1,))
    for row in ir.get('outputs',[]):
        if (isinstance(row,dict) and row.get('signal')==output and row.get('kind')=='state_decode'
                and isinstance(row.get('asserted_in'),list) and 'guard' not in row
                and all(isinstance(s,str) for s in row['asserted_in'])
                and set(row['asserted_in'])!=set(expected)):
            issues.append(dict(code='public_graph_output_conflict',message=
                f'Public graph output {output} is 1 in {expected}, not {row["asserted_in"]}. '
                'Revise only this output relation; correct transitions do not establish output correctness.'))
    observed={}
    for row in ir.get('transitions',[]):
        if not isinstance(row,dict) or 'guard' in row or not isinstance(row.get('from'),str):continue
        when=row.get('when')
        if (isinstance(when,list) and len(when)==1 and isinstance(when[0],dict)
                and when[0].get('signal')==control and type(when[0].get('value')) is int
                and when[0]['value'] in (0,1)):
            observed.setdefault((row.get('from'),when[0]['value']),[]).append(row.get('to'))
    for key,target in edges.items():
        actual=observed.get(key)
        if actual is not None and actual!=[target]:
            issues.append(dict(code='public_graph_transition_conflict',message=
                f'Public transition {key[0]} with {control}={key[1]} goes to {target}, not {actual}.'))
    return issues


def public_state_context(contract, prompt):
    """Reuse the checker's public encoding/binding, not a second solution parser."""
    table=extract_state_logic(contract,prompt)
    if table is None:return ''
    import json
    points=[]
    for state,(zero,one,moore) in table.rows.items():
        for value,target in enumerate((zero,one)):
            next_code=table.encodings[target]
            expected={name:(next_code if kind=='next_vector' else (next_code>>bit)&1
                if kind=='next' else moore[bit]) for name,kind,bit in table.bindings}
            points.append(dict(state_label=state,current_code=table.encodings[state],
                control_value=value,next_label=target,next_code=next_code,required_outputs=expected))
    return ('PUBLIC EXTERNAL-STATE BINDING (literal public graph and encoding only):\n'
        +json.dumps(dict(state_input=table.state,control_input=table.control,
            output_bindings=table.bindings,one_hot=table.one_hot,multi_hot_permitted=table.multi_hot,
            points=points[:32],omitted_points=max(0,len(points)-32)))
        +'\nCurrent state is supplied by an INPUT. Implement only the requested combinational '
         'outputs; do not create an internal state register or invent a clock/reset. '
         'These points are derived from public facts, not a replacement implementation. '
         'Reconcile every affected transition, code and target bit before returning RTL.'
        + (' Multiple active states are explicitly permitted: combine independent next/output '
           'contributions rather than using mutually-exclusive equality or priority branches. '
           'The listed single-state points are not the full multi-hot domain.' if table.multi_hot else ''))


def _graph_encodings(prompt, state_port, states):
    text=re.sub(r'\s+',' ',prompt)
    width=state_port.width
    # Named literal encodings need no special state-name or prose template.
    literals={}
    for name,size,bits in re.findall(r"\b([A-Za-z_]\w*)\s*=\s*(\d+)'b([01_]+)\b",text):
        if name not in states:continue
        bits=bits.replace('_','');value=int(bits,2)
        if int(size)!=width or len(bits)!=width or (name in literals and literals[name]!=value):return None
        literals[name]=value
    if literals:
        one_hot=bool(re.search(r'\bone[- ]hot\b',text,re.I))
        if set(literals)!=states or len(set(literals.values()))!=len(states):return None
        if one_hot and any(value<=0 or value&(value-1) for value in literals.values()):return None
        return literals,one_hot
    if re.search(r'\bone[- ]hot\b',text,re.I):
        # Explicit literal assignments: 000001(A), 000010(B), ...
        found={}
        for bits,name in re.findall(r"(?<![\w'])\b([01]+)\s*\(([A-Za-z_]\w*)\)",text):
            if name not in states:continue
            if name in found or len(bits)!=width:return None
            found[name]=int(bits,2)
        if not found:
            # Explicit indexed range aligned with a named numeric state range.
            pattern=(rf'\b{re.escape(state_port.name)}\[(\d+)\]\s+(?:through|to)\s+'
                     rf'{re.escape(state_port.name)}\[(\d+)\]\s+correspond\s+to\s+(?:the\s+)?states\s+'
                     r'([A-Za-z_]\w*?)(\d+)\s+(?:through|though|to)\s+\3(\d+)\s*,?\s*respectively')
            m=re.search(pattern,text,re.I)
            if not m:return None
            lo,hi,start,end=map(int,(m[1],m[2],m[4],m[5]))
            if hi-lo!=end-start or lo<0 or hi>=width:return None
            found={m[3]+str(n):1<<(lo+n-start) for n in range(start,end+1)}
        if (set(found)!=states or len(set(found.values()))!=len(states)
                or any(value<=0 or value&(value-1) for value in found.values())):return None
        return found,True
    # Explicit binary state sequence, bounded by both state/code endpoints.
    pattern=(rf'\bstate\s+codes\s+{re.escape(state_port.name)}\s*=\s*([01]+)\s*,\s*([01]+)\s*,\s*'
             r'(?:\.\.\.|…)\s*,\s*([01]+)\s+for\s+states\s+([A-Z])\s*,\s*([A-Z])\s*,\s*'
             r'(?:\.\.\.|…)\s*,\s*([A-Z])\s*,?\s*respectively')
    m=re.search(pattern,text)
    if not m or any(len(m[i])!=width for i in (1,2,3)):return None
    names=[chr(n) for n in range(ord(m[4]),ord(m[6])+1)]
    first,last=int(m[1],2),int(m[3],2)
    if (set(names)!=states or len(names)<2 or names[1]!=m[5]
            or int(m[2],2)!=first+1 or last-first+1!=len(names)):return None
    return dict(zip(names,range(first,last+1))),False


def extract_state_logic(contract, prompt):
    """Only externally supplied state, with a complete binary transition list."""
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    vectors=[p for p in inputs if p.width>1]
    if (len(vectors)!=1 or contract.reset_ports or not outputs or
            any(not p.width_known or p.signed or not p.canonical_indexing for p in contract.ports)):
        return None
    state=vectors[0]
    if not 2<=state.width<=10:return None
    controls=[p for p in inputs if p.name!=state.name and p.name not in contract.clock_ports]
    if len(controls)!=1 or controls[0].width!=1:return None
    text=re.sub(r'\s+',' ',prompt); control=controls[0]
    rows={};encodings={};bindings=[];one_hot=False;multi_hot=False
    # Numeric public table explicitly identifies current state and input columns.
    header=re.search(rf'Present state input\s+{re.escape(state.name)}\[(?P<hi>\d+):(?P<lo>\d+)\]\s*\|\s*'
        rf'Next state\s+(?P<next>[A-Za-z_]\w*)\[(?P=hi):(?P=lo)\]\s+when\s+{re.escape(control.name)}=0,\s*'
        rf'Next state\s+(?P=next)\[(?P=hi):(?P=lo)\]\s+when\s+{re.escape(control.name)}=1\s*\|\s*Output\s+(?P<out>[A-Za-z_]\w*)',text,re.I)
    if header:
        if int(header['hi'])!=state.width-1 or int(header['lo'])!=0:return None
        for line in prompt.splitlines():
            m=re.fullmatch(r'\s*([01]+)\s*\|\s*([01]+)\s*,\s*([01]+)\s*\|\s*([01])\s*',line)
            if not m:continue
            if any(len(m[i])!=state.width for i in (1,2,3)) or m[1] in encodings:return None
            encodings[m[1]]=int(m[1],2)
            rows[m[1]]=(m[2],m[3],(int(m[4]),))
        if len(rows)<2 or any(target not in rows for row in rows.values() for target in row[:2]):return None
        for p in outputs:
            if p.name==header['out'] and p.width==1:bindings.append((p.name,'moore',0));continue
            m=re.search(rf'\boutput\s+(?:signal\s+)?{re.escape(p.name)}\s+is\s+'
                        rf'{re.escape(header["next"])}\[(\d+)\]',text,re.I)
            if not m or p.width!=1 or int(m[1])>=state.width:return None
            bindings.append((p.name,'next',int(m[1])))
    else:
        parsed=_graph_rows(prompt)
        if parsed is None:return None
        edges,annotations=parsed
        encoding=_graph_encodings(prompt,state,set(annotations))
        if encoding is None:return None
        encodings,one_hot=encoding
        rows={s:(edges[s,0],edges[s,1],annotations[s]) for s in annotations}
        multi_hot=one_hot and bool(re.search(r'\b(?:combination|combinational)\s+of\s+multiple\s+states\b',text,re.I))
        moore_names=None
        quoted=re.search(r'outputs\s+are\s+given\s+as\s+["\(\s]*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)',text,re.I)
        if quoted:moore_names=(quoted[1],quoted[2])
        for p in outputs:
            bit=re.search(rf'\boutput\s+(?:signal\s+)?{re.escape(p.name)}\s+(?:should be|is)\s+'
                          rf'(?:the input of state flip-flop\s+)?{re.escape(state.name)}\[(\d+)\]',text,re.I)
            if bit:
                if p.width!=1 or int(bit[1])>=state.width:return None
                bindings.append((p.name,'next',int(bit[1])));continue
            vector=(p.width==state.width and re.search(
                rf'(?:\bnext[- ]state\s+(?:signal|output|vector)\s+{re.escape(p.name)}\b|'
                rf'\b{re.escape(p.name)}\[\d+\]\s+(?:through|to)\s+{re.escape(p.name)}\[\d+\]\s+'
                r'correspond\s+to\s+the\s+transition\s+to\s+next\s+states)',text,re.I))
            if vector:bindings.append((p.name,'next_vector',0));continue
            if moore_names and p.name in moore_names and p.width==1:
                bindings.append((p.name,'moore',moore_names.index(p.name)));continue
            return None
    if not bindings or any(index>=len(next(iter(rows.values()))[2]) for _,kind,index in bindings if kind=='moore'):
        return None
    return StateLogic(state.name,control.name,encodings,rows,tuple(bindings),one_hot,multi_hot)
