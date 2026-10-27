"""Bounded public-model relations versus simple sampled RTL assignments.

No task-family dispatch. Unsupported syntax/state observability abstains.
Model agreement is semantic evidence, never an executed test or proof.
"""
from __future__ import annotations
import itertools
import json
import re
import time

from fpga_agent.behavior_coverage import canonical_public_quote
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.review_evidence import packed_value, _packing_source_widths


RELATION_SANITY = """For any transformation, distinguish data transfer order,
physical destination/source indices, and observation time. These are different
facts. Derive one complete non-palindromic transaction/word trace independently
of the single-step equation, then check their agreement. A bit arriving first
is not necessarily written directly to its final bit position. Never infer
initial state from an absent reset. Establish state through public stimulus or
state a symbolic pre-state. Do not assume a conventional direction/priority.
For tables bind each cell to its explicit row AND column labels before simplifying.
"""


def sampled_assignments(source, contract):
    clean=re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"',' ',source,flags=re.S)
    blocks=list(re.finditer(r'\balways(?:_ff)?\s*@\s*\(\s*posedge\s+(\w+)\s*\)\s*begin\s*'
        r'(.*?)\s*end\s*(?=endmodule|always|assign|$)',clean,re.S))
    if len(blocks)!=1 or blocks[0][1] not in contract.clock_ports:return []
    body=blocks[0][2].strip();branches=[];previous=[]
    while body:
        match=re.match(r'if\s*\(\s*(!?\s*[A-Za-z_]\w*)\s*\)\s*(?:begin\s*)?'
            r'([A-Za-z_]\w*)\s*<=\s*([^;]+);\s*(?:end\b\s*)?',body)
        if match is None:return []
        branches.append(dict(guard=match[1].replace(' ',''),prior=list(previous),
                             state=match[2],expression=match[3].strip()))
        previous.append(branches[-1]['guard']);body=body[match.end():].strip()
        if not body:break
        if not body.startswith('else'):return []
        body=body[4:].strip()
        if not body.startswith('if'):
            match=re.fullmatch(r'(?:begin\s*)?([A-Za-z_]\w*)\s*<=\s*([^;]+);\s*(?:end)?',body,re.S)
            if match is None:return []
            branches.append(dict(guard=None,prior=list(previous),state=match[1],expression=match[2].strip()))
            body=''
    if len(re.findall(r'\b\w+\s*<=',clean))!=len(branches):return []
    output_names={p.name for p in contract.ports if p.direction=='output'}
    aliases={name:name for name in output_names}
    for public,internal in re.findall(r'\bassign\s+(\w+)\s*=\s*(\w+)\s*;',clean):
        if public in output_names and internal not in aliases:aliases[internal]=public
    return [dict(b,output=aliases[b['state']]) for b in branches if b['state'] in aliases]


def _guard(text, values):
    if text is None:return True
    name=text.lstrip('!')
    if name not in values:raise ValueError('unsupported internal guard')
    return not bool(values[name]) if text.startswith('!') else bool(values[name])


def audit_sampled_relations(*,client,model,task,source,run_dir,timeout_seconds,seed):
    result={'status':'unknown','diagnostics':[],'evidence':[],
            'scope':'independent model relations plus bounded old-state arithmetic, not simulation'}
    contract=extract_design_contract(task.prompt)
    assignments=sampled_assignments(source,contract)
    _,actual_widths=_packing_source_widths(source)
    port_widths={p.name:p.width for p in contract.ports if p.direction=='output'}
    assignments=[a for a in assignments if actual_widths.get(a['state'])==port_widths.get(a['output'])]
    if not assignments:return dict(result,reason='sampled syntax or observable state unsupported')
    inputs={p.name:p.width for p in contract.ports if p.direction=='input' and p.name not in contract.clock_ports}
    assignments=[a for a in assignments if all(g is None or g.lstrip('!') in inputs
                                              for g in [a['guard'],*a['prior']])]
    if not assignments:return dict(result,reason='internal or unsupported sampled guards')
    outputs={p.name:p.width for p in contract.ports if p.direction=='output'}
    if sum(inputs.values())>8 or any(w>32 for w in outputs.values()):
        return dict(result,reason='probe size unsupported')
    widths={**inputs,**outputs};run_dir.mkdir(parents=True,exist_ok=True)
    messages=[{'role':'system','content':RELATION_SANITY+
        'Derive next-observed-output relations ONLY from the PUBLIC specification. No RTL is supplied. '
        'Return JSON {"relations":[{"output":"public stored output", "when":{"public_control":0}, '
        '"expression":"unsigned packed next-value expression using public inputs and OLD output values", '
        '"spec_quote":"exact relevant public clause", "whole_operation_check":"concrete complete transaction '
        'or word-level trace independently derived from public text", '
        '"end_to_end":{"steps":[{"public_input":0}],"expression":"independent final-result expression using '
        'only the ORIGINAL old output and literal values"}}]}. '
        'For end_to_end independently derive the whole result first, then compare to the step equation. '
        'Supply 2..12 concrete input steps with all non-clock inputs, staying within when. '
        'For data transfer include a complete non-palindromic word/transaction, not a single bit. '
        'Initial output remains symbolic, NOT zero; final result may not depend on it after a full transfer. '
        'Use when to exclude unspecified simultaneous controls. Only report fully specified domains. '
        'No clocks, resets or initial values may be invented. Unsupported expressions may be omitted. '
        'Return at most four concise relations; no RTL or testbench.'},
        {'role':'user','content':'PUBLIC SPECIFICATION:\n'+task.prompt+'\nINTERFACE WIDTHS:\n'+json.dumps(widths)}]
    deadline=time.monotonic()+timeout_seconds;derivations=[]
    for index in range(2):
        remaining=deadline-time.monotonic()
        if remaining<10:return dict(result,reason='insufficient independent derivation budget')
        try:
            response=client.generate(model=model,messages=messages,temperature=0,top_p=0.01,
                max_tokens=2048,reasoning_effort='none',response_format={'type':'json_object'},stream=True,
                timeout_seconds=min(remaining,max(remaining/(2-index),60.0)),seed=None if seed is None else seed+index*104729)
            (run_dir/f'derivation_{index+1}.json').write_text(json.dumps({'messages':messages,
                'text':response.text,'finish_reason':response.finish_reason},indent=2),encoding='utf-8')
            if response.finish_reason in ('timeout','length'):raise ValueError('incomplete relation')
            rows=json.loads(response.text)['relations']
            if not isinstance(rows,list) or len(rows)>4:raise ValueError('invalid relations')
            valid=[]
            for r in rows:
                if (not isinstance(r,dict) or r.get('output') not in outputs
                        or not isinstance(r.get('when'),dict)
                        or any(k not in inputs or type(v) is not int or not 0<=v<2**inputs[k] for k,v in r['when'].items())
                        or not canonical_public_quote(r.get('spec_quote'),task.prompt)
                        or not isinstance(r.get('whole_operation_check'),str) or not r['whole_operation_check'].strip()
                        or not isinstance(r.get('expression'),str)):continue
                # Check a separate whole-operation view against the local
                # recurrence over symbolic pre-states. This does not translate
                # a direction word into an expected equation in script.
                trace=r.get('end_to_end');output=r['output'];width=outputs[output]
                if (not isinstance(trace,dict) or not isinstance(trace.get('steps'),list)
                        or not 2<=len(trace['steps'])<=12 or not isinstance(trace.get('expression'),str)):continue
                consistent=True
                try:
                    for old in sorted({0,(1<<width)-1,0x55&((1<<width)-1),*(1<<b for b in range(width))}):
                        current=old
                        for step in trace['steps']:
                            if (not isinstance(step,dict) or set(step)!=set(inputs)
                                    or any(type(v) is not int or not 0<=v<2**inputs[k] for k,v in step.items())
                                    or any(step[k]!=v for k,v in r['when'].items())):
                                raise ValueError('unsupported complete input trace')
                            current=packed_value(r['expression'],widths,{**step,output:current})[0]&((1<<width)-1)
                        whole=packed_value(trace['expression'],{output:width},{output:old})[0]&((1<<width)-1)
                        if current!=whole:consistent=False;break
                except (ValueError,TypeError,KeyError):consistent=False
                if not consistent:
                    result.setdefault('unconfirmed_relations',[]).append({'output':output,
                        'reason':'model whole-operation result and per-step expression do not agree under bounded pre-state probes'})
                    continue
                valid.append(r)
            derivations.append(valid)
        except (TimeoutError,ConnectionError,ValueError,TypeError,KeyError):return result
    names=list(inputs)
    agreement_cache={}
    def agree(left,right,output):
        key=json.dumps([left,right,output],sort_keys=True)
        if key in agreement_cache:return agreement_cache[key]
        if left['when']!=right['when']:return False
        width=outputs[output]
        try:
            for old in sorted({0,(1<<width)-1,0x55&((1<<width)-1),*(1<<b for b in range(width))}):
                for combo in itertools.product(*(range(1<<inputs[n]) for n in names)):
                    values=dict(zip(names,combo));values[output]=old
                    if not all(values[k]==v for k,v in left['when'].items()):continue
                    if time.monotonic()>=deadline:return False
                    mask=(1<<width)-1
                    if packed_value(left['expression'],widths,values)[0]&mask != packed_value(right['expression'],widths,values)[0]&mask:
                        agreement_cache[key]=False;return False
            agreement_cache[key]=True;return True
        except (ValueError,TypeError,KeyError):
            agreement_cache[key]=False;return False
    for a in assignments:
        output=a['output'];width=outputs[output]
        expression=re.sub(r'\b'+re.escape(a['state'])+r'\b',output,a['expression'])
        for old in sorted({0,(1<<width)-1,0x55&((1<<width)-1),*(1<<b for b in range(width))}):
            for combination in itertools.product(*(range(1<<inputs[n]) for n in names)):
                values=dict(zip(names,combination));values[output]=old
                try:
                    if not _guard(a['guard'],values) or any(_guard(g,values) for g in a['prior']):continue
                    actual=packed_value(expression,widths,values)[0]&((1<<width)-1)
                    evidence=[(left,right) for left in derivations[0] for right in derivations[1]
                        if left['output']==right['output']==output and left['when']==right['when']
                        and all(values[k]==v for k,v in left['when'].items()) and agree(left,right,output)]
                    expected={packed_value(left['expression'],widths,values)[0]&((1<<width)-1) for left,_ in evidence}
                    if len(expected)==1 and next(iter(expected))!=actual:
                        witness=dict(output=output,old_state=old,inputs={n:values[n] for n in names},
                            actual=actual,required=next(iter(expected)),implemented_rhs=a['expression'],
                            implemented_guard=a['guard'],independent_public_relations=evidence)
                        result.update(status='grounded_model_conflict',evidence=[witness],diagnostics=[
                            'Two independent public next-state relations disagree with the sampled RTL at '
                            +json.dumps(witness)+'. This is fallible model-derived semantic evidence, not an executed test.'])
                        (run_dir/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
                        return result
                except (ValueError,TypeError,KeyError):continue
    (run_dir/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result
