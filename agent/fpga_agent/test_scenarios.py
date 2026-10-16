"""Public model-authored stimuli/oracles, rendered by a behavior-neutral driver.

No state-update equation, task name, default reset value or answer is embedded.
The renderer owns scheduling only. Expected values remain fallible model output.
"""
from __future__ import annotations
import copy
import json
import re
import time

from fpga_agent.behavior_coverage import canonical_public_quote
from fpga_agent.sampled_relations import RELATION_SANITY


SCENARIO_SYSTEM = """Derive concise tests from ONLY the public specification.
Return JSON, not SystemVerilog: {"schema_version":1,"supported":true,
"traces":[{"name":"short label","steps":[{"inputs":{"public_input":0},
"phase":"edge|settled","cycles":1,"expect":{"public_output":0},
"spec_quote":"exact relevant public excerpt"}]}],"limitations":[]}.
Return supported:false and limitations when this representation is insufficient.
Each trace has an independent DUT with UNKNOWN initial state. The first step
must drive ALL non-clock inputs; later steps may retain prior input drives.
For phase=edge the framework drives while clock is inactive, waits, advances
the specified edge, waits for NBA settling, and checks AFTER the LAST of cycles
edges. cycles=1..32. phase=settled applies inputs and checks after settling
WITHOUT advancing the clock; cycles=0. Never drive clock yourself.
For an interface without a clock, omit phase/cycles: the framework supplies
settled/0. With a clock, phase is required; cycles may be omitted (edge=1,
settled=0). These are driver scheduling fields, not DUT behavior.
Use only unsigned integers as values, no expressions, code, X/Z or DUT reads.
Unspecified state/output means omit that expectation, NOT initialize it to zero.
Establish state via PUBLIC inputs before asserting expectations. An empty expect
object permits setup. Do not assert a value for unspecified simultaneous controls.
Every nonempty expect needs a public spec_quote. At most 3 traces, 24 steps per
trace, 128 total edges. Prefer ONE short, discriminating trace; do not expand
loops into many rows. cycles>1 checks only the last edge, not each intermediate
edge. Include a non-palindromic complete transaction when testing transfer order.
No reference solution, DUT RTL or old reviewer expectation is supplied.
""" + RELATION_SANITY


def scenario_support(contract):
    if (not contract.ports or not any(p.direction=='output' for p in contract.ports)
            or not re.fullmatch(r'[A-Za-z_]\w*',contract.design_top)
            or any(p.direction=='inout' or not p.width_known or not p.canonical_indexing or p.signed
                   or p.width>256 or not re.fullmatch(r'[A-Za-z_]\w*',p.name) for p in contract.ports)):
        return False, 'unsupported or ambiguous public interface'
    if len(contract.clock_ports)>1 or (contract.clock_ports and contract.clock_edge not in ('posedge','negedge')):
        return False, 'multiple or unspecified sampling clocks'
    if contract.state_required and not contract.clock_ports:
        return False, 'stateful interface without an explicit supported clock'
    return True, 'single-clock or combinational public interface'


def normalize_scenarios(value, contract):
    """Only canonicalize neutral scheduling; never change stimuli/oracles."""
    value=copy.deepcopy(value);changes=[]
    if not isinstance(value,dict) or not isinstance(value.get('traces'),list):return value,changes
    for i,trace in enumerate(value['traces']):
        if not isinstance(trace,dict) or not isinstance(trace.get('steps'),list):continue
        for j,step in enumerate(trace['steps']):
            if not isinstance(step,dict):continue
            before={k:step[k] for k in ('phase','cycles') if k in step}
            if not contract.clock_ports:
                step.setdefault('phase','settled')
                # A redundant single-cycle count on an explicitly settled
                # combinational step cannot advance a nonexistent clock.
                if step['phase']=='settled' and ('cycles' not in step or type(step['cycles']) is int and step['cycles']==1):
                    step['cycles']=0
            elif step.get('phase') in ('edge','settled'):
                step.setdefault('cycles',1 if step['phase']=='edge' else 0)
            after={k:step[k] for k in ('phase','cycles') if k in step}
            if before!=after:changes.append(dict(trace=i,step=j,before=before,after=after))
    return value,changes


def validate_scenarios(value, contract, prompt):
    errors=[]
    if not isinstance(value,dict) or set(value)-{'schema_version','supported','traces','limitations'}:
        return ['invalid scenario root']
    if type(value.get('schema_version')) is not int or value['schema_version']!=1 or type(value.get('supported')) is not bool:
        return ['invalid scenario version/support flag']
    if value['supported'] is False:return ['model reports unsupported scenarios']
    traces=value.get('traces');limitations=value.get('limitations')
    if not isinstance(limitations,list) or any(not isinstance(x,str) for x in limitations):errors.append('invalid limitations')
    if not isinstance(traces,list) or not 1<=len(traces)<=3:return errors+['one to three traces required']
    inputs={p.name:p.width for p in contract.ports if p.direction=='input' and p.name not in contract.clock_ports}
    outputs={p.name:p.width for p in contract.ports if p.direction=='output'}
    checks=0;edges=0
    for index,trace in enumerate(traces):
        if not isinstance(trace,dict) or set(trace)!={'name','steps'} or not isinstance(trace['name'],str):
            errors.append(f'trace {index}: invalid shape');continue
        steps=trace['steps']
        if not isinstance(steps,list) or not 1<=len(steps)<=24:
            errors.append(f'trace {index}: require 1..24 steps');continue
        for j,step in enumerate(steps):
            if not isinstance(step,dict) or set(step)!={'inputs','phase','cycles','expect','spec_quote'}:
                errors.append(f'trace {index} step {j}: invalid shape');continue
            for field,widths in (('inputs',inputs),('expect',outputs)):
                values=step[field]
                if (not isinstance(values,dict) or any(k not in widths or type(v) is not int
                        or not 0<=v<2**widths[k] for k,v in values.items())):
                    errors.append(f'trace {index} step {j}: invalid {field}');continue
            if j==0 and isinstance(step['inputs'],dict) and set(step['inputs'])!=set(inputs):
                errors.append(f'trace {index}: first step must drive every non-clock input')
            phase=step['phase'];cycles=step['cycles']
            if (type(cycles) is not int or phase not in ('edge','settled')
                    or (phase=='edge' and (not contract.clock_ports or not 1<=cycles<=32))
                    or (phase=='settled' and cycles!=0)):
                errors.append(f'trace {index} step {j}: invalid phase/cycles')
            elif phase=='edge':edges+=cycles
            if step['expect']:
                checks+=1
                if not canonical_public_quote(step['spec_quote'],prompt):
                    errors.append(f'trace {index} step {j}: missing public expectation evidence')
    if not checks:errors.append('at least one concrete expected output is required')
    if edges>128:errors.append('too many sampling edges')
    if len(json.dumps(value))>12000:errors.append('scenario representation too large')
    return errors


def render_scenarios(value, contract):
    """Render validated integers only; cannot embed model code or read DUT state."""
    clock=contract.clock_ports[0] if contract.clock_ports else None
    inactive=0 if contract.clock_edge=='posedge' else 1
    names={p.name for p in contract.ports}
    done='agent_completed'
    while done in names:done+='_'
    cycle='agent_cycle'
    while cycle in names or cycle==done:
        cycle+='_' 
    text=['`timescale 1ns/1ps']
    def checks(step,i,j,widths):
        result=[]
        for name,number in step['expect'].items():
            result.extend([f"if ({name} !== {widths[name]}'d{number}) begin",
                f'$display("SELFTEST_FAIL trace={i} step={j} output={name} expected={number} actual=%h", {name});',
                '$finish;','end'])
        return result
    for i,trace in enumerate(value['traces']):
        text.append(f'module fpga_agent_case_{i}(output logic {done});')
        text.extend(f'logic '+(f'[{p.width-1}:0] ' if p.width>1 else '')+p.name+';' for p in contract.ports)
        text.append(contract.design_top+' dut('+','.join(f'.{p.name}({p.name})' for p in contract.ports)+');')
        text.append(f'integer {cycle};')
        text.extend(['initial begin',f'{done}=0;'])
        text.extend(f"{p.name}='x;" for p in contract.ports if p.direction=='input' and p.name!=clock)
        if clock:text.append(f'{clock}=1\'b{inactive};')
        for j,step in enumerate(trace['steps']):
            text.append(f'// trace {i} step {j}: model-authored public input/expectation')
            widths={p.name:p.width for p in contract.ports}
            for name,number in step['inputs'].items():text.append(f"{name}={widths[name]}'d{number};")
            if step['phase']=='edge':
                text.extend([f"for ({cycle}=0;{cycle}<{step['cycles']};{cycle}={cycle}+1) begin",
                    '#2;',f"{clock}=1'b{1-inactive};",'#1;',f"if ({cycle}=={step['cycles']-1}) begin"])
                text.extend(checks(step,i,j,widths))
                text.extend(['end','#1;',f"{clock}=1'b{inactive};",'#1;','end'])
            else:
                text.append('#1;');text.extend(checks(step,i,j,widths))
        text.extend([f'{done}=1;','end','endmodule'])
    n=len(value['traces']);text.extend(['module fpga_agent_selftest;',f'wire [{n-1}:0] completed;'])
    text.extend(f'fpga_agent_case_{i} t{i}(.{done}(completed[{i}]));' for i in range(n))
    text.extend(['initial begin','wait (&completed);','$display("SELFTEST_PASS");','$finish;','end','endmodule'])
    return '\n'.join(text)+'\n'


def compile_test_driver(*,source,contract,tools,run_dir,timeout_seconds):
    """Compile TB against an interface-only stub, never simulate/submit the stub."""
    from dataclasses import asdict
    from fpga_agent.vivado import _stage_result
    run_dir.mkdir(parents=True,exist_ok=True)
    stub=run_dir/'interface_only_stub.sv';test=run_dir/'driver.sv'
    ports=','.join(p.direction+' wire '+(f'[{p.width-1}:0] ' if p.width>1 else '')+p.name for p in contract.ports)
    stub.write_text('module '+contract.design_top+'('+ports+'); endmodule\n',encoding='utf-8')
    test.write_text(source,encoding='utf-8')
    result=_stage_result('test_syntax',[str(tools.xvlog),'--sv',str(stub.resolve()),str(test.resolve())],
                         run_dir,timeout_seconds)
    return dict(asdict(result),scope='test syntax/interface only; stub has no design behavior and is never delivered')


def expectation_questions(value):
    # Copy stimuli only. Neither the proposed answers, old verdict, nor RTL may
    # anchor independent adjudication. Setup steps remain to establish history.
    return [{'trace':i,'steps':[{k:step[k] for k in ('inputs','phase','cycles')} for step in trace['steps']],
             'questions':[{'step':j,'outputs':list(step['expect'])} for j,step in enumerate(trace['steps']) if step['expect']]}
            for i,trace in enumerate(value['traces'])]


def adjudication_agrees(payload,value):
    if not isinstance(payload,dict) or not isinstance(payload.get('answers'),list):return False
    expected={(i,j,name):number for i,t in enumerate(value['traces']) for j,s in enumerate(t['steps']) for name,number in s['expect'].items()}
    answers={}
    for row in payload['answers']:
        if not isinstance(row,dict) or set(row)!={'trace','step','output','value'}:return False
        if type(row['trace']) is not int or type(row['step']) is not int or type(row['value']) is not int:return False
        if not isinstance(row['output'],str):return False
        key=(row['trace'],row['step'],row['output'])
        if key in answers:return False
        answers[key]=row['value']
    return answers==expected


def generate_scenarios(*,task,contract,client,model,run_dir,max_tokens,timeout_seconds,seed,syntax_checker=None):
    run_dir.mkdir(parents=True,exist_ok=True)
    deadline=time.monotonic()+timeout_seconds;attempts=[];result={'accepted':False,'reason':'scenario budget unavailable',
        'source':'model_public_scenarios','confidence':'advisory','repair_eligible':False,'testbench_file':None,
        'model':model,'attempts':attempts};value=None
    try:
        for index in range(2):
            remaining=deadline-time.monotonic()
            if remaining<25:break
            prompt='PUBLIC SPECIFICATION:\n'+task.prompt
            if index:
                prompt+='\nCURRENT SCENARIO REPRESENTATION:\n'+json.dumps(value)+'\nMECHANICAL ERRORS:\n'+json.dumps(errors)
            response=client.generate(model=model,messages=[{'role':'system','content':SCENARIO_SYSTEM},
                {'role':'user','content':prompt}],temperature=0,top_p=0.01,max_tokens=min(2048,max_tokens),
                reasoning_effort='none',response_format={'type':'json_object'},stream=True,
                timeout_seconds=min(35.0,remaining*0.55),seed=None if seed is None else seed+index)
            (run_dir/f'scenarios_{index+1}.response.txt').write_text(response.text,encoding='utf-8')
            try:
                value,normalizations=normalize_scenarios(json.loads(response.text),contract)
                errors=validate_scenarios(value,contract,task.prompt)
            except (ValueError,TypeError):value=None;errors=['one complete scenario JSON required']
            if response.finish_reason in ('timeout','length'):errors=['incomplete scenario response']
            attempts.append({'attempt':index+1,'validation_errors':errors,
                             'scheduling_normalizations':normalizations if value is not None else []})
            if isinstance(value,dict) and value.get('supported') is False:
                result['reason']='model reports scenario representation unsupported';return result
            if not errors:break
        if value is None or errors:
            result['reason']='invalid public scenario representation';return result
        (run_dir/'scenarios.json').write_text(json.dumps(value,indent=2),encoding='utf-8')
        source=render_scenarios(value,contract);path=run_dir/'self_test.sv';path.write_text(source,encoding='utf-8')
        remaining=deadline-time.monotonic()
        if syntax_checker is not None:
            if remaining<5:result['reason']='no scenario syntax-check budget';return result
            syntax=syntax_checker(source,run_dir/'syntax',min(10.0,remaining))
            result['syntax_check']=syntax
            if syntax.get('status')!='passed':result['reason']='generated scenario driver syntax unavailable/failed';return result
        remaining=deadline-time.monotonic()
        if remaining<15:result['reason']='no scenario semantic-review budget';return result
        response=client.generate(model=model,messages=[{'role':'system','content':
            'Review MODEL-AUTHORED stimuli and expected values against ONLY the public spec. The framework owns '
            'drive/edge/NBA-settled scheduling as documented in the scenario schema. '
            'Return JSON {"accepted":true,"issues":[]} or {"accepted":false,"issues":['
            '{"spec_quote":"exact public clause","explanation":"concrete distinguishing trace/value defect"}]}. '
            'Do not invent initial state or reinterpret transfer order as physical insertion index. '+RELATION_SANITY},
            {'role':'user','content':'PUBLIC SPECIFICATION:\n'+task.prompt+'\nSCENARIO SCHEMA:\n'+SCENARIO_SYSTEM+
                '\nMODEL SCENARIOS:\n'+json.dumps(value)}],temperature=0,top_p=0.01,max_tokens=1024,
            reasoning_effort='none',response_format={'type':'json_object'},stream=True,
            timeout_seconds=min(25.0,remaining*0.6),seed=None if seed is None else seed+104729)
        (run_dir/'scenario_review.txt').write_text(response.text,encoding='utf-8')
        try:verdict=json.loads(response.text)
        except (ValueError,TypeError):verdict={}
        if not isinstance(verdict,dict):verdict={}
        issues=verdict.get('issues')
        clean=(response.finish_reason not in ('timeout','length') and verdict.get('accepted') is True and issues==[])
        if not clean:
            # An objection does not edit or delete the proposed expectation.
            result['review_disputed']=True;remaining=deadline-time.monotonic()
            if remaining<15:result['reason']='scenario semantic review disputed/unavailable';return result
            response=client.generate(model=model,messages=[{'role':'system','content':
                'Independently derive the requested settled output values from ONLY the public specification '
                'and input histories. Initial hardware state is UNKNOWN. Return JSON '
                '{"answers":[{"trace":0,"step":0,"output":"public name","value":0}]} '
                'with exactly one answer per requested output/step. Return answers:[] if unknown. '
                'phase=edge checks after the LAST of cycles active edges with NBA settled; '
                'phase=settled drives then checks without any clock edge. '
                'No previous expected values, critic or DUT is supplied. '+RELATION_SANITY},
                {'role':'user','content':'PUBLIC SPECIFICATION:\n'+task.prompt+'\nINPUT HISTORIES AND QUESTIONS:\n'+
                    json.dumps(expectation_questions(value))}],temperature=0,top_p=0.01,max_tokens=1024,
                reasoning_effort='none',response_format={'type':'json_object'},stream=True,
                timeout_seconds=min(25.0,remaining),seed=None if seed is None else seed+209759)
            (run_dir/'independent_adjudication.txt').write_text(response.text,encoding='utf-8')
            if response.finish_reason in ('timeout','length') or not adjudication_agrees(json.loads(response.text),value):
                result['reason']='independent public expectations disagree or remain unknown; no expected values overwritten';return result
            result['independent_adjudication_agrees']=True
        result.update(accepted=True,reason='accepted advisory public scenarios',testbench_file=str(path.resolve()))
    except (TimeoutError,ConnectionError,ValueError,TypeError,KeyError,OSError) as error:
        result['reason']='scenario generation/review unavailable: '+type(error).__name__
    finally:
        result['elapsed_seconds']=round(timeout_seconds-max(0,deadline-time.monotonic()),3)
        (run_dir/'scenario_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result
