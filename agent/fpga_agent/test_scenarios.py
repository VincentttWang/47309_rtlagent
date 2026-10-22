"""Public model-authored stimuli/oracles, rendered by a behavior-neutral driver.

No state-update equation, task name, default reset value or answer is embedded.
The renderer owns scheduling only. Expected values remain fallible model output.
"""
from __future__ import annotations
import copy
import json
import re
import time

from fpga_agent.behavior_coverage import canonical_public_quote, public_coverage_targets
from fpga_agent.sampled_relations import RELATION_SANITY
from fpga_agent.semantic_contract import MODULE_SCOPE_GUIDANCE
from fpga_agent.llm import GenerationTimeoutError
from fpga_agent.verification_budget import (scenario_generation_allowance,
    MIN_EXPECTATION_SECONDS, SYNTAX_SECONDS)

MAX_STEP_CYCLES = 1024
MAX_HISTORY_EDGES = 4096

SCENARIO_SYSTEM = """Derive concise tests from ONLY the public specification.
Return JSON, not SystemVerilog: {"schema_version":1,"supported":true,
"traces":[{"name":"short label","steps":[{"inputs":{"public_input":0},
"phase":"edge|settled","cycles":1,"expect":{"public_output":0},
"spec_quote":"exact relevant public excerpt"}]}],"limitations":[]}.
Return supported:false and limitations when this representation is insufficient.
Each trace has an independent DUT. Initial state is UNKNOWN UNLESS the public
specification explicitly establishes it. For specified initialization, include
a settled observation BEFORE the first edge; do not warm up past that obligation.
The first step
must drive ALL non-clock inputs; later steps may retain prior input drives.
For phase=edge the framework drives while clock is inactive, waits, advances
the specified edge, waits for NBA settling, and checks AFTER the LAST of cycles
edges. cycles=1..STEP_CYCLE_LIMIT. phase=settled applies inputs and checks after settling
WITHOUT advancing the clock; cycles=0. Never drive clock yourself.
For an interface without a clock, omit phase/cycles: the framework supplies
settled/0. With a clock, phase is required; cycles may be omitted (edge=1,
settled=0). These are driver scheduling fields, not DUT behavior.
Values are fixed-width bit patterns: use integers or strings like 0x2a,
0b1010 or 8'h2a. A negative integer within the signed width is encoded as
two's complement; this does not decide whether the operation is signed.
No arithmetic expressions, code, X/Z or DUT reads.
Unspecified state/output means omit that expectation, NOT initialize it to zero.
Establish state via PUBLIC inputs before asserting expectations. An empty expect
object permits setup. Do not assert a value for unspecified simultaneous controls.
Every nonempty expect needs a public spec_quote. A trace may supply spec_quote
once for its steps sharing that exact clause; a step may override it with its
own clause. Do not repeat long excerpts on every step. At most 3 traces, 24 steps per
trace, HISTORY_EDGE_LIMIT total edges. Prefer ONE short, discriminating trace; do not expand
loops into many rows. cycles>1 checks only the last edge, not each intermediate
edge. Include a non-palindromic complete transaction when testing transfer order.
No reference solution, DUT RTL or old reviewer expectation is supplied.
Within these same bounds, check every public output when its value can be
established. For tables bind outputs to their own row/column labels; do not
assume all asserted states share an output. For waveforms consider changes
while the clock is held constant, not just edges. For interacting controls
include isolated controls and any explicitly specified simultaneous case.
Distinguish initial state from reset. Check the FIRST specified post-reset
observation without extra sampling edges. For outputs derived from state,
check pre-edge and post-edge visibility separately; do not add a pipeline stage.
Describe untested behavior in limitations, not an invented expected value.
""".replace('STEP_CYCLE_LIMIT',str(MAX_STEP_CYCLES)).replace('HISTORY_EDGE_LIMIT',str(MAX_HISTORY_EDGES)) + RELATION_SANITY + MODULE_SCOPE_GUIDANCE


def scenario_support(contract, *, external_state=None):
    if (not contract.ports or not any(p.direction=='output' for p in contract.ports)
            or not re.fullmatch(r'[A-Za-z_]\w*',contract.design_top)
            or any(p.direction=='inout' or not p.width_known
                   or (p.packed_range is not None and not re.fullmatch(r'\[\s*-?\d+\s*:\s*-?\d+\s*\]',p.packed_range))
                   or not 1<=p.width<=4096 or not re.fullmatch(r'[A-Za-z_]\w*',p.name) for p in contract.ports)):
        return False, 'unsupported or ambiguous public interface'
    if len(contract.clock_ports)>1 or (contract.clock_ports and contract.clock_edge not in ('posedge','negedge')):
        return False, 'multiple or unspecified sampling clocks'
    if external_state is not None and not any(p.name==external_state and p.direction=='input'
            and p.name not in contract.clock_ports+contract.reset_ports for p in contract.ports):
        return False, 'external state must bind a declared public data input'
    if contract.state_required and not contract.clock_ports and external_state is None:
        return False, 'stateful interface without an explicit supported clock'
    return True, 'single-clock or combinational public interface'


def normalize_scenarios(value, contract):
    """Canonicalize neutral containers/scheduling; never change stimuli/oracles."""
    value=copy.deepcopy(value);changes=[]
    if not isinstance(value,dict) or not isinstance(value.get('traces'),list):return value,changes
    value.setdefault('limitations',[])
    widths={p.name:p.width for p in contract.ports}
    for i,trace in enumerate(value['traces']):
        if not isinstance(trace,dict) or not isinstance(trace.get('steps'),list):continue
        trace.setdefault('name',f'trace_{i}')
        common_quote = trace.pop('spec_quote', None)
        for j,step in enumerate(trace['steps']):
            if not isinstance(step,dict):continue
            if common_quote is not None and step.get('expect') and 'spec_quote' not in step:
                step['spec_quote'] = common_quote
                changes.append(dict(trace=i,step=j,field='spec_quote',reason='explicit_trace_evidence'))
            # A setup step can omit checks; this asserts NO output value. Do
            # not fill missing drives, clock phases or expectation evidence.
            if 'expect' not in step:
                step['expect']={}
                changes.append(dict(trace=i,step=j,field='expect',after={},reason='no_assertion'))
            if not step.get('expect') and 'spec_quote' not in step:
                step['spec_quote']=''
            for field in ('inputs','expect'):
                if not isinstance(step.get(field),dict):continue
                for name,number in step[field].items():
                    if name not in widths:continue
                    converted=bit_pattern(number,widths[name])
                    if converted is not None and (type(number) is not int or number!=converted):
                        step[field][name]=converted
                        changes.append(dict(trace=i,step=j,field=field,port=name,before=number,after=converted))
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


def review_scenario_format(contract, prompt):
    """Framework owns public-port names, event encoding and transport bounds.

    The reviewer still chooses stimuli, expected values and supporting clauses.
    Constrained decoding is not semantic acceptance; normal validators remain.
    """
    from fpga_agent.reading_schema import obj,array,integer,enum,public_evidence_catalog
    inputs={p.name:integer(0,(1<<p.width)-1) for p in contract.ports
            if p.direction=='input' and p.name not in contract.clock_ports}
    outputs={p.name:integer(0,(1<<p.width)-1) for p in contract.ports if p.direction=='output'}
    quotes=public_evidence_catalog(prompt)
    def step(phase):
        return obj(dict(inputs=obj(inputs),phase=enum(phase),
            cycles=integer(1,MAX_STEP_CYCLES) if phase=='edge' else enum(0),
            expect=obj(outputs,required=[]),spec_quote=enum('',*quotes)))
    phases=[step('settled')]+([step('edge')] if contract.clock_ports else [])
    history=obj(dict(schema_version=enum(1),supported=enum(True),limitations=array({'type':'string'},0,8),
        traces=array(obj(dict(name={'type':'string'},steps=array({'anyOf':phases},1,12))),1,1)))
    schema=obj(dict(accepted={'type':'boolean'},issues=array({},0,0),scenarios=history,
        limitations=array({'type':'string'},0,8)),required=['accepted','issues'])
    return dict(type='json_schema',json_schema=dict(name='executable_public_review',strict=True,schema=schema)),quotes


def bind_scenario_evidence(value, catalog):
    """Replace only source-span IDs; never fill drives, history or expecteds."""
    value=copy.deepcopy(value)
    if isinstance(value,dict):
        for trace in value.get('traces',[]):
            for step in trace.get('steps',[]):
                quote=step.get('spec_quote')
                if isinstance(quote,str) and quote in catalog:step['spec_quote']=catalog[quote]
    return value


def decode_value_representation(value,width):
    """Decode an explicit value unit, without interpreting natural language."""
    if (not isinstance(value,dict) or set(value)!={'encoding','value'}
            or type(width) is not int or not 1<=width<=4096 or type(value['value']) is not int):return None
    operand=value['value']
    if value['encoding']=='whole_value' and 0<=operand<1<<width:return operand
    if value['encoding']=='bit_fill' and operand in (0,1):return ((1<<width)-1)*operand
    return None


def bit_pattern(value,width):
    """Encode a public port value without truncation, eval, or behavior inference."""
    if type(value) is int:
        return value % (1<<width) if -(1<<(width-1))<=value<(1<<width) else None
    if not isinstance(value,str):return None
    match=re.fullmatch(r"(?:(\d+)'([bBhHdD])([0-9a-fA-F_]+)|(0[xX][0-9a-fA-F_]+|0[bB][01_]+))",value.strip())
    if not match:return None
    if match[1] and int(match[1])!=width:return None
    try:
        number=int(match[3].replace('_',''),{'b':2,'h':16,'d':10}[match[2].lower()]) if match[1] else int(match[4].replace('_',''),0)
    except ValueError:return None
    return number if 0<=number<(1<<width) else None


def repair_scenario_metadata(value, payload, prompt):
    """Atomic metadata-only recovery; never replace a stimulus, oracle or schedule."""
    if not isinstance(payload,dict) or set(payload)!={'updates'} or not isinstance(payload['updates'],list) or not 1<=len(payload['updates'])<=12:
        raise ValueError('require 1..12 metadata updates')
    updated=copy.deepcopy(value);seen=set();deletions=[]
    for row in payload['updates']:
        if not isinstance(row,dict) or not isinstance(row.get('path'),list):
            raise ValueError('invalid metadata update')
        path=row['path']
        if any(type(p) not in (str,int) for p in path):raise ValueError('invalid path')
        key=tuple(path)
        if key in seen:raise ValueError('duplicate path')
        seen.add(key)
        if (len(path)==2 and path[0]=='traces' and type(path[1]) is int
                and set(row)=={'path','delete'} and row['delete'] is True):
            i=path[1]
            if not 0<=i<len(updated['traces']) or isinstance(updated['traces'][i],(dict,list)):
                raise ValueError('cannot delete an actual trace')
            deletions.append(i);continue
        if set(row)!={'path','value'}:raise ValueError('invalid metadata value')
        if path==['limitations']:
            if not isinstance(row['value'],list) or any(not isinstance(x,str) for x in row['value']):
                raise ValueError('invalid limitations')
            updated['limitations']=row['value'];continue
        if (len(path)==5 and path[0]=='traces' and type(path[1]) is int
                and path[2]=='steps' and type(path[3]) is int and path[4]=='spec_quote'
                and isinstance(row['value'],str)):
            if path[1]<0 or path[3]<0:raise ValueError('negative index')
            step=updated['traces'][path[1]]['steps'][path[3]]
            if canonical_public_quote(step.get('spec_quote',''),prompt):
                raise ValueError('already grounded evidence must be preserved')
            if not canonical_public_quote(row['value'],prompt):raise ValueError('replacement evidence is not public text')
            step['spec_quote']=row['value'];continue
        raise ValueError('only evidence/limitations and invalid scalar traces may be repaired')
    for i in sorted(deletions,reverse=True):del updated['traces'][i]
    return updated


def validate_scenarios(value, contract, prompt):
    errors=[]
    if not isinstance(value,dict) or set(value)-{'schema_version','supported','traces','limitations','external_state_input'}:
        return ['invalid scenario root']
    if type(value.get('schema_version')) is not int or value['schema_version']!=1 or type(value.get('supported')) is not bool:
        return ['invalid scenario version/support flag']
    if value['supported'] is False:return ['model reports unsupported scenarios']
    external=value.get('external_state_input')
    if 'external_state_input' in value:
        if not isinstance(external,str):return ['external state must name a public input']
        supported,reason=scenario_support(contract,external_state=external)
        if not supported:return [reason]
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
            if external is not None and (phase!='settled' or external not in step['inputs']):
                errors.append(f'trace {index} step {j}: externally supplied state requires explicit settled drive')
            if (type(cycles) is not int or phase not in ('edge','settled')
                    or (phase=='edge' and (not contract.clock_ports or not 1<=cycles<=MAX_STEP_CYCLES))
                    or (phase=='settled' and cycles!=0)):
                errors.append(f'trace {index} step {j}: invalid phase/cycles')
            elif phase=='edge':edges+=cycles
            if step['expect']:
                checks+=1
                if not canonical_public_quote(step['spec_quote'],prompt):
                    errors.append(f'trace {index} step {j}: missing public expectation evidence')
    if not checks:errors.append('at least one concrete expected output is required')
    if edges>MAX_HISTORY_EDGES:errors.append('too many sampling edges')
    if len(json.dumps(value))>48000:errors.append('scenario representation too large')
    return errors


def metadata_recovery_supported(value, errors, prompt):
    """A metadata-only protocol cannot repair stimulus/timing/schema defects."""
    if not isinstance(value,dict) or not isinstance(value.get('traces'),list):
        return False
    supported={'invalid limitations'}
    for i,trace in enumerate(value['traces']):
        if not isinstance(trace,(dict,list)):
            supported.add(f'trace {i}: invalid shape')
        if not isinstance(trace,dict) or not isinstance(trace.get('steps'),list):
            continue
        for j,step in enumerate(trace['steps']):
            if isinstance(step,dict) and step.get('expect') and not canonical_public_quote(step.get('spec_quote'),prompt):
                supported.add(f'trace {i} step {j}: missing public expectation evidence')
    return bool(errors) and all(error in supported for error in errors)


def scenario_observations(value, contract):
    """Count assertions only; the presence of a check proves no behavior."""
    outputs={p.name for p in contract.ports if p.direction=='output'}
    counts={name:0 for name in sorted(outputs)}
    for trace in value['traces']:
        for step in trace['steps']:
            for name in step['expect']:counts[name]+=1
    return {'assertions_by_output':counts,'outputs_without_assertions':[n for n,c in counts.items() if not c],
            'behavioral_completeness':'not_proven','affects_pass_verdict':False}


def render_scenarios(value, contract):
    """Render validated integers only; cannot embed model code or read DUT state."""
    supported, reason = scenario_support(contract,external_state=value.get('external_state_input'))
    if not supported:
        raise ValueError(reason)
    clock=contract.clock_ports[0] if contract.clock_ports else None
    inactive=0 if contract.clock_edge=='posedge' else 1
    names={p.name for p in contract.ports}
    done='agent_completed'
    while done in names:done+='_'
    cycle='agent_cycle'
    while cycle in names or cycle==done:
        cycle+='_' 
    failed='agent_failed'
    while failed in names or failed in (done,cycle):
        failed += '_'
    text=['`timescale 1ns/1ps']
    def checks(step,i,j,widths):
        result=[]
        for name,number in step['expect'].items():
            result.extend([f'$display("SCENARIO_POINT {i} {j} {name} %0d", ({name} === {widths[name]}\'d{number}));',
                f"if ({name} !== {widths[name]}'d{number}) begin",
                f'$display("SELFTEST_FAIL trace={i} step={j} output={name} expected={number} actual=%h", {name});',
                f'{failed}=1;','end'])
        return result
    for i,trace in enumerate(value['traces']):
        text.append(f'module fpga_agent_case_{i}(output logic {done}, output logic {failed});')
        text.extend('logic '+('signed ' if p.signed else '')+
                    ((p.packed_range or f'[{p.width-1}:0]')+' ' if p.width>1 or p.packed_range else '')+p.name+';'
                    for p in contract.ports)
        text.append(contract.design_top+' dut('+','.join(f'.{p.name}({p.name})' for p in contract.ports)+');')
        text.append(f'integer {cycle};')
        text.extend(['initial begin',f'{done}=0;',f'{failed}=0;'])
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
    n=len(value['traces']);text.extend(['module fpga_agent_selftest;',f'wire [{n-1}:0] completed, failed_cases;'])
    text.extend(f'fpga_agent_case_{i} t{i}(.{done}(completed[{i}]),.{failed}(failed_cases[{i}]));' for i in range(n))
    text.extend(['initial begin','wait (&completed);',
        'if (|failed_cases) $display("SELFTEST_DONE with failures"); else $display("SELFTEST_PASS");',
        '$finish;','end','endmodule'])
    return '\n'.join(text)+'\n'


def scenario_contract(testbench, task):
    """Keep advisory event bindings attached to the exact generated driver.

    These are interpretation metadata, not independent confirmation. Public
    interface facts cannot be overridden and task provenance must match.
    """
    import hashlib
    from pathlib import Path
    from fpga_agent.design_contract import extract_design_contract
    contract=extract_design_contract(task.prompt,design_top=task.design_top)
    path=Path(testbench).parent/'vector_relation.json'
    if not path.is_file():return contract
    packet=json.loads(path.read_text(encoding='utf-8'))
    if packet.get('prompt_sha256')!=hashlib.sha256(task.prompt.encode()).hexdigest():
        raise ValueError('vector relation belongs to a different public task')
    from fpga_agent.public_relations import validate_relation
    from fpga_agent.vector_relations import KINDS,vector_contract
    relation=validate_relation(packet['relation'],task.prompt,contract)
    if relation.kind not in KINDS:raise ValueError('not a vector event binding')
    return vector_contract(relation.signals,relation.parameters,contract)


def bound_scenarios(testbench, task):
    """Read only a sidecar whose driver regenerates exactly; no oracle authority."""
    from pathlib import Path
    try:
        testbench = Path(testbench)
        contract = scenario_contract(testbench, task)
        original = testbench.read_text(encoding='utf-8')
        from fpga_agent.relation_checks import load_bundle
        bundle=load_bundle(testbench,task)
        if bundle is not None:
            if len(bundle['components'])!=1:
                return None  # Independent histories must never be concatenated.
            component=bundle['components'][0]
            value=component.get('sidecars',{}).get('scenarios.json')
            return value if value is not None and not validate_scenarios(value,contract,task.prompt) and render_scenarios(value,contract)==component['source'] else None
        for name in ('independent_scenarios.json', 'scenarios.json'):
            sidecar = testbench.parent/name
            if not sidecar.is_file():
                continue
            value = json.loads(sidecar.read_text(encoding='utf-8'))
            if (not validate_scenarios(value, contract, task.prompt)
                    and render_scenarios(value, contract) == original):
                return value
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def freeze_scenario_witness(testbench, task, destination):
    """Freeze one short framework history, never an arbitrary proposed program."""
    from pathlib import Path
    value = bound_scenarios(testbench, task)
    if value is None or len(value['traces']) != 1 or len(value['traces'][0]['steps']) > 12:
        return None
    destination.mkdir(parents=True, exist_ok=True)
    (destination/'scenarios.json').write_text(json.dumps(value,indent=2),encoding='utf-8')
    path = destination/'self_test.sv'
    path.write_text(render_scenarios(value,scenario_contract(testbench,task)),encoding='utf-8')
    metadata=Path(testbench).parent/'vector_relation.json'
    if metadata.is_file():
        (destination/metadata.name).write_bytes(metadata.read_bytes())
    return path


def compile_test_driver(*,source,contract,tools,run_dir,timeout_seconds):
    """Compile TB against an interface-only stub, never simulate/submit the stub."""
    from dataclasses import asdict
    from fpga_agent.vivado import _stage_result
    run_dir.mkdir(parents=True,exist_ok=True)
    stub=run_dir/'interface_only_stub.sv';test=run_dir/'driver.sv'
    ports=','.join(p.direction+' wire '+('signed ' if p.signed else '')+
                  ((p.packed_range or f'[{p.width-1}:0]')+' ' if p.width>1 or p.packed_range else '')+p.name for p in contract.ports)
    stub_source='`timescale 1ns/1ps\nmodule '+contract.design_top+'('+ports+'); endmodule\n'
    stub.write_text(stub_source,encoding='utf-8')
    test.write_text(source,encoding='utf-8')
    from fpga_agent.rtl_frontend import analyze_interface
    parsed=analyze_interface(stub_source+source,top='fpga_agent_selftest')
    if parsed['status']=='parsed' and not any(d['error'] for d in parsed['diagnostics']):
        return dict(status='passed',backend='pyslang',version=parsed['version'],
                    scope='framework test syntax/interface only; not AMD acceptance or oracle verification')
    result=_stage_result('test_syntax',[str(tools.xvlog),'--sv',str(stub.resolve()),str(test.resolve())],
                         run_dir,timeout_seconds)
    return dict(asdict(result),scope='test syntax/interface only; stub has no design behavior and is never delivered')


def expectation_questions(value):
    # Copy stimuli only. Neither the proposed answers, old verdict, nor RTL may
    # anchor independent adjudication. Setup steps remain to establish history.
    return [{'trace':i,'steps':[{k:step[k] for k in ('inputs','phase','cycles')} for step in trace['steps']],
             'questions':[{'step':j,'outputs':list(step['expect'])} for j,step in enumerate(trace['steps']) if step['expect']]}
            for i,trace in enumerate(value['traces'])]


def independent_scenarios(payload,value,contract,prompt, *, report=None):
    """Retain independently grounded assertions, preserving EVERY stimulus step.

    Unknown/malformed answers authorize no assertion. They do not invalidate a
    later established observation, and never cause history/setup to be deleted.
    """
    if not isinstance(payload,dict) or set(payload)!={'answers'} or not isinstance(payload.get('answers'),list):return None
    required={(i,j,name) for i,t in enumerate(value['traces']) for j,s in enumerate(t['steps']) for name in s['expect']}
    rows={};widths={p.name:p.width for p in contract.ports if p.direction=='output'}
    new=copy.deepcopy(value)
    for trace in new['traces']:
        for step in trace['steps']:
            step['expect']={}
            step['spec_quote']=''
    for row in payload['answers']:
        if not isinstance(row,dict) or not {'trace','step','output'} <= set(row):continue
        if type(row['trace']) is not int or type(row['step']) is not int or not isinstance(row['output'],str):continue
        key=(row['trace'],row['step'],row['output'])
        if key not in required:continue
        rows.setdefault(key,[]).append(row)
    retained=[];unconfirmed=[]
    for key in sorted(required):
        matches=rows.get(key,[])
        row=matches[0] if len(matches)==1 else {}
        number=(bit_pattern(row.get('value'),widths[key[2]]) if set(row)=={'trace','step','output','value','spec_quote'}
                and canonical_public_quote(row.get('spec_quote'),prompt) else None)
        if number is None:
            original=value['traces'][key[0]]['steps'][key[1]]
            unconfirmed.append(dict(trace=key[0],step=key[1],output=key[2],status='pending_confirmation',
                original_value=original['expect'][key[2]],original_spec_quote=original['spec_quote'],
                counts_as_verified=False,rtl_repair_allowed=False))
            continue
        step=new['traces'][row['trace']]['steps'][row['step']]
        step['expect'][row['output']]=number
        # All answer clauses are recorded in the independent response. The
        # rendered test uses the same public history, not DUT-derived values.
        step['spec_quote']=row['spec_quote']
        retained.append(dict(trace=key[0],step=key[1],output=key[2],spec_quote=row['spec_quote'],value=number))
    if report is not None:
        report.update(retained=retained,unconfirmed=unconfirmed,stimulus_history_preserved=True,
                      original_assertions_preserved=True,whole_spec_coverage='not_proven')
    if not retained or validate_scenarios(new,contract,prompt):return None
    return new


def generate_scenarios(*,task,contract,client,model,run_dir,max_tokens,timeout_seconds,seed,syntax_checker=None,recovery_feedback=None,coverage_scenarios=None):
    run_dir.mkdir(parents=True,exist_ok=True)
    deadline=time.monotonic()+timeout_seconds;attempts=[];result={'accepted':False,'reason':'scenario budget unavailable',
        'source':'model_public_scenarios','confidence':'advisory','repair_eligible':False,'testbench_file':None,
        'model':model,'attempts':attempts};value=None
    calls=[]
    result['model_calls']=calls
    review_seconds=45.0 if timeout_seconds>=120 else MIN_EXPECTATION_SECONDS
    result['budget_policy']={'total_seconds':timeout_seconds,'generation_ceiling_seconds':90.0,
        'expectation_reserve_seconds':review_seconds,'global_deadline_extended':False}
    active_phase='generation'
    def generate_phase(phase, number, **request):
        nonlocal active_phase
        active_phase=phase
        prefix=run_dir/f'{phase}_{number:02d}'
        call={'phase':phase,'timeout_seconds':request['timeout_seconds']}
        calls.append(call)
        call_started=time.monotonic()
        def persist(response):
            prefix.with_suffix('.response.txt').write_text(response.text,encoding='utf-8')
            prefix.with_suffix('.reasoning.txt').write_text(getattr(response,'reasoning',None) or '',encoding='utf-8')
        try:
            response=client.generate(**request,stream_callback=persist)
        except GenerationTimeoutError as error:
            response=error.partial_response
            persist(response)
            call.update(status='timeout',finish_reason=response.finish_reason,
                content_characters=len(response.text),reasoning_characters=len(response.reasoning or ''),
                usage=response.usage,request_policy=response.request_policy)
            raise
        except TimeoutError:
            call['status']='timeout_without_partial_response'
            raise
        except (ConnectionError,ValueError,OSError) as error:
            call.update(status='error',error_type=type(error).__name__)
            raise
        else:
            persist(response)
            call.update(status='returned',finish_reason=response.finish_reason,
                content_characters=len(response.text),reasoning_characters=len(getattr(response,'reasoning',None) or ''),
                usage=getattr(response,'usage',{}),request_policy=getattr(response,'request_policy',{}))
            return response
        finally:
            call['elapsed_seconds']=round(time.monotonic()-call_started,3)
            prefix.with_suffix('.metadata.json').write_text(json.dumps(call,indent=2),encoding='utf-8')
    targets=public_coverage_targets(coverage_scenarios,task.prompt,{p.name for p in contract.ports if p.direction=='output'})
    result['public_coverage_targets']=targets
    try:
        rebuild = False
        driver_interface = {'inputs': {p.name: {'width': p.width, 'packed_range': p.packed_range}
            for p in contract.ports if p.direction == 'input' and p.name not in contract.clock_ports},
            'outputs': {p.name: {'width': p.width, 'packed_range': p.packed_range}
            for p in contract.ports if p.direction == 'output'},
            'framework_owned_clocks': list(contract.clock_ports), 'sampling_edge': contract.clock_edge}
        for index in range(2):
            remaining=deadline-time.monotonic()
            generation_seconds=scenario_generation_allowance(remaining,
                syntax=syntax_checker is not None,review_seconds=review_seconds)
            if not generation_seconds:
                result['reason']='insufficient budget for scenario generation plus independent expectations'
                return result
            prompt='PUBLIC SPECIFICATION:\n'+task.prompt
            prompt+='\nEXACT DRIVER INTERFACE (only these inputs may be driven; clocks belong to framework):\n'+json.dumps(driver_interface)
            if targets:
                prompt+='\nPUBLIC CLAUSES TO CONSIDER (not prior expected values or proof of coverage):\n'+json.dumps(targets)+\
                    '\nDerive behavior independently from the whole specification. These clauses may interact; do not invent priority or initialization.'
            if recovery_feedback:
                prompt+='\nACTUAL PUBLIC TEST DIAGNOSTIC (not evidence that DUT is wrong):\n'+str(recovery_feedback)[-4000:]
            if index and not rebuild:
                prompt+='\nCURRENT SCENARIO REPRESENTATION:\n'+json.dumps(value)+'\nMECHANICAL ERRORS:\n'+json.dumps(errors)+\
                    '\nRepair only those representation fields. Preserve already-valid input patterns, expected values and evidence. Do not replace the scenario with a different test.'
            if rebuild:
                prompt+='\nThe earlier representation was unusable. Independently derive a new short test from public text; no earlier oracle is supplied. Mechanical diagnostics only:\n'+json.dumps(errors)
            metadata_repair=index and not rebuild and isinstance(value,dict) and isinstance(value.get('traces'),list)
            system=SCENARIO_SYSTEM
            if metadata_repair:
                system=('Repair scenario metadata only. Return {"updates":[{"path":["traces",0,"steps",0,"spec_quote"],"value":"exact public excerpt"}]}.'
                    ' Allowed paths: limitations (list of strings), traces/i/steps/j/spec_quote (string).'
                    ' To remove a stray non-object item in traces use {"path":["traces",i],"delete":true}.'
                    ' Indices refer to the original representation; never delete a real trace.'
                    ' Do not change inputs, expected values, timing, or replace the full test. Unsupported repairs return updates:[].')
            response=generate_phase('generation',index+1,model=model,messages=[{'role':'system','content':system},
                {'role':'user','content':prompt}],temperature=0,top_p=0.01,max_tokens=min(2048,max_tokens),
                reasoning_effort='none',response_format={'type':'json_object'},stream=True,
                timeout_seconds=generation_seconds,seed=None if seed is None else seed+index)
            (run_dir/f'scenarios_{index+1}.response.txt').write_text(response.text,encoding='utf-8')
            try:
                parsed=json.loads(response.text)
                value,normalizations=normalize_scenarios(repair_scenario_metadata(value,parsed,task.prompt) if metadata_repair else parsed,contract)
                errors=validate_scenarios(value,contract,task.prompt)
            except (ValueError,TypeError,IndexError,KeyError):value=None;errors=['complete scenario JSON or valid metadata repair required']
            if response.finish_reason in ('timeout','length'):errors=['incomplete scenario response']
            attempts.append({'attempt':index+1,'validation_errors':errors,
                             'scheduling_normalizations':normalizations if value is not None else []})
            if isinstance(value,dict) and value.get('supported') is False:
                result['reason']='model reports scenario representation unsupported';return result
            if not errors:break
            if (index==0 and isinstance(value,dict) and isinstance(value.get('traces'),list)
                    and not metadata_recovery_supported(value,errors,task.prompt)):
                # A metadata patch cannot change clocks/stimuli/timing. Use
                # the existing second slot for a BLIND new representation,
                # never a patch to fit expected answers to the DUT.
                rebuild = True
                result['recovery_mode']='independent_public_rebuild'
        if value is None or errors:
            result['reason']='invalid public scenario representation';return result
        result['observation_coverage']=scenario_observations(value,contract)
        (run_dir/'scenarios.json').write_text(json.dumps(value,indent=2),encoding='utf-8')
        source=render_scenarios(value,contract);path=run_dir/'self_test.sv';path.write_text(source,encoding='utf-8')
        remaining=deadline-time.monotonic()
        if syntax_checker is not None:
            active_phase='driver_syntax'
            if remaining<5:result['reason']='no scenario syntax-check budget';return result
            syntax=syntax_checker(source,run_dir/'syntax',min(10.0,remaining))
            result['syntax_check']=syntax
            if syntax.get('status')!='passed':result['reason']='generated scenario driver syntax unavailable/failed';return result
        remaining=deadline-time.monotonic()
        review_limit=min(review_seconds,remaining-(SYNTAX_SECONDS if syntax_checker is not None else 0.0))
        if review_limit<MIN_EXPECTATION_SECONDS-0.01:result['reason']='no scenario semantic-review budget';return result
        # Replace the oracle-visible critic + disputed-only adjudication with
        # ONE blind public derivation. Same-model agreement remains advisory.
        response=generate_phase('independent_expectations',1,model=model,messages=[{'role':'system','content':
                'Independently derive the requested settled output values from ONLY the public specification '
                'and input histories. Initial hardware state is UNKNOWN unless the public specification '
                'explicitly establishes it. Return JSON '
                '{"answers":[{"trace":0,"step":0,"output":"public name","value":0,"spec_quote":"exact public clause supporting this value"}]} '
                'with one answer per requested output/step. For an unknown value use value:null for '
                'THAT output/step and continue answering the rest. A later reset/load can establish '
                'a known value even if earlier steps are unknown. Return answers:[] only if all are unknown. '
                'phase=edge checks after the LAST of cycles active edges with NBA settled; '
                'phase=settled drives then checks without any clock edge. '
                'No previous expected values, critic or DUT is supplied. '+RELATION_SANITY+MODULE_SCOPE_GUIDANCE},
                {'role':'user','content':'PUBLIC SPECIFICATION:\n'+task.prompt+'\nINPUT HISTORIES AND QUESTIONS:\n'+
                    json.dumps(expectation_questions(value))}],temperature=0,top_p=0.01,max_tokens=min(2048,max_tokens),
                reasoning_effort='none',response_format={'type':'json_object'},stream=True,
                timeout_seconds=review_limit,seed=None if seed is None else seed+209759)
        (run_dir/'independent_adjudication.txt').write_text(response.text,encoding='utf-8')
        payload=json.loads(response.text)
        if response.finish_reason in ('timeout','length'):
            result['reason']='independent public expectations remain unknown';return result
        retention={}
        independent=independent_scenarios(payload,value,contract,task.prompt,report=retention)
        result['assertion_retention']=retention
        (run_dir/'assertion_retention.json').write_text(json.dumps(retention,indent=2),encoding='utf-8')
        if independent is None:
            result['reason']='independent public expectations incomplete or ungrounded; original test not authorized';return result
        result['proposed_observation_coverage']=result['observation_coverage']
        result['observation_coverage']=scenario_observations(independent,contract)
        if all(a['expect']==b['expect'] for x,y in zip(independent['traces'],value['traces'])
               for a,b in zip(x['steps'],y['steps'])):
            result['independent_adjudication_agrees']=True
            result['oracle_source']='blind_public_agreement_advisory'
        else:
            result['review_disputed']=True
            # Preserve the original oracle; a different derivation is advisory.
            (run_dir/'independent_scenarios.json').write_text(json.dumps(independent,indent=2),encoding='utf-8')
            path=run_dir/'independent_self_test.sv';source=render_scenarios(independent,contract)
            path.write_text(source,encoding='utf-8')
            if syntax_checker is not None:
                active_phase='independent_driver_syntax'
                remaining=deadline-time.monotonic()
                if remaining<5:result['reason']='no independent scenario syntax budget';return result
                syntax=syntax_checker(source,run_dir/'independent_syntax',min(10.0,remaining))
                result['independent_syntax_check']=syntax
                if syntax.get('status')!='passed':result['reason']='independent driver syntax unavailable/failed';return result
            result['oracle_source']='independent_public_derivation'
        result.update(accepted=True,reason='accepted advisory public scenarios',testbench_file=str(path.resolve()))
    except (TimeoutError,ConnectionError,ValueError,TypeError,KeyError,OSError) as error:
        result['reason']='scenario generation/review unavailable: '+type(error).__name__
        result['failure_phase']=active_phase
        if isinstance(error,TimeoutError):
            # Re-running the entire same protocol with a smaller remainder is
            # not recovery. Keep the candidate; another evidence path may help.
            result['retryable']=False
    finally:
        result['elapsed_seconds']=round(timeout_seconds-max(0,deadline-time.monotonic()),3)
        (run_dir/'scenario_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result
