"""Real execution facts, blind expectation adjudication and counter boundaries."""
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.counterexample_review import review_counterexample
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.llm import GenerationResponse
from fpga_agent.public_relations import literal_temporal_relation,validate_relation
from fpga_agent.public_temporal import temporal_scenarios
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.test_scenarios import render_scenarios,validate_scenarios
from fpga_agent.verification_evidence import executed_scenario_witness
from fpga_agent.verilog_eval import PublicRTLTask


def counter_prompt(name='value',start=0,end=999,reset=0,edge='positive',style='synchronous'):
    return (f'Implement TopModule.\n - input clock\n - input clear\n - output {name} (10 bits)\n'
        f'The module counts from {start} to {end}, inclusive, with a period of {abs(end-start)+1} cycles. '
        f'All sequential logic is triggered on the {edge} edge of clock. '
        f'The clear input is active high {style}, and should reset the counter to {reset}.')


@pytest.mark.parametrize('start,end,reset',[(0,999,0),(5,8,6),(9,0,4),(0,1,0)])
@pytest.mark.parametrize('name',['q','payload'])
@pytest.mark.parametrize('edge',['positive','negative'])
def test_counter_relations_execute_boundaries_without_name_or_direction_rules(start,end,reset,name,edge):
    prompt=counter_prompt(name,start,end,reset,edge);contract=extract_design_contract(prompt)
    r=literal_temporal_relation(prompt,contract)
    assert r and r.kind=='counter' and r.source=='literal_public_relation'
    history=temporal_scenarios(r,contract)
    assert not validate_scenarios(history,contract,prompt)
    current=None;values=[]
    for s in history['traces'][0]['steps']:
        if s['phase']=='edge':
            for _ in range(s['cycles']):
                if s['inputs']['clear']:current=reset
                else:current=min(start,end)+(current-min(start,end)+(1 if end>=start else -1))%(abs(end-start)+1)
        assert s['expect']=={name:current}
        values.append(current)
    assert min(start,end) in values and max(start,end) in values


@pytest.mark.parametrize('defect',['extra_control','stride','period','reset_missing','wrap_unspecified','saturating'])
def test_literal_counter_does_not_guess_missing_or_conflicting_facts(defect):
    prompt=counter_prompt()
    if defect=='extra_control':prompt=prompt.replace(' - input clear',' - input enable\n - input clear')
    if defect=='stride':prompt+=' Increment by 2.'
    if defect=='period':prompt=prompt.replace('period of 1000','period of 999')
    if defect=='reset_missing':prompt=prompt.replace('and should reset the counter to 0','but its reset value is unspecified')
    if defect=='wrap_unspecified':prompt=prompt.replace(', with a period of 1000 cycles','')
    if defect=='saturating':prompt+=' Stop at the upper bound.'
    assert literal_temporal_relation(prompt,extract_design_contract(prompt)) is None


def bound_fixture(tmp_path,*,expected=0,phase='edge'):
    prompt=counter_prompt();task=PublicRTLTask('unseen',prompt);contract=extract_design_contract(prompt)
    value=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='reset',steps=[
        dict(inputs={'clear':1},phase=phase,cycles=1 if phase=='edge' else 0,
             expect={'value':expected},spec_quote='should reset the counter to 0')])])
    path=tmp_path/'self_test.sv';source=render_scenarios(value,contract)
    path.write_text(source,encoding='utf-8');(tmp_path/'scenarios.json').write_text(json.dumps(value),encoding='utf-8')
    source=path.read_bytes().decode('utf-8')
    failure=f'SELFTEST_FAIL trace=0 step=0 output=value expected={expected} actual=3e7'
    log=tmp_path/'simulate.log';log.write_text('SCENARIO_POINT 0 0 value 0\n'+failure+'\n',encoding='utf-8')
    verification=dict(testbench_file=str(path),stages=dict(compile={'status':'passed'},elaborate={'status':'passed'},
        simulate=dict(status='failed',return_code=0,log_file=str(log))))
    evidence=dict(candidate_sha256='candidate',test_sha256=hashlib.sha256(source.encode()).hexdigest(),
        failure=dict(category='functional_mismatch',diagnostics=[failure]),verification=verification)
    return task,source,evidence


@pytest.mark.parametrize('expected,status',[(0,'rtl_defect'),(1,'test_defect')])
def test_blind_bound_review_derives_values_without_copying_execution(tmp_path,expected,status):
    task,source,evidence=bound_fixture(tmp_path,expected=expected);calls=[]
    def generate(**kw):
        calls.append(kw);question=json.loads(kw['messages'][1]['content'].split('FRAMEWORK-BOUND INPUT HISTORY:\n')[1])
        assert 'test_expected' not in question and 'actual' not in question
        assert question['query']['output']=='value'
        assert question['query']['inputs']=={'clear':1}
        assert question['query']['history_index']==len(question['history'])-1
        assert all('expect' not in step for step in question['history'])
        return GenerationResponse(json.dumps(dict(status='determined',
            expected=0,spec_quote='should reset the counter to 0',unresolved=[],
            explanation='The specified synchronous reset has an active edge in this history.')),'local',0,'stop')
    result=review_counterexample(client=SimpleNamespace(generate=generate),model='local',task=task,
        evidence=evidence,test_source=source,run_dir=tmp_path/'review',timeout_seconds=60)
    assert result['status']==status and len(calls)==2
    assert calls[0]['messages']==calls[1]['messages']
    assert result['reviews'][0]['actual']=='999'


@pytest.mark.parametrize('defect',['stale_source','missing_log','wrong_diagnostic','duplicate_point','bad_sidecar'])
def test_framework_binding_never_reconstructs_missing_execution(tmp_path,defect):
    task,source,evidence=bound_fixture(tmp_path)
    if defect=='stale_source':source+=' changed'
    if defect=='missing_log':Path(evidence['verification']['stages']['simulate']['log_file']).unlink()
    if defect=='wrong_diagnostic':evidence['failure']['diagnostics'][0]=evidence['failure']['diagnostics'][0].replace('3e7','3e6')
    if defect=='duplicate_point':
        log=tmp_path/'simulate.log';log.write_text(log.read_text()+'SCENARIO_POINT 0 0 value 0\n')
    if defect=='bad_sidecar':(tmp_path/'scenarios.json').write_text('{}')
    assert executed_scenario_witness(evidence,source,task) is None


def test_unknown_phase_semantics_cannot_authorize_a_repair(tmp_path):
    task,source,evidence=bound_fixture(tmp_path,phase='settled')
    def generate(**kw):
        question=json.loads(kw['messages'][1]['content'].split('FRAMEWORK-BOUND INPUT HISTORY:\n')[1])
        assert question['history'][0]['phase']=='settled'
        return GenerationResponse(json.dumps(dict(witness_id=question['witness_id'],status='unknown',
            unresolved=['No active edge applied to synchronous reset.'])),'local',0,'stop')
    result=review_counterexample(client=SimpleNamespace(generate=generate),model='local',task=task,
        evidence=evidence,test_source=source,run_dir=tmp_path/'review',timeout_seconds=60)
    assert result['status']=='unknown'


@pytest.mark.parametrize('name',['clear','restart','signal17'])
def test_declared_event_roles_not_aliases_or_incidental_mentions(name):
    prompt=counter_prompt().replace('clear',name)
    assert extract_design_contract(prompt).reset_ports==(name,)
    misleading=prompt.replace(f'The {name} input is active high synchronous, and should reset the counter to 0.',
        f'The {name} input is zero when a synchronous active high reset occurs elsewhere.')
    assert name not in extract_design_contract(misleading).reset_ports


def test_explicit_reset_level_is_not_overridden_by_port_suffix():
    prompt=counter_prompt().replace('clear','rst_n')
    contract=extract_design_contract(prompt)
    assert contract.reset_polarity=='active_high'
    ambiguous=prompt+' An active-low reset is also specified.'
    assert extract_design_contract(ambiguous).reset_polarity is None


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_counter_reset_wrap_and_hold(tmp_path,wrong):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    prompt=counter_prompt(start=3,end=7,reset=3);task=PublicRTLTask('unseen',prompt)
    result=generate_public_self_test(task=task,client=None,model='unused',run_dir=tmp_path/'test',
        max_tokens=2048,timeout_seconds=0,seed=0)
    assert result.accepted and result.repair_eligible
    path=tmp_path/'candidate.sv'
    path.write_text('module TopModule(input clock,clear,output reg [9:0] value); '
        f'always @(posedge clock) if(clear) value<=10\'d{7 if wrong else 3}; '
        "else value<=value==7?3:value+1; endmodule")
    evaluation=evaluate_public_candidate(task=task,candidate_file=path,run_dir=tmp_path/'evaluation',
        tools=resolve_vivado_tools(),self_testbench_file=Path(result.testbench_file),
        self_test_repair_eligible=True,defer_synthesis=True,lint_enabled=False,total_timeout=90)
    assert evaluation['passed'] is not wrong
    assert bool(evaluation['executed_public_points']['failed']) is wrong


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('mode',['combinational','permuted','registered'])
def test_real_amd_decimal_enable_current_state_without_assumed_order(tmp_path,mode):
    from test_public_behavior_families import bcd,bcd_dut,evaluate_actual
    source=bcd_dut(3)
    import re
    expression=re.search(r'assign enables=(.*?);',source)[1]
    if mode=='permuted':
        a,b=expression[1:-1].split(', ');source=source.replace(expression,'{'+b+', '+a+'}')
    if mode=='registered':
        source=source.replace('output [1:0] enables','output reg [1:0] enables')
        source=source.replace('assign enables='+expression+';',
            "always @(posedge clk) if(reset) enables<=0; else enables<="+expression+';')
    evaluation=evaluate_actual(tmp_path,bcd(),source)
    assert evaluation['passed'] is (mode!='registered')
    if mode=='registered':
        assert any('decimal_enable' in d for d in evaluation['failure']['diagnostics'])


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_wrong_counter_enters_repair_and_fixed_suite_replays(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    prompt=counter_prompt(start=0,end=9,reset=0);task=PublicRTLTask('unseen',prompt)
    result=generate_public_self_test(task=task,client=None,model='unused',run_dir=tmp_path/'test',
        max_tokens=2048,timeout_seconds=0,seed=0)
    good="module TopModule(input clock,clear,output reg [9:0] value); always @(posedge clock) if(clear) value<=0; else value<=value==9?0:value+1; endmodule"
    rtl=tmp_path/'candidate.sv';rtl.write_text(good.replace('value<=0;','value<=9;'))
    requests=[]
    class Repair:
        def repair(self,request):
            requests.append(request)
            assert request.failure['rtl_repair_allowed']
            return good
    evaluation=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=Path(result.testbench_file),self_test_repair_eligible=True,require_behavioral_verification=True)
    assert requests and evaluation['passed'] and evaluation['best_round']==1


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_advisory_failure_uses_bound_review_without_blessing_whole_test(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    prompt=counter_prompt(start=0,end=9,reset=0);task=PublicRTLTask('unseen',prompt)
    contract=extract_design_contract(prompt);relation=literal_temporal_relation(prompt,contract)
    history=temporal_scenarios(relation,contract)
    directory=tmp_path/'test';directory.mkdir()
    tb=directory/'self_test.sv';tb.write_text(render_scenarios(history,contract))
    (directory/'scenarios.json').write_text(json.dumps(history))
    good="module TopModule(input clock,clear,output reg [9:0] value); always @(posedge clock) if(clear) value<=0; else value<=value==9?0:value+1; endmodule"
    rtl=tmp_path/'candidate.sv';rtl.write_text(good.replace('value<=0;','value<=9;'))
    calls=[]
    def generate(**kwargs):
        question=json.loads(kwargs['messages'][1]['content'].split('FRAMEWORK-BOUND INPUT HISTORY:\n')[1])
        calls.append(question)
        return GenerationResponse(json.dumps(dict(witness_id=question['witness_id'],status='determined',
            expected=0,spec_quote='should reset the counter to 0',unresolved=[],
            explanation='The active synchronous reset is sampled at an active edge.')),'local',0,'stop')
    class Repair:
        def repair(self,request):
            assert request.failure['rtl_repair_allowed']
            return good
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),self_testbench_file=tb,
        self_test_repair_eligible=False,require_behavioral_verification=True,
        counterexample_review_provider=lambda evidence,source,destination,timeout:review_counterexample(
            client=SimpleNamespace(generate=generate),model='local',task=task,evidence=evidence,
            test_source=source,run_dir=destination,timeout_seconds=timeout))
    assert len(calls)==2 and result['best_round']==1
    assert not result['passed']  # corroborating reset does not certify every model expectation
