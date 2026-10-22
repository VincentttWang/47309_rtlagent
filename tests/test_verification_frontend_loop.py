"""Public-only, renamed synthetic cases: scoped evidence and native parsing."""
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from fpga_agent.candidate import CandidateRecord, prefer_candidate
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.evaluation import evaluate_public_candidate
from fpga_agent.rtl_checks import check_candidate, extract_port_contract
from fpga_agent.rtl_frontend import analyze_interface, constant_expression
from fpga_agent.test_scenarios import normalize_scenarios, render_scenarios, validate_scenarios
from fpga_agent.verification_evidence import executed_points, retain_scenario_witnesses, scenario_observations
from fpga_agent.verilog_eval import PublicRTLTask
from test_synthesis_scheduling import stages


@pytest.mark.parametrize('width,left,right', [(1,0,0),(7,6,0),(5,3,7),(4,-1,-4)])
@pytest.mark.parametrize('names', [('sample','result'),('left_word','right_word')])
def test_native_interface_preserves_parameter_types_indices_and_nonansi(width,left,right,names):
    a,y=names
    source=(f'module TopModule #(parameter L={left}, R={right})({a},{y}); '
            f'input signed [L:R] {a}; output [{width-1}:0] {y}; assign {y}={a}; endmodule')
    facts=analyze_interface(source)
    assert facts['status']=='parsed',facts
    assert facts['ports'][0]==dict(name=a,direction='input',width=abs(left-right)+1,
                                  signed=True,packed_range=f'[{left}:{right}]')
    assert facts['ports'][1]['width']==width and not facts['behavioral_proof']


def test_parameterized_public_header_and_candidate_use_same_typed_interface():
    prompt='Use module TopModule #(parameter WIDTH=7)(input signed [WIDTH:1] sample, output [0:WIDTH-1] result);'
    ports=extract_port_contract(prompt)
    assert ports[0].width==7 and ports[0].packed_range=='[7:1]' and ports[0].signed
    good=prompt[4:]+' assign result=sample; endmodule'
    checked=check_candidate(good,prompt,'TopModule')
    assert checked.frontend['backend']=='pyslang'
    assert not any(i.code.startswith('port_') for i in checked.issues)
    bad=good.replace('[0:WIDTH-1]','[WIDTH-1:0]')
    assert any(i.code=='port_index_range_mismatch' for i in check_candidate(bad,prompt,'TopModule').issues)


@pytest.mark.parametrize('source',[
    'module TopModule(input a, output q); assign q=; endmodule',
    'module TopModule(input [3:0] a [2], output q); assign q=0; endmodule',
    '`include "never_read_external_source.svh"\nmodule TopModule; endmodule',
    'module TopModule(input [MISSING:0] a, output q); assign q=a[0]; endmodule',
])
def test_native_unsupported_never_claims_facts_or_behavior(source):
    facts=analyze_interface(source)
    assert facts['status']!='parsed' and not facts['ports']


def test_native_cache_is_immutable_and_missing_dependency_abstains(monkeypatch):
    import builtins
    import fpga_agent.rtl_frontend as module
    source='module TopModule(input a,output q); assign q=a; endmodule'
    first=analyze_interface(source);first['ports'][0]['width']=900
    assert analyze_interface(source)['ports'][0]['width']==1
    original=builtins.__import__
    def blocked(name,*args,**kwargs):
        if name=='pyslang':raise ImportError('offline fixture')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',blocked)
    module._analyze.cache_clear()
    assert analyze_interface(source)['reason']=='pyslang_not_installed'
    module._analyze.cache_clear()


@pytest.mark.parametrize('expression,widths,values,expected',[
    ("(select < 8'd256) ? payload : 0",dict(select=8,payload=4),dict(select=1,payload=9),0),
    ("(count == 4'd9) ? 0 : count + 1'b1",dict(count=4),dict(count=9),0),
    ("count + 1'b1",dict(count=4),dict(count=15),0),
    ("(a == b) ? a : b",dict(a=7,b=7),dict(a=20,b=31),31),
])
def test_native_arithmetic_uses_sv_sized_constants_not_python(expression,widths,values,expected):
    assert constant_expression(expression,widths,values)[0]==expected


def test_native_assignment_context_extends_before_not_and_addition():
    from fpga_agent.review_evidence import assigned_value
    assert assigned_value('a + b',dict(a=4,b=4,q=8),dict(a=15,b=15),'q')==(30,8)
    assert assigned_value('~a',dict(a=4,q=8),dict(a=0),'q')==(255,8)
    assert assigned_value('a + b',dict(a=4,b=4,q=4),dict(a=15,b=15),'q')==(14,4)


@pytest.mark.parametrize('expression',["a; endmodule",'$random',"missing+1",'a/0','a(1)','`include x','{999999999{a}}'])
def test_native_arithmetic_rejects_code_unknowns_and_unbounded_values(expression):
    with pytest.raises(ValueError):constant_expression(expression,{'a':1},{'a':1})


def verification(tmp_path,text,status='failed'):
    path=tmp_path/'simulate.log';path.write_text(text)
    return {'stages':{'compile':{'status':'passed'},'elaborate':{'status':'passed'},
                     'simulate':{'status':status,'return_code':0,'log_file':str(path)}}}


@pytest.mark.parametrize('defect',['none','missing','duplicate','timeout','advisory','malformed'])
def test_only_complete_fixed_authoritative_point_records_are_comparable(tmp_path,defect):
    tb=tmp_path/'tb.sv';tb.write_text('fixed public check')
    text='PUBLIC_POINT table 0 1\nPUBLIC_POINT table 1 0\nPUBLIC_POINTS_DONE table 2\n'
    if defect=='missing':text=text.replace('PUBLIC_POINT table 1 0\n','')
    if defect=='duplicate':text+='PUBLIC_POINT table 0 1\n'
    if defect=='malformed':text=text.replace('table 1 0','table 1 x')
    result=executed_points(verification(tmp_path,text,'timeout' if defect=='timeout' else 'failed'),
        testbench=tb,candidate_sha256='candidate',authoritative=defect!='advisory')
    assert (result['status']=='complete')==(defect=='none')
    if defect=='none':
        assert len(result['passed'])==len(result['failed'])==1
        assert result['candidate_sha256']=='candidate' and result['whole_spec_coverage']=='not_proven'
    else:assert not result['passed'] and not result['failed']


def record(passed,failed):
    return CandidateRecord(0,'initial','source','hash',3,3,None,None,None,False,'simulate_failed',None,0,
        structural_key='common',verification_key='suite',structural_rank=3,
        witness_passed=tuple(passed),witness_failed=tuple(failed))


def test_candidate_selection_requires_monotonic_point_progress_not_lower_count():
    old=record(['sim:a'],['sim:b','sim:c','sim:d'])
    better=replace(record(['sim:a','sim:b'],['sim:c','sim:d']),mismatch_count=2,mismatch_total=4)
    assert prefer_candidate(better,old)==(True,'confirmed_public_witness_progress')
    regresses=record(['sim:b','sim:c','sim:d'],['sim:a'])
    assert not prefer_candidate(regresses,old)[0]
    assert not prefer_candidate(replace(regresses,passed=True),old)[0]
    assert not prefer_candidate(replace(better,passed=True,verification_key='other',witness_passed=(),witness_failed=()),old)[0]


PROMPT='Implement TopModule.\n - input source\n - output result\nThe output follows the input.'


def scenario_fixture(tmp_path):
    task=PublicRTLTask('unseen',PROMPT);contract=extract_design_contract(PROMPT)
    value=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='literal',
        spec_quote='The output follows the input.',steps=[
            dict(inputs={'source':0},expect={'result':0}),dict(inputs={'source':1},expect={'result':1})])])
    value,_=normalize_scenarios(value,contract)
    assert not validate_scenarios(value,contract,PROMPT)
    (tmp_path/'scenarios.json').write_text(json.dumps(value))
    tb=tmp_path/'self_test.sv';tb.write_text(render_scenarios(value,contract))
    return task,contract,value,tb


def test_framework_points_gain_authority_only_for_corroborated_executed_failure(tmp_path):
    task,contract,value,tb=scenario_fixture(tmp_path)
    observed=scenario_observations(verification(tmp_path,'SCENARIO_POINT 0 0 result 0\n'),testbench=tb,task=task)
    bank=set();evaluation={'scenario_observations':observed}
    assert not retain_scenario_witnesses(evaluation,bank)['failed']
    evaluation['counterexample_review']={'status':'rtl_defect','reviews':[{
        'failure_quote':'SELFTEST_FAIL trace=0 step=0 output=result expected=0 actual=1'}]*2}
    assert len(retain_scenario_witnesses(evaluation,bank)['failed'])==1
    observed['points']['0:0:result']=True
    evaluation.pop('counterexample_review')
    assert len(retain_scenario_witnesses(evaluation,bank)['passed'])==1
    assert len(bank)==1  # the other expectation has NOT gained authority
    tb.write_text(tb.read_text()+'\n// altered test\n')
    assert scenario_observations(verification(tmp_path,''),testbench=tb,task=task)['status']=='unavailable'


def test_literal_numeric_receipt_retains_only_bound_failure_and_replays_after_repair():
    bank=set()
    observed=dict(status='observed',test_sha256='suite',points={'0:1:index':False,'0:2:index':False})
    receipt=dict(test_sha256='suite',candidate_sha256='old',point='0:1:index',
                 expected=2,test_expected=2,actual=0)
    evaluation=dict(candidate_sha256='old',scenario_observations=observed,
        counterexample_review=dict(status='rtl_defect',reason='literal_numeric_witness',executed_witness=receipt))
    assert len(retain_scenario_witnesses(evaluation,bank)['failed'])==1
    assert bank=={('suite','0:1:index')}
    repaired=dict(status='observed',test_sha256='suite',points={'0:1:index':True,'0:2:index':False})
    assert len(retain_scenario_witnesses({'scenario_observations':repaired},bank)['passed'])==1
    receipt['candidate_sha256']='stale'
    assert not retain_scenario_witnesses(evaluation,set())['failed']
    receipt['candidate_sha256']='old';receipt['test_sha256']='other'
    assert not retain_scenario_witnesses(evaluation,set())['failed']


def test_advisory_pass_runs_candidate_review_once_not_test_regeneration(tmp_path,stages):
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from test_synthesis_scheduling import files,TASK,TOOLS
    rtl,tb=files(tmp_path);reviews=[]
    def review(*args):reviews.append(args);return {'status':'unknown','diagnostics':[]}
    result=run_controller(task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=120),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=tb,self_test_repair_eligible=False,require_behavioral_verification=True,
        candidate_review_provider=review,test_recovery_provider=lambda *args:pytest.fail('No recertification of valid advisory test'))
    assert len(reviews)==1 and not result['passed']
    assert Path(result['best_candidate_file']).read_text()==rtl.read_text()


def test_partial_trusted_pass_still_allows_independent_candidate_review(tmp_path,stages):
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from test_synthesis_scheduling import files,TASK,TOOLS
    rtl,tb=files(tmp_path);reviews=[]
    result=run_controller(task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=120),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=tb,self_test_repair_eligible=True,require_behavioral_verification=True,
        candidate_review_provider=lambda *args:(reviews.append(args) or {'status':'unknown','diagnostics':[]}))
    assert len(reviews)==1 and result['passed']  # checked cases only; no whole-spec claim


def test_controller_verdict_belongs_to_delivered_candidate_not_any_attempt(tmp_path):
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from test_synthesis_scheduling import files,TASK,TOOLS,GOOD,WRONG
    rtl,tb=files(tmp_path,WRONG)
    def evaluate(**kw):
        passed=kw['candidate_file'].read_text()==GOOD
        kw['run_dir'].mkdir(parents=True,exist_ok=True)
        (kw['run_dir']/'candidate.sv').write_bytes(kw['candidate_file'].read_bytes())
        return dict(feedback_scope='public_agent',repair_eligible=True,passed=passed,
            static_check={'passed':True,'issues':[]},structural_key='same_dut_config',
            verification_key='new_suite' if passed else 'retained_suite',
            behavioral_verification='public_self_test_passed' if passed else 'public_self_test_failed',
            stop_reason='all_passed' if passed else 'simulate_failed',
            failure=None if passed else dict(stage='simulate',category='functional_mismatch',
                rtl_repair_allowed=True,diagnostics=['A fixed public point failed']),
            executed_public_points={'passed':[], 'failed':[] if passed else ['sim:retained_suite:point']},
            verification={'stages':{s:{'status':'passed'} for s in ('compile','elaborate')}})
    class Repair:
        def repair(self,request):return GOOD
    result=run_controller(task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(max_rounds=2,total_timeout_seconds=60),
        knowledge_base=VivadoKnowledgeBase([]),evaluator=evaluate,repair_provider=Repair())
    assert result['best_round']==0 and not result['passed']
    assert result['termination_reason']=='retained_evidence_unresolved'
    assert Path(result['best_candidate_file']).read_text()==WRONG


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_vivado_complete_public_matrix_records_every_point(tmp_path,wrong):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.self_test import _karnaugh_map_testbench
    from test_public_relation_generalization import matrix_prompt
    prompt=matrix_prompt(names=('alpha','beta','gamma'))
    task=PublicRTLTask('unseen',prompt)
    source='module TopModule(input alpha,beta,gamma,output answer); assign answer=alpha^beta^gamma; endmodule'
    if wrong:source=source.replace('alpha^beta^gamma','alpha|beta|gamma')
    rtl=tmp_path/'dut.sv';rtl.write_text(source)
    tb=tmp_path/'tb.sv';tb.write_text(_karnaugh_map_testbench(extract_design_contract(prompt),prompt))
    result=evaluate_public_candidate(task=task,candidate_file=rtl,run_dir=tmp_path/'vivado',
        tools=resolve_vivado_tools(),self_testbench_file=tb,self_test_repair_eligible=True,
        defer_synthesis=True,lint_enabled=False,total_timeout=90)
    points=result['executed_public_points']
    assert points['status']=='complete',result
    assert len(points['passed'])+len(points['failed'])==8
    assert len(points['failed'])==(3 if wrong else 0)
    assert result['passed'] is not wrong


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit AMD integration')
def test_real_vivado_advisory_witness_repair_selects_new_candidate_without_whole_oracle_promotion(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    task,contract,value,tb=scenario_fixture(tmp_path)
    good='module TopModule(input source,output result); assign result=source; endmodule\n'
    rtl=tmp_path/'dut.sv';rtl.write_text(good.replace('=source;','=~source;'))
    class Repair:
        def repair(self,request):
            assert request.failure['rtl_repair_allowed']
            assert request.public_test_source is None
            return good
    def corroborate(evidence,test_source,run_dir,timeout):
        # Stub semantic adjudication only; AMD compiles and executes both actual
        # candidates, producing the concrete trace/step failure and replay.
        quote=next(s for s in evidence['failure']['diagnostics'] if 'SELFTEST_FAIL trace=' in s)
        return {'status':'rtl_defect','diagnostics':['Independent public expectation fixture'],
                'reviews':[{'failure_quote':quote},{'failure_quote':quote}]}
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=150),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=tb,self_test_repair_eligible=False,require_behavioral_verification=True,
        counterexample_review_provider=corroborate,
        candidate_review_provider=lambda *a:{'status':'unknown','diagnostics':[]},
        test_recovery_provider=lambda *a:pytest.fail('Do not regenerate valid advisory oracle'))
    assert result['best_round']==1,result
    assert not result['passed'] and result['termination_reason']=='behavior_unverified'
    assert Path(result['best_candidate_file']).read_text()==good
    metadata=json.loads((tmp_path/'controller/meta.json').read_text())
    assert metadata['records'][0]['witness_failed']
    assert metadata['records'][1]['witness_passed']
