"""Renamed public-only cases; no benchmark answers and no live model calls."""
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.candidate_review import validate_candidate_verdict, confirm_public_conflicts
from fpga_agent.counterexample_review import review_counterexample
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.evaluation import evaluate_public_candidate
from fpga_agent.llm import GenerationResponse
from fpga_agent.review_evidence import assigned_value
from fpga_agent.rtl_checks import check_candidate, extract_port_contract
from fpga_agent.rtl_frontend import analyze_interface
from fpga_agent.spec_conflicts import interface_conflicts
from fpga_agent.test_scenarios import independent_scenarios, normalize_scenarios, render_scenarios
from fpga_agent.verilog_eval import PublicRTLTask
from test_synthesis_scheduling import stages, TOOLS


def client_for(payload, calls=None):
    def generate(**kw):
        if calls is not None: calls.append(kw)
        return GenerationResponse(json.dumps(payload), 'local', 0, 'stop')
    return SimpleNamespace(generate=generate)


def test_shadowed_constants_are_not_flattened_into_false_witnesses():
    from fpga_agent.candidate_review import _assignment_point
    source=('module TopModule(input clk,output reg [3:0] result); localparam LIMIT=9; '
            'initial begin: local_scope localparam LIMIT=0; result=LIMIT; end endmodule')
    facts=analyze_interface(source)
    assert facts['status']=='parsed' and not facts['assignments'][0]['context_supported']
    with pytest.raises(ValueError):
        _assignment_point(source,'module TopModule(input clk,output [3:0] result);',
            'result','LIMIT',{})


def test_grounded_reset_point_uses_execution_instead_of_stacked_formula_confirmation(tmp_path):
    from fpga_agent.candidate_review import review_candidate
    quote='On each rising edge of clk reset sets result to zero; otherwise result holds.'
    prompt='module TopModule(input clk,reset,output reg [3:0] result); '+quote
    source=('module TopModule(input clk,reset,output reg [3:0] result); '
            'localparam LIMIT=9; always @(posedge clk) if(reset) result<=LIMIT; endmodule')
    issue=dict(destination='result',expression='LIMIT',required_expression="'0",
        rtl_quote='result<=LIMIT;',values={},actual=9,required=0,spec_quote=quote,
        explanation='Reset value is incorrect.')
    calls=[]
    result=review_candidate(client=client_for(dict(accepted=False,issues=[issue]),calls),
        model='local',task=PublicRTLTask('synthetic',prompt),source=source,plan=None,
        run_dir=tmp_path,timeout_seconds=20,seed=0,allow_scenario_execution=True)
    assert len(calls)==1 and result['status']=='executable_witness_pending',result
    assert not result['diagnostics']  # not yet permission to rewrite
    step=json.loads((tmp_path/'scenarios.json').read_text())['traces'][0]['steps'][0]
    assert step['inputs']=={'reset':1} and step['expect']=={'result':0} and step['cycles']==1


def test_review_can_supply_small_executable_witness_without_another_full_review(tmp_path):
    from fpga_agent.candidate_review import review_candidate
    prompt='module TopModule(input data,output result); Result equals data continuously.'
    quote='Result equals data continuously.'
    contract=extract_design_contract(prompt)
    scenarios,_=normalize_scenarios(dict(schema_version=1,supported=True,traces=[dict(steps=[
        dict(inputs={'data':1},expect={'result':1},spec_quote=quote)])]),contract)
    calls=[]
    result=review_candidate(client=client_for(dict(accepted=True,issues=[],scenarios=scenarios),calls),
        model='local',task=PublicRTLTask('synthetic',prompt),
        source='module TopModule(input data,output result); assign result=data; endmodule',
        plan=None,run_dir=tmp_path,timeout_seconds=20,seed=1)
    assert len(calls)==1 and result['status']=='no_conflict_reported'
    assert Path(result['proposed_testbench_file']).is_file()
    assert result['proposed_test_confidence']=='advisory_candidate_visible_not_oracle'
    assert json.loads((tmp_path/'scenarios.json').read_text())==scenarios


@pytest.mark.parametrize('width,limit,names', [(4,7,('count','LIMIT')), (7,99,('position','END_VALUE'))])
def test_constants_and_active_guard_bind_public_clocked_point(tmp_path,width,limit,names):
    state,const=names
    quote=f'On each rising clock edge, reset sets result to zero; otherwise result increments modulo {limit+1}.'
    prompt=f'module TopModule(input clk, reset, output [{width-1}:0] result);\n'+quote
    source=(f'module TopModule(input clk,reset,output [{width-1}:0] result); '
            f'localparam logic [{width-1}:0] BASE={limit-1}; localparam logic [{width-1}:0] {const}=BASE+1; '
            f'logic [{width-1}:0] {state}; assign result={state}; '
            f'always @(posedge clk) if(reset) {state}<={const}; else {state}<={state}+1\'b1; endmodule')
    facts=analyze_interface(source)
    assert facts['status']=='parsed',facts
    assert facts['constants'][const]['value']==limit
    assert assigned_value(const,facts['signal_widths'],{},state,source=source)==(limit,width)
    with pytest.raises(ValueError):
        assigned_value(const,facts['signal_widths'],{const:0},state,source=source)
    issue=dict(spec_quote=quote,rtl_quote=f'{state}<={const};',expression=const,
        destination=state,values={},actual=limit,required=0,required_expression="'0",
        explanation='The active reset assignment differs from the public reset value.')
    result=validate_candidate_verdict(json.dumps(dict(accepted=False,issues=[issue])),source,prompt)
    assert result['status']=='grounded_model_conflict',result
    evidence=result['evidence'][0]
    assert evidence['values']=={'reset':1}
    assert evidence['observable_question']==dict(destination='result',inputs={'reset':1},
        old_outputs={},phase='after_posedge_NBA_settled')
    calls=[]
    payload={'results':[dict(question_id='point_0',destination='result',specified=True,spec_quote=quote,value=0)]}
    confirmed=confirm_public_conflicts(client=client_for(payload,calls),model='local',
        task=PublicRTLTask('synthetic',prompt),source=source,result=result,timeout_seconds=10,
        seed=0,run_dir=tmp_path)
    assert confirmed['status']=='grounded_model_conflict'
    assert confirmed['evidence'][0]['confirmation_scope']=='concrete_observable_point'
    public_request=calls[0]['messages'][1]['content']
    assert const not in public_request and state not in public_request
    issue['values']={'reset':0}
    assert validate_candidate_verdict(json.dumps(dict(accepted=False,issues=[issue])),source,prompt)['status']=='unknown'


@pytest.mark.parametrize('null_kind',['null','duplicate','missing','bad_quote'])
def test_partial_assertions_preserve_original_and_all_clock_history(null_kind):
    quote='On each rising edge of clk reset clears result; otherwise result holds its value.'
    prompt='module TopModule(input clk, reset, output reg [3:0] result);\n'+quote
    contract=extract_design_contract(prompt)
    original,_=normalize_scenarios({'schema_version':1,'supported':True,'traces':[{'steps':[
        {'inputs':{'reset':0},'phase':'edge','cycles':3,'expect':{'result':9},'spec_quote':quote},
        {'inputs':{'reset':1},'phase':'edge','cycles':1,'expect':{'result':0},'spec_quote':quote},
        {'inputs':{'reset':0},'phase':'edge','cycles':4,'expect':{'result':0},'spec_quote':quote}]}]},contract)
    before=copy.deepcopy(original)
    rows=[dict(trace=0,step=i,output='result',value=0,spec_quote=quote) for i in range(3)]
    if null_kind=='null': rows[0]['value']=None
    if null_kind=='duplicate': rows.append(copy.deepcopy(rows[0]))
    if null_kind=='missing': rows.pop(0)
    if null_kind=='bad_quote': rows[0]['spec_quote']='Invented initialization'
    report={}
    selected=independent_scenarios({'answers':rows},original,contract,prompt,report=report)
    assert selected and original==before
    assert selected['traces'][0]['steps'][0]['expect']=={}
    assert len(selected['traces'][0]['steps'])==3
    for old,new in zip(original['traces'][0]['steps'],selected['traces'][0]['steps']):
        assert {k:v for k,v in old.items() if k not in ('expect','spec_quote')}=={
            k:v for k,v in new.items() if k not in ('expect','spec_quote')}
    assert len(report['retained'])==2 and len(report['unconfirmed'])==1
    pending=report['unconfirmed'][0]
    assert pending['original_value']==9 and pending['original_spec_quote']==quote
    assert not pending['rtl_repair_allowed'] and not pending['counts_as_verified']
    rendered=render_scenarios(selected,contract)
    assert 'SCENARIO_POINT 0 0' not in rendered and 'SCENARIO_POINT 0 1' in rendered
    assert '<3;' in rendered and '<4;' in rendered


def test_observed_unknown_is_not_an_unknown_public_expectation(tmp_path):
    quote='Before the first clock edge result is initialized to zero.'
    task=PublicRTLTask('synthetic','module TopModule(input clk, output reg result);\n'+quote)
    test='initial begin #1; /* check result before any edge */ $display("SELFTEST_FAIL expected=0 actual=%h", result); end'
    diagnostic='SELFTEST_FAIL expected=0 actual=x'
    payload=dict(verdict='rtl_defect',spec_quote=quote,test_quote='check result before any edge',
        failure_quote=diagnostic,stimulus='No clock edge has occurred.',check_phase='check result before any edge',
        expected='0',test_expected='0',actual='x',assumptions=[],explanation='Explicit public initialization missing.')
    evidence=dict(test_sha256=hashlib.sha256(test.encode()).hexdigest(),
        failure=dict(category='functional_mismatch',diagnostics=[diagnostic]))
    result=review_counterexample(client=client_for(payload),model='local',task=task,evidence=evidence,
        test_source=test,run_dir=tmp_path/'valid',timeout_seconds=10)
    assert result['status']=='rtl_defect',result
    payload['assumptions']=['Assume initialization despite no public requirement']
    result=review_counterexample(client=client_for(payload),model='local',task=task,evidence=evidence,
        test_source=test,run_dir=tmp_path/'invalid',timeout_seconds=10)
    assert result['status']=='unknown'


def conflict_fixture():
    quote='On each rising clock edge result stores the sampled data.'
    prompt='module TopModule(input clk, data, result);\n'+quote
    reading={'interface_conflicts':[dict(port='result',declared_direction='input',
        proposed_direction='output',behavior_quote=quote,explanation='Storage behavior describes an output.') ]}
    source='module TopModule(input clk,data,output reg result); always @(posedge clk) result<=data; endmodule'
    return prompt,reading,source


def test_invalid_confirmation_row_does_not_discard_other_distinguishing_point(tmp_path):
    quote='Both result and status equal data continuously.'
    prompt='module TopModule(input data,output result,status); '+quote
    source='module TopModule(input data,output result,status); assign result=~data; assign status=~data; endmodule'
    issues=[dict(destination=name,expression='~data',required_expression='data',
        spec_quote=quote,rtl_quote=f'assign {name}=~data;',values={'data':0},actual=1,
        required=0,explanation='The output is inverted.') for name in ('result','status')]
    result=validate_candidate_verdict(json.dumps(dict(accepted=False,issues=issues)),source,prompt)
    assert all(e['grounded'] for e in result['evidence'])
    payload={'results':[dict(question_id=f'point_{i}',destination=name,specified=True,
        spec_quote=quote,value='not a number' if i==0 else 0) for i,name in enumerate(('result','status'))]}
    result=confirm_public_conflicts(client=client_for(payload),model='local',task=PublicRTLTask('synthetic',prompt),
        source=source,result=result,timeout_seconds=10,seed=0,run_dir=tmp_path)
    assert result['status']=='grounded_model_conflict'
    assert [e['destination'] for e in result['evidence']]==['status']


def test_interface_conflict_does_not_rewrite_public_contract_or_authorize_behavior_deletion(tmp_path,stages):
    prompt,reading,source=conflict_fixture()
    ports=extract_port_contract(prompt)
    conflicts=interface_conflicts(reading,prompt,ports)
    assert conflicts and not conflicts[0]['direction_change_authorized']
    assert not check_candidate(source,prompt,'TopModule').passed
    checked=check_candidate(source,prompt,'TopModule',public_interface_conflicts=conflicts)
    assert checked.passed and checked.specification_conflicts
    rtl=tmp_path/'dut.sv';rtl.write_text(source)
    result=evaluate_public_candidate(task=PublicRTLTask('synthetic',prompt),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=TOOLS,defer_synthesis=True,lint_enabled=False,
        public_interface_conflicts=conflicts,total_timeout=30)
    assert not result['passed'] and result['stop_reason']=='specification_conflict'
    assert not result['failure']['rtl_repair_allowed']
    assert rtl.read_text()==source and ports[-1].direction=='input'
    reading['interface_conflicts'][0]['behavior_quote']='No such public requirement'
    assert not interface_conflicts(reading,prompt,ports)


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit AMD integration')
def test_real_amd_review_proposed_initialization_witness_repair(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    quote='Before the first clock edge result is initialized to zero. On each rising edge of clk result stores data.'
    prompt='module TopModule(input clk, data, output reg result);\n'+quote
    task=PublicRTLTask('synthetic',prompt);contract=extract_design_contract(prompt)
    value,_=normalize_scenarios({'schema_version':1,'supported':True,'traces':[{'steps':[
        {'inputs':{'data':1},'phase':'settled','expect':{'result':0},'spec_quote':quote}]}]},contract)
    proposed=tmp_path/'review';proposed.mkdir()
    (proposed/'scenarios.json').write_text(json.dumps(value))
    tb=proposed/'self_test.sv';tb.write_text(render_scenarios(value,contract))
    bad='module TopModule(input clk,data,output reg result); always @(posedge clk) result<=data; endmodule\n'
    good=bad.replace('always @','initial result=0; always @')
    rtl=tmp_path/'dut.sv';rtl.write_text(bad)
    repairs=[];reviews=[]
    class Repair:
        def repair(self,request):
            repairs.append(request)
            assert request.failure['rtl_repair_allowed'] and request.public_test_source is None
            return good
    def propose(*args):
        return {'status':'no_conflict_reported','diagnostics':[],
            'proposed_testbench_file':str(tb),'proposed_test_confidence':'advisory_candidate_visible_not_oracle'}
    def corroborate(evidence,test_source,run_dir,timeout):
        reviews.append(evidence)
        diagnostic=next(d for d in evidence['failure']['diagnostics'] if 'SELFTEST_FAIL trace=' in d)
        payload=dict(verdict='rtl_defect',spec_quote=quote,test_quote='if (result !== 1\'d0) begin',
            failure_quote=diagnostic,stimulus='data=1 before the first clock edge',
            check_phase='if (result !== 1\'d0) begin',expected='0',test_expected='0',actual='x',
            assumptions=[],explanation='Publicly specified initialization is absent.')
        return review_counterexample(client=client_for(payload),model='local',task=task,evidence=evidence,
            test_source=test_source,run_dir=run_dir,timeout_seconds=timeout)
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=150),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        candidate_review_provider=propose,counterexample_review_provider=corroborate,
        require_behavioral_verification=True)
    assert len(repairs)==1 and len(reviews)==1,result
    assert result['best_round']==1 and Path(result['best_candidate_file']).read_text()==good
    assert not result['passed']  # one initialized bit is not whole-spec verification


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit AMD integration')
def test_real_amd_constant_reset_review_executes_and_preserves_repair_progress(tmp_path):
    from fpga_agent.candidate_review import review_candidate
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    quote='On each rising edge of clk reset sets result to zero; otherwise result holds.'
    prompt='module TopModule(input clk,reset,output reg [3:0] result); '+quote
    task=PublicRTLTask('synthetic',prompt)
    bad=('module TopModule(input clk,reset,output reg [3:0] result); localparam LIMIT=9; '
         'always @(posedge clk) if(reset) result<=LIMIT; endmodule\n')
    good=bad.replace('result<=LIMIT','result<=0')
    rtl=tmp_path/'dut.sv';rtl.write_text(bad)
    issue=dict(destination='result',expression='LIMIT',required_expression="'0",
        rtl_quote='result<=LIMIT;',values={},actual=9,required=0,spec_quote=quote,
        explanation='Reset value differs from the public requirement.')
    calls=[];repairs=[]
    def propose(source,plan,run_dir,timeout):
        payload=dict(accepted=False,issues=[issue]) if source==bad else dict(accepted=True,issues=[])
        return review_candidate(client=client_for(payload,calls),model='local',task=task,
            source=source,plan=plan,run_dir=run_dir,timeout_seconds=timeout,seed=0,
            allow_scenario_execution=True)
    class Repair:
        def repair(self,request):
            repairs.append(request)
            assert request.failure['rtl_repair_allowed']
            return good
    def corroborate(evidence,test_source,run_dir,timeout):
        diagnostic=next(d for d in evidence['failure']['diagnostics'] if 'SELFTEST_FAIL trace=' in d)
        payload=dict(verdict='rtl_defect',spec_quote=quote,test_quote="if (result !== 4'd0) begin",
            failure_quote=diagnostic,stimulus='reset=1 at the rising edge of clk',
            check_phase="if (result !== 4'd0) begin",expected='0',test_expected='0',actual='9',
            assumptions=[],explanation='Reset loads nine instead of zero.')
        return review_counterexample(client=client_for(payload),model='local',task=task,evidence=evidence,
            test_source=test_source,run_dir=run_dir,timeout_seconds=timeout)
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=150),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        candidate_review_provider=propose,counterexample_review_provider=corroborate,
        require_behavioral_verification=True)
    assert len(repairs)==1 and result['best_round']==1,result
    assert Path(result['best_candidate_file']).read_text()==good
    meta=json.loads((tmp_path/'controller/meta.json').read_text())
    assert meta['records'][0]['witness_failed'] and meta['records'][1]['witness_passed']
    assert not result['passed']
