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
        for token, bit in bits.items():
            if compact.startswith(token, offset): scan(offset+len(token), prefix+[bit])
    paths = []
    scan(0, [])
    return paths[0] if len(paths)==1 and len(set(paths[0]))==len(paths[0]) else None


def explicit_binary_matrix(contract, prompt):
    if contract.state_required or contract.clock_ports:
        return None
    inputs=[p for p in contract.ports if p.direction=='input']
    outputs=[p for p in contract.ports if p.direction=='output']
    if len(outputs)!=1 or outputs[0].width!=1 or any(not p.width_known or not p.canonical_indexing for p in inputs):
        return None
    count=sum(p.width for p in inputs)
    if not 2<=count<=8:return None
    tokens={}
    for p in inputs:
        if p.width==1:tokens[p.name]=(p.name,0)
        else:
            for bit in range(p.width):tokens[f'{p.name}[{bit}]']=(p.name,bit)
    lines=prompt.splitlines();found=[]
    for i,line in enumerate(lines):
        match=re.fullmatch(r'\s*(.+?)\s+([01]+(?:\s+[01]+)+)\s*',line)
        if not match or i==0:continue
        columns=match[2].split();column_bits=_axis(lines[i-1].strip(),tokens);row_bits=_axis(match[1],tokens)
        if not column_bits or not row_bits or len(set(column_bits+row_bits))!=count:continue
        if (len(columns)!=2**len(column_bits) or len(set(columns))!=len(columns)
                or any(len(x)!=len(column_bits) for x in columns)):continue
        rows=[]
        for following in lines[i+1:]:
            row=re.fullmatch(r'\s*([01]+)\s*\|\s*((?:[01]\s*\|\s*)+)\s*',following)
            if row is None:break
            cells=re.findall('[01]',row[2])
            if len(cells)!=len(columns):break
            rows.append((row[1],cells))
        if (len(rows)!=2**len(row_bits) or len({r[0] for r in rows})!=len(rows)
                or any(len(r[0])!=len(row_bits) for r in rows)):continue
        if any('|' in x for x in lines[i+1+len(rows):i+2+len(rows)]):continue
        ordered=[(p.name,b) for p in inputs for b in reversed(range(p.width))]
        values={}
        for row,cells in rows:
            for col,cell in zip(columns,cells):
                assignment=dict(zip(row_bits+column_bits,row+col))
                index=int(''.join(assignment[b] for b in ordered),2)
                values[index]=int(cell)
        if len(values)==2**count:found.append((inputs,outputs[0],values))
    return found[0] if len(found)==1 else None
