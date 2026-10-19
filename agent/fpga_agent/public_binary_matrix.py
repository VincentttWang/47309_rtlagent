"""Literal public binary matrices; no logic minimization or RTL solution synthesis."""
from __future__ import annotations
import re


def _axis(label, bits):
    """Decode only a uniquely tokenizable sequence of declared input bits."""
    compact = re.sub(r"[\s,]+", "", label)
    def scan(offset, prefix):
        if len(paths) > 2: return
        if offset == len(compact):
            paths.append(prefix); return
        if len(prefix)>=len(bits):return
        for token, bit in bits.items():
            if compact.startswith(token, offset): scan(offset+len(token), prefix+[bit])
    paths = []
    scan(0, [])
    return paths[0] if len(paths)==1 and len(set(paths[0]))==len(paths[0]) else None


def _indices(port):
    """Public declaration order (MSB to LSB), not assumed numeric direction."""
    if not port.width_known:
        return None
    if port.packed_range is None:
        return list(reversed(range(port.width)))
    match=re.fullmatch(r'\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]',port.packed_range)
    if not match:return None
    left,right=map(int,match.groups())
    if abs(left-right)+1!=port.width:return None
    return list(range(left,right+(1 if right>=left else -1),1 if right>=left else -1))


def _matrix_axes(inputs, column_label, row_label, bindings=None):
    tokens={}
    for p in inputs:
        if p.width==1:
            tokens[p.name]=(p.name,_indices(p)[0])
            if p.packed_range is not None:tokens[f'{p.name}[{_indices(p)[0]}]']=(p.name,_indices(p)[0])
        else:
            for bit in _indices(p):tokens[f'{p.name}[{bit}]']=(p.name,bit)
    column_bits,row_bits=_axis(column_label,tokens),_axis(row_label,tokens)
    count=sum(p.width for p in inputs)
    def complete():
        return (column_bits and row_bits and len(column_bits+row_bits)==count
                and len(set(column_bits+row_bits))==count)
    basis='declared_indices'
    if not complete() and bindings:
        # Reader-proposed bijections are useful interpretations, never literal
        # public declarations. Explicitly bounded interfaces are immutable.
        for p in inputs:
            mapping=bindings.get(p.name,{})
            if (p.packed_range is not None or set(mapping.values())!=set(_indices(p))
                    or len(mapping)!=p.width or len(set(mapping.values()))!=p.width):continue
            for key in list(tokens):
                if tokens[key][0]==p.name:del tokens[key]
            tokens.update({f'{p.name}[{logical}]':(p.name,physical) for logical,physical in mapping.items()})
        column_bits,row_bits=_axis(column_label,tokens),_axis(row_label,tokens)
        if complete():return column_bits,row_bits,'model_binding_unconfirmed',tokens
    if not complete():
        # Full 1..N variable labels may be ordinal names on a width-only port.
        # Record this interpretation; it is NOT an explicit public index map.
        # Never reinterpret an explicitly bounded public interface.
        labels=column_label+' '+row_label
        changed=False
        for p in inputs:
            if p.width<=1 or p.packed_range is not None:continue
            referenced={int(i) for i in re.findall(rf'\b{re.escape(p.name)}\[\s*(-?\d+)\s*\]',labels)}
            if referenced!=set(range(1,p.width+1)):continue
            for key in list(tokens):
                if tokens[key][0]==p.name:del tokens[key]
            for ordinal,bit in enumerate(reversed(_indices(p)),1):
                tokens[f'{p.name}[{ordinal}]']=(p.name,bit)
            changed=True
        if not changed:return None
        column_bits,row_bits=_axis(column_label,tokens),_axis(row_label,tokens)
        if not complete():return None
        basis='ordinal_labels_unconfirmed'
    return column_bits,row_bits,basis,tokens


def explicit_binary_matrix(contract, prompt, *, evidence=None, bindings=None):
    """Return every literal cell; None denotes an explicitly defined don't-care.

    Optional evidence distinguishes exact public indices from an unconfirmed
    ordinal-label interpretation. No answer logic or RTL solution is generated.
    """
    if evidence is not None:
        evidence.clear()
        evidence.update(status='unsupported',reason='no complete uniquely mapped matrix')
    if contract.state_required or contract.clock_ports:
        return None
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(outputs)!=1 or outputs[0].width!=1 or any(_indices(p) is None for p in inputs):
        return None
    count=sum(p.width for p in inputs)
    if not 2<=count<=8:return None
    dont_care={m.lower() for m in re.findall(
        r"\b([dx])\s+(?:is|means|denotes)\s+(?:a\s+)?don['’]t[- ]care",prompt,re.I)}
    lines=prompt.splitlines();found=[]
    for i,line in enumerate(lines):
        match=re.fullmatch(r'\s*(.+?)\s+([01]+(?:\s+[01]+)+)\s*',line)
        if not match or i==0:continue
        columns=match[2].split()
        axes=_matrix_axes(inputs,lines[i-1].strip(),match[1],bindings)
        if axes is None:continue
        column_bits,row_bits,basis,tokens=axes
        if (len(columns)!=2**len(column_bits) or len(set(columns))!=len(columns)
                or any(len(x)!=len(column_bits) for x in columns)):continue
        rows=[]
        for following in lines[i+1:]:
            row=re.fullmatch(r'\s*([01]+)\s*\|\s*(.*?)\s*\|\s*',following)
            if row is None:break
            cells=[c.strip().lower() for c in row[2].split('|')]
            if len(cells)!=len(columns) or any(c not in {'0','1'}|dont_care for c in cells):break
            rows.append((row[1],cells))
        if (len(rows)!=2**len(row_bits) or len({r[0] for r in rows})!=len(rows)
                or any(len(r[0])!=len(row_bits) for r in rows)):continue
        if any('|' in x for x in lines[i+1+len(rows):i+2+len(rows)]):continue
        ordered=[(p.name,b) for p in inputs for b in _indices(p)]
        values={};cells_evidence=[]
        for row,cells in rows:
            for col,cell in zip(columns,cells):
                assignment=dict(zip(row_bits+column_bits,row+col))
                index=int(''.join(assignment[b] for b in ordered),2)
                values[index]=int(cell) if cell in {'0','1'} else None
                cells_evidence.append(dict(row=row,column=col,input_value=index,
                    inputs={p.name:int(''.join(assignment[p.name,b] for b in _indices(p)),2)
                            for p in inputs}, expected=values[index],
                    care=values[index] is not None,symbol=cell))
        if len(values)==2**count and any(v is not None for v in values.values()):
            metadata=dict(status='parsed',mapping_basis=basis,
                public_indices_verified=basis=='declared_indices',
                column_label=lines[i-1].strip(),row_label=match[1],
                bindings={name:dict(port=bit[0],index=bit[1]) for name,bit in tokens.items()},
                checked_inputs=sorted(k for k,v in values.items() if v is not None),
                ignored_inputs=sorted(k for k,v in values.items() if v is None),
                point_to_input=sorted(k for k,v in values.items() if v is not None),
                dont_care_symbols=sorted(dont_care))
            metadata.update(column_bits=[dict(port=n,index=b) for n,b in column_bits],
                row_bits=[dict(port=n,index=b) for n,b in row_bits],
                packed_order=[dict(port=n,index=b) for n,b in ordered],cells=cells_evidence,
                mapping_obligation=('none' if basis=='declared_indices' else
                    'Public logical labels are not declared packed indices; verify this bijection before using failed points for repair.'),
                whole_spec_coverage='not_proven')
            found.append(((inputs,outputs[0],values),metadata))
    if len(found)!=1:return None
    if evidence is not None:evidence.update(found[0][1])
    return found[0][0]


def public_mapping_packet(contract, prompt):
    """Share established coordinate facts, never feed an unconfirmed oracle back.

    Matrix content remains in the original public prompt. Only a uniquely bound
    declaration may provide physical bit order to generation as an established
    constraint. An ordinal proposal is recorded separately for adjudication.
    """
    evidence={}
    parsed=explicit_binary_matrix(contract,prompt,evidence=evidence)
    if parsed is None:return dict(status='unavailable',whole_spec_coverage='not_proven')
    keys=('column_label','row_label','column_bits','row_bits','packed_order','mapping_basis')
    packet={k:evidence[k] for k in keys}
    packet.update(status='confirmed_literal' if evidence['public_indices_verified'] else 'unconfirmed',
                  provenance='public_declaration_and_table_labels',whole_spec_coverage='not_proven')
    if not evidence['public_indices_verified']:
        packet={k:v for k,v in packet.items() if k not in {'column_bits','row_bits','packed_order'}}
        packet['obligation']=evidence['mapping_obligation']
    return packet
