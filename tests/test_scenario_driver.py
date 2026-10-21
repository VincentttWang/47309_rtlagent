import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.llm import GenerationResponse
from fpga_agent.models import StageResult
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.test_scenarios import (validate_scenarios,render_scenarios,scenario_support,
    expectation_questions,generate_scenarios,compile_test_driver,normalize_scenarios)
from fpga_agent.verilog_eval import PublicRTLTask


PROMPT=('Implement TopModule.\n - input clk\n - input clear\n - input run\n - output value (3 bits)\n'
    'All logic uses the positive edge of the clock. An active-high synchronous clear sets value to 2. '
    'Clear overrides run. Otherwise run enables incrementing, wrapping from 6 to 0; otherwise hold.')
QUOTE='An active-high synchronous clear sets value to 2.'
CONTRACT=extract_design_contract(PROMPT)


def scenario():
    return dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='sampling',steps=[
        dict(inputs={'clear':1,'run':0},phase='edge',cycles=1,expect={'value':2},spec_quote=QUOTE),
        dict(inputs={'clear':0,'run':1},phase='edge',cycles=2,expect={'value':4},
             spec_quote='run enables incrementing, wrapping from 6 to 0; otherwise hold.')])])


def test_neutral_schedule_defaults_never_rewrite_behavior():
    prompt='Implement TopModule.\n - input source\n - output result\nResult equals source.'
    contract=extract_design_contract(prompt)
    value=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='comb',steps=[
        dict(inputs={'source':1},expect={'result':0},spec_quote='Result equals source.')])])
    normalized,changes=normalize_scenarios(value,contract)
    step=normalized['traces'][0]['steps'][0]
    assert changes and step['phase']=='settled' and step['cycles']==0
    assert step['expect']=={'result':0}  # deliberately wrong oracle remains wrong
    assert 'phase' not in value['traces'][0]['steps'][0]  # original preserved
    assert not validate_scenarios(normalized,contract,prompt)
    step['cycles']=1
    normalized,changes=normalize_scenarios(normalized,contract)
    assert changes and normalized['traces'][0]['steps'][0]['cycles']==0
    step['phase']='edge'
    invalid,_=normalize_scenarios(normalized | {'traces':[dict(name='bad',steps=[step])]},contract)
    assert validate_scenarios(invalid,contract,prompt)  # never reinterpret an explicit edge


def test_clocked_schedule_does_not_guess_missing_phase():
    value=scenario();step=value['traces'][0]['steps'][0]
    del step['cycles']
    normalized,_=normalize_scenarios(value,CONTRACT)
    assert normalized['traces'][0]['steps'][0]['cycles']==1
    del step['phase']
    normalized,_=normalize_scenarios(value,CONTRACT)
    assert validate_scenarios(normalized,CONTRACT,PROMPT)


@pytest.mark.parametrize('defect',['valid','self_reference','clock_drive','missing_drive','bad_quote',
    'unknown_output','negative_value','overflow','boolean_value','bad_phase','extra_code','zero_cycles'])
def test_scenario_validation_is_structural_not_an_answer_generator(defect):
    value=scenario();step=value['traces'][0]['steps'][0]
    if defect=='self_reference':step['expect']['value']='value'
    if defect=='clock_drive':step['inputs']['clk']=1
    if defect=='missing_drive':del step['inputs']['run']
    if defect=='bad_quote':step['spec_quote']='Invented asynchronous reset.'
    if defect=='unknown_output':step['expect']={'invented':1}
    if defect=='negative_value':step['expect']['value']=-1
    if defect=='overflow':step['expect']['value']=8
    if defect=='boolean_value':step['expect']['value']=True
    if defect=='bad_phase':step['phase']='at_rising_edge_without_settlement'
    if defect=='extra_code':step['code']='value = 0;'
    if defect=='zero_cycles':step['cycles']=0
    assert bool(validate_scenarios(value,CONTRACT,PROMPT))==(defect!='valid')


@pytest.mark.parametrize('edge',['posedge','negedge'])
def test_renderer_has_stable_drives_precheck_nba_settlement_and_no_state_initialization(edge):
    from dataclasses import replace
    contract=replace(CONTRACT,clock_edge=edge)
    source=render_scenarios(scenario(),contract)
    active='1' if edge=='posedge' else '0'
    assert f"#2;\nclk=1'b{active};\n#1;\nif (agent_cycle==0) begin" in source
    assert "value='x" not in source and "value=3'd2" not in source  # never initializes DUT output
    assert "if (value !== 3'd2)" in source
    assert 'pre_q = q' not in source and '@(posedge' not in source
    assert source.index('integer agent_cycle;')<source.index('initial begin')


def test_combinational_and_asynchronous_settled_steps_do_not_add_clock_edges():
    prompt='Implement TopModule.\n - input source\n - output result\nResult equals source.'
    contract=extract_design_contract(prompt)
    value=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='comb',steps=[
        dict(inputs={'source':1},phase='settled',cycles=0,expect={'result':1},spec_quote='Result equals source.')])])
    assert scenario_support(contract)[0] and not validate_scenarios(value,contract,prompt)
    source=render_scenarios(value,contract)
    assert source.index('#1;') < source.index('SCENARIO_POINT') < source.index('if (result')
    assert 'clk=' not in source


def test_independent_questions_withhold_original_values_and_preserve_full_history():
    value=scenario();questions=expectation_questions(value)
    assert len(questions[0]['steps'])==2
    assert 'expect' not in json.dumps(questions) and 'spec_quote' not in json.dumps(questions)


@pytest.mark.parametrize('case',['agree','hex_agreement','different','syntax_failed','invalid_json'])
def test_blind_derivation_does_not_silently_rewrite_expected_values(tmp_path,case):
    value=scenario();calls=[];events=[]
    answers={'answers':[dict(trace=0,step=0,output='value',value=2,spec_quote=QUOTE),
        dict(trace=0,step=1,output='value',value=4,spec_quote=scenario()['traces'][0]['steps'][1]['spec_quote'])]}
    if case=='different':answers['answers'][1]['value']=5
    if case=='hex_agreement':answers['answers'][1]['value']='0x4'
    responses=[json.dumps(value),json.dumps(answers)]
    if case=='invalid_json':responses=['{"schema_version":',json.dumps(value),json.dumps(answers)]
    def generate(**kw):
        calls.append(kw);events.append('model')
        return GenerationResponse(responses.pop(0),'local',0,'stop')
    def syntax(source,directory,budget):
        events.append('syntax');return dict(status='failed' if case=='syntax_failed' else 'passed')
    result=generate_scenarios(task=PublicRTLTask('unseen',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,max_tokens=2048,
        timeout_seconds=90,seed=0,syntax_checker=syntax)
    assert result['accepted']==(case!='syntax_failed')
    assert not result['repair_eligible']
    if case=='syntax_failed':assert len(calls)==1
    else:assert events.index('syntax')<len(events)-1  # compile before semantic review
    if case in ('hex_agreement','different'):
        last=calls[-1]['messages'][1]['content']
        assert 'MODEL SCENARIOS' not in last and 'disputed expected value' not in last
        assert '"expect"' not in last
        assert json.loads((tmp_path/'scenarios.json').read_text())==value
    if case in ('agree','hex_agreement'):
        assert result['oracle_source']=='blind_public_agreement_advisory'


def test_new_generator_mode_is_selected_by_interface_not_task_name(tmp_path):
    responses=iter([json.dumps(scenario()),json.dumps({'answers':[
        dict(trace=0,step=j,output='value',value=s['expect']['value'],spec_quote=s['spec_quote'])
        for j,s in enumerate(scenario()['traces'][0]['steps'])]})])
    result=generate_public_self_test(task=PublicRTLTask('completely_new_name',PROMPT),
        client=SimpleNamespace(generate=lambda **kw:GenerationResponse(next(responses),'local',0,'stop')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=60,seed=0,scenario_mode=True,allow_model_generation=True)
    assert result.accepted and result.source=='model_public_scenarios' and not result.repair_eligible


def test_syntax_stub_is_interface_only_and_never_simulated(tmp_path,monkeypatch):
    calls=[]
    def stage(*args,**kw):calls.append(args);return StageResult('test_syntax','passed')
    monkeypatch.setattr('fpga_agent.vivado._stage_result',stage)
    result=compile_test_driver(source=render_scenarios(scenario(),CONTRACT),contract=CONTRACT,
        tools=SimpleNamespace(xvlog='xvlog'),run_dir=tmp_path,timeout_seconds=5)
    assert result['status']=='passed' and not calls and result['backend']=='pyslang'
    stub=(tmp_path/'interface_only_stub.sv').read_text()
    assert 'always' not in stub and 'assign' not in stub and "3'd2" not in stub
    assert 'not AMD acceptance' in result['scope']


def test_unsupported_interface_never_forces_a_single_clock_driver():
    from dataclasses import replace
    assert not scenario_support(replace(CONTRACT,clock_ports=('clk','other')))[0]
    assert not scenario_support(replace(CONTRACT,clock_edge=None))[0]


def test_agent_uses_one_review_cache_bound_to_exact_source(tmp_path,monkeypatch):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.self_test import SelfTestGenerationResult
    from test_public_relation_generalization import STATE_PROMPT,state_source
    events=[];source=state_source();best=tmp_path/'best.sv';best.write_text(source)
    client=SimpleNamespace(generate=lambda **kw:(events.append('code') or GenerationResponse(source,'local',0,'stop')))
    def test(**kw):
        events.append('test');return SelfTestGenerationResult(False,'fixture',None)
    def controller(**kw):
        events.append('controller')
        first=kw['candidate_review_provider'](source,None,tmp_path/'review',60)
        assert kw['candidate_review_provider'](source,None,tmp_path/'cached',60)==first
        second=kw['candidate_review_provider'](source+'\n',None,tmp_path/'review2',60)
        assert first==second=={'status':'unknown','diagnostics':[]}
        return dict(passed=False,termination_reason='behavior_unverified',best_candidate_file=str(best),
                    behavioral_verification='unverified')
    monkeypatch.setattr('fpga_agent.agent.generate_public_self_test',test)
    monkeypatch.setattr('fpga_agent.agent.run_controller',controller)
    def review(**kw):
        assert 'sampled_review' not in kw  # no mandatory early audit
        assert kw['timeout_seconds']<=60
        events.append('full_review')
        return dict(status='unknown',diagnostics=[])
    monkeypatch.setattr('fpga_agent.agent.review_candidate',review)
    run_agent(task=PublicRTLTask('unseen',STATE_PROMPT),run_dir=tmp_path/'run',tools=None,
        client=client,generation_config=GenerationConfig('local',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert events==['code','test','controller','full_review','full_review']


@pytest.mark.parametrize('total,expected,limit',[(355,[71,31,31,31],71),(900,[180,120,100,60],180)])
def test_initial_and_recovery_model_tests_share_one_actual_time_budget(tmp_path,monkeypatch,total,expected,limit):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.self_test import SelfTestGenerationResult
    clock=[0.0];allocations=[];spent=[0.0]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    source='module TopModule(input signal,output result); assign result=signal; endmodule'
    best=tmp_path/'best.sv';best.write_text(source)
    def test(**kw):
        allocation=kw['timeout_seconds'];allocations.append(allocation)
        # Mirror real low-budget abstention; no inference below useful budget.
        if allocation>=60:clock[0]+=40;spent[0]+=40
        return SelfTestGenerationResult(False,'fixture',None)
    def controller(**kw):
        for i in range(3):kw['test_recovery_provider'](tmp_path/f'recover_{i}',120)
        return dict(passed=False,termination_reason='behavior_unverified',best_candidate_file=str(best),
                    behavioral_verification='unverified')
    monkeypatch.setattr(module,'generate_public_self_test',test)
    monkeypatch.setattr(module,'run_controller',controller)
    module.run_agent(task=PublicRTLTask('unseen','Implement TopModule.\n - input signal\n - output result\nResult follows signal.'),
        run_dir=tmp_path/'run',tools=None,client=SimpleNamespace(generate=lambda **kw:GenerationResponse(source,'local',0,'stop')),
        generation_config=GenerationConfig('local',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=total),knowledge_base=VivadoKnowledgeBase([]))
    assert allocations==expected and spent[0]<=limit


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit local Vivado integration check')
@pytest.mark.parametrize('edge,wrong',[('posedge',False),('negedge',False),('posedge',True)])
def test_real_vivado_generic_driver_sampling_and_error_detection(tmp_path,edge,wrong):
    from dataclasses import replace
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.vivado import verify_rtl
    contract=replace(CONTRACT,clock_edge=edge)
    source=('module TopModule(input clk,clear,run,output reg [2:0] value); always @('+edge+' clk) '
        "if(clear) value<=3'd2; else if(run) if(value==3'd6) value<=0; else value<=value+1'b1; endmodule")
    if wrong:source=source.replace("value+1'b1","value+2'd2")
    rtl=tmp_path/'dut.sv';rtl.write_text(source)
    tb=tmp_path/'tb.sv';tb.write_text(render_scenarios(scenario(),contract))
    result=verify_rtl(tools=resolve_vivado_tools(),rtl_file=rtl,testbench_file=tb,support_files=[],
        design_top='TopModule',testbench_top='fpga_agent_selftest',run_dir=tmp_path/'vivado',task_id='generic_fixture',
        pass_marker='SELFTEST_PASS',simulation_fail_patterns=(r'SELFTEST_FAIL',),run_synthesis=False,total_timeout=60)
    assert result.passed is not wrong, result.to_dict()
