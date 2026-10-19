import copy
import json
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import rtl_completeness_issues
from fpga_agent.llm import GenerationResponse
from fpga_agent.rtl_checks import PortContract,check_candidate
from fpga_agent.test_scenarios import (normalize_scenarios,validate_scenarios,render_scenarios,
    scenario_support,independent_scenarios,generate_scenarios,bit_pattern,repair_scenario_metadata)
from fpga_agent.verilog_eval import PublicRTLTask


PROMPT='Implement TopModule.\n - input payload (8 bits)\n - output received (8 bits)\nThe output equals the input continuously.'
QUOTE='The output equals the input continuously.'
CONTRACT=extract_design_contract(PROMPT)


def scenarios():
    return {'schema_version':1,'supported':True,'traces':[{'steps':[
        {'inputs':{'payload':17},'expect':{'received':18},'spec_quote':QUOTE}]}]}


@pytest.mark.parametrize('width',[1,5,16,256,1024,4096])
def test_port_bit_patterns_are_encoded_without_truncation(width):
    assert bit_pattern(-1,width)==(1<<width)-1
    assert bit_pattern(hex((1<<width)-1),width)==(1<<width)-1
    assert bit_pattern((1<<width),width) is None
    assert bit_pattern(-(1<<(width-1))-1,width) is None
    assert bit_pattern(f"{width+1}'h1",width) is None
    assert bit_pattern('payload+1',width) is None
    assert bit_pattern(True,width) is None


def test_signed_and_noncanonical_ports_keep_their_public_declarations():
    contract=replace(CONTRACT,ports=(PortContract('input','payload',8,'[2:9]',True),
                                    PortContract('output','received',8,'[11:4]',True)))
    assert scenario_support(contract)[0]
    value=scenarios();value['traces'][0]['steps'][0].update(inputs={'payload':-1},expect={'received':"8'hff"})
    value,changes=normalize_scenarios(value,contract)
    assert changes and not validate_scenarios(value,contract,PROMPT)
    source=render_scenarios(value,contract)
    assert 'logic signed [2:9] payload;' in source and 'logic signed [11:4] received;' in source
    assert "payload=8'd255;" in source


@pytest.mark.parametrize('bad',['none','missing','duplicate','bad_quote','out_of_range','unknown_output'])
def test_new_independent_test_requires_complete_grounded_answers(bad):
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    row={'trace':0,'step':0,'output':'received','value':17,'spec_quote':QUOTE}
    payload={'answers':[row]}
    if bad=='missing':payload['answers']=[]
    if bad=='duplicate':payload['answers'].append(copy.deepcopy(row))
    if bad=='bad_quote':row['spec_quote']='Invented inversion.'
    if bad=='out_of_range':row['value']=256
    if bad=='unknown_output':row['output']='internal_register'
    new=independent_scenarios(payload,original,CONTRACT,PROMPT)
    assert (new is not None)==(bad=='none')
    assert original['traces'][0]['steps'][0]['expect']=={'received':18}
    if new:assert new['traces'][0]['steps'][0]['expect']=={'received':17}


def test_disputed_oracle_uses_existing_independent_answers_without_extra_model_call(tmp_path):
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    replies=iter([original,
        {'answers':[{'trace':0,'step':0,'output':'received','value':17,'spec_quote':QUOTE}]}])
    calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(next(replies)),'local',0,'stop')
    result=generate_scenarios(task=PublicRTLTask('unseen',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=90,seed=0)
    assert len(calls)==2 and result['accepted'] and not result['repair_eligible']
    assert result['oracle_source']=='independent_public_derivation'
    assert '"expect"' not in calls[1]['messages'][1]['content']
    assert json.loads((tmp_path/'scenarios.json').read_text())==original
    assert json.loads((tmp_path/'independent_scenarios.json').read_text())['traces'][0]['steps'][0]['expect']=={'received':17}
    assert result['testbench_file'].endswith('independent_self_test.sv')


@pytest.mark.parametrize('field',['inputs','expect','cycles','phase'])
def test_metadata_recovery_cannot_rewrite_behavior(field):
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    before=copy.deepcopy(original)
    with pytest.raises(ValueError):
        repair_scenario_metadata(original,{'updates':[{'path':['traces',0,'steps',0,field],'value':0}]},PROMPT)
    assert original==before


def test_metadata_recovery_preserves_valid_evidence_and_actual_traces():
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    for update in ({'path':['traces',0],'delete':True},
                   {'path':['traces',0,'steps',0,'spec_quote'],'value':QUOTE}):
        with pytest.raises(ValueError):repair_scenario_metadata(original,{'updates':[update]},PROMPT)


def test_bounded_metadata_recovery_and_blind_confirmation(tmp_path):
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    original['traces'][0]['steps'][0]['spec_quote']='A paraphrase, not public evidence.'
    original['traces'].append('limitations')
    patch={'updates':[{'path':['traces',1],'delete':True},
        {'path':['traces',0,'steps',0,'spec_quote'],'value':QUOTE}]}
    answers={'answers':[{'trace':0,'step':0,'output':'received','value':17,'spec_quote':QUOTE}]}
    replies=iter([original,patch,answers]);calls=[]
    def generate(**kw):
        calls.append(kw);return GenerationResponse(json.dumps(next(replies)),'local',0,'stop')
    result=generate_scenarios(task=PublicRTLTask('renamed',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=90,seed=0)
    assert result['accepted'] and len(calls)==3 and not result['repair_eligible']
    saved=json.loads((tmp_path/'scenarios.json').read_text())
    assert saved['traces'][0]['steps'][0]['expect']=={'received':18}
    assert saved['traces'][0]['steps'][0]['inputs']=={'payload':17}
    assert 'metadata only' in calls[1]['messages'][0]['content']
    assert '"expect"' not in calls[2]['messages'][1]['content']


@pytest.mark.parametrize('defect',['missing','quote','assumption'])
def test_blind_oracle_cannot_authorize_incomplete_or_ungrounded_agreement(tmp_path,defect):
    original,_=normalize_scenarios(scenarios(),CONTRACT)
    answers={'answers':[{'trace':0,'step':0,'output':'received','value':18,'spec_quote':QUOTE}]}
    if defect=='missing':answers['answers']=[]
    if defect=='quote':answers['answers'][0]['spec_quote']='made up'
    if defect=='assumption':answers['assumptions']=['input changes output by one']
    replies=iter([original,answers])
    result=generate_scenarios(task=PublicRTLTask('renamed',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=lambda **kw:GenerationResponse(json.dumps(next(replies)),'local',0,'stop')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=90,seed=0)
    assert not result['accepted'] and not result['repair_eligible']


@pytest.mark.parametrize('defect',['input','phase','missing_checks','trace_object','limits'])
def test_non_metadata_defects_do_not_waste_a_metadata_retry(tmp_path,defect):
    value,_=normalize_scenarios(scenarios(),CONTRACT);calls=[]
    step=value['traces'][0]['steps'][0]
    if defect=='input':step['inputs']['payload']=256
    if defect=='phase':step.update(phase='edge',cycles=1)
    if defect=='missing_checks':step['expect']={}
    if defect=='trace_object':value['traces'].append({'steps':'not a trace'})
    if defect=='limits':value['traces']*=4
    def generate(**kw):
        calls.append(kw);return GenerationResponse(json.dumps(value),'local',0,'stop')
    result=generate_scenarios(task=PublicRTLTask('arbitrary',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=90,seed=0)
    assert not result['accepted'] and len(calls)==2 and not result['repair_eligible']
    assert result['recovery_mode']=='independent_public_rebuild'
    assert 'CURRENT SCENARIO REPRESENTATION' not in calls[1]['messages'][1]['content']
    assert 'earlier oracle' in calls[1]['messages'][1]['content']


def test_new_scenario_mode_receives_only_public_coverage_targets(tmp_path):
    from fpga_agent.behavior_coverage import public_coverage_targets
    from fpga_agent.self_test import generate_public_self_test
    hints=[{'public_quote':QUOTE,'outputs':['received'],'instruction':'COPY THE OLD ANSWER',
            'expected':{'received':99},'context_label':'PRIVATE_INTERNAL_STATE'},
           {'spec_quote':QUOTE,'inputs':{'payload':0},'required_target':'OLD_PLANNED_STATE'},
           {'public_quote':'not public text','outputs':['received']},
           {'public_quote':QUOTE,'outputs':['invented']}]
    projected=public_coverage_targets(hints,PROMPT,{'received'})
    assert len(projected)==2
    assert not any(x in json.dumps(projected) for x in ('OLD','COPY','expected','payload','PRIVATE'))
    value,_=normalize_scenarios(scenarios(),CONTRACT)
    replies=iter([value,{'answers':[{'trace':0,'step':0,'output':'received','value':18,'spec_quote':QUOTE}]}]);calls=[]
    def generate(**kw):
        calls.append(kw);return GenerationResponse(json.dumps(next(replies)),'local',0,'stop')
    result=generate_public_self_test(task=PublicRTLTask('unseen',PROMPT),
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,max_tokens=2048,
        timeout_seconds=90,seed=0,scenario_mode=True,coverage_scenarios=hints,allow_model_generation=True)
    assert result.accepted and len(calls)==2
    request=calls[0]['messages'][1]['content']
    assert 'PUBLIC CLAUSES TO CONSIDER' in request and QUOTE in request
    assert not any(x in request for x in ('COPY THE OLD ANSWER','PRIVATE_INTERNAL_STATE','OLD_PLANNED_STATE'))
    meta=json.loads((tmp_path/'scenario_result.json').read_text())
    assert meta['observation_coverage']['assertions_by_output']=={'received':1}
    assert meta['observation_coverage']['behavioral_completeness']=='not_proven'


def test_output_assertion_inventory_does_not_claim_unchecked_outputs_are_verified():
    from fpga_agent.test_scenarios import scenario_observations
    value,_=normalize_scenarios(scenarios(),CONTRACT)
    contract=replace(CONTRACT,ports=CONTRACT.ports+(PortContract('output','other',1),))
    observed=scenario_observations(value,contract)
    assert observed['outputs_without_assertions']==['other']
    assert not observed['affects_pass_verdict']


@pytest.mark.parametrize('placeholder',['// ...','// Remaining branches omitted','/* TODO: implement all cases */'])
def test_explicit_incomplete_design_routes_to_repair(placeholder):
    source='module TopModule(input a,output y); assign y=a;\n'+placeholder+'\nendmodule'
    assert rtl_completeness_issues(source,'TopModule')
    result=check_candidate(source,prompt='Implement TopModule(input a, output y).',design_top='TopModule')
    assert any(i.code=='incomplete_implementation' for i in result.issues)
    assert not rtl_completeness_issues('module TopModule(input a,output y); assign y=a; endmodule','TopModule')


@pytest.mark.parametrize('width',[2,4,7])
@pytest.mark.parametrize('defect',['overflow','duplicate','none'])
def test_enum_checks_do_not_depend_on_state_names_or_meanings(width,defect):
    second=2**width if defect=='overflow' else 0 if defect=='duplicate' else 1
    source=f"module TopModule(input a,output y); typedef enum logic [{width-1}:0] {{ALPHA={width}'d0,BETA={width}'d{second}}} phase_t; assign y=a; endmodule"
    result=check_candidate(source,prompt='Implement TopModule(input a,output y).',design_top='TopModule')
    enum_errors=[i for i in result.issues if i.code.startswith('enum_')]
    assert bool(enum_errors)==(defect!='none')


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_REAL_VIVADO')!='1',reason='opt-in actual local EDA')
@pytest.mark.parametrize('width,wrong',[(8,False),(1024,False),(8,True)])
def test_real_vivado_patterns_ranges_and_oracle_recovery(tmp_path,width,wrong):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.vivado import verify_rtl
    left,right=(2,9) if width==8 else (width-1,0)
    contract=replace(CONTRACT,ports=(PortContract('input','payload',width,f'[{left}:{right}]',True),
                                    PortContract('output','received',width,f'[{width+3}:4]',True)))
    value=scenarios();value['traces'][0]['steps'][0].update(inputs={'payload':hex((1<<width)-3)},expect={'received':-3})
    value,_=normalize_scenarios(value,contract)
    assert not validate_scenarios(value,contract,PROMPT)
    tb=tmp_path/'test.sv';tb.write_text(render_scenarios(value,contract))
    rtl=tmp_path/'dut.sv';rtl.write_text(f'module TopModule(input signed [{left}:{right}] payload, output signed [{width+3}:4] received); assign received='+('~payload' if wrong else 'payload')+'; endmodule')
    result=verify_rtl(tools=resolve_vivado_tools(),rtl_file=rtl,testbench_file=tb,support_files=[],design_top='TopModule',
        testbench_top='fpga_agent_selftest',run_dir=tmp_path/'eda',task_id='generic_patterns',
        pass_marker='SELFTEST_PASS',simulation_fail_patterns=(r'SELFTEST_FAIL',),run_synthesis=False,total_timeout=60)
    assert result.passed is not wrong,result.to_dict()
