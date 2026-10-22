import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.counterexample_review import review_counterexample
from fpga_agent.controller import ControllerConfig, run_controller
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.llm import GenerationResponse
from fpga_agent.verilog_eval import PublicRTLTask
from test_synthesis_scheduling import stages, files, TASK, TOOLS, GOOD, WRONG
from fpga_agent.evaluation import evaluate_public_candidate


PROMPT = 'Implement y equal to a after each rising clock edge.'
TEST = 'module fpga_agent_selftest; /* drive a=1; tick; check y==1; */ endmodule'
DIAGNOSTIC = 'SELFTEST_FAIL expected=1 actual=0'


def verdict():
    return dict(verdict='rtl_defect', spec_quote='y equal to a after each rising clock edge',
        test_quote='drive a=1; tick; check y==1;', failure_quote=DIAGNOSTIC,
        stimulus='drive a=1 before rising edge', check_phase='tick; check y==1;',
        expected='1', test_expected='1', actual='0', assumptions=[], explanation='Wrong sampled output.')


def evidence():
    return dict(test_sha256=hashlib.sha256(TEST.encode()).hexdigest(),
                failure=dict(category='functional_mismatch', diagnostics=[DIAGNOSTIC]))


@pytest.mark.parametrize('defect',['none','assumption','quote','phase_disagreement','truncated','stale','unknown_value'])
def test_independent_review_requires_bound_executed_witness(tmp_path,defect):
    first=verdict(); second=copy.deepcopy(first); e=evidence()
    if defect=='assumption': second['assumptions']=['Assume initial register is zero']
    if defect=='quote': second['spec_quote']='Invented reset is required'
    if defect=='phase_disagreement': second['expected']='0'
    if defect=='stale': e['test_sha256']='old'
    if defect=='unknown_value': first['actual']=second['actual']='X'
    responses=iter([first,second]); calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(next(responses)),'local',0,'length' if defect=='truncated' else 'stop')
    result=review_counterexample(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen',PROMPT),evidence=e,test_source=TEST,run_dir=tmp_path,
        timeout_seconds=60,seed=3)
    assert result['status']==('rtl_defect' if defect=='none' else 'unknown')
    assert sum(c['timeout_seconds'] for c in calls)<=90  # sequential shared wall deadline
    assert all('ACTUAL RTL' not in c['messages'][1]['content'] for c in calls)
    if len(calls)==2:
        assert calls[0]['messages']==calls[1]['messages']  # no previous conclusion supplied
        assert calls[0]['seed']!=calls[1]['seed']


def test_advisory_simulation_preserves_evidence_without_authorizing_rtl_repair(tmp_path,stages):
    rtl,tb=files(tmp_path,WRONG)
    result=evaluate_public_candidate(task=TASK,candidate_file=rtl,run_dir=tmp_path/'eval',
        tools=TOOLS,self_testbench_file=tb,self_test_repair_eligible=False,defer_synthesis=True,
        lint_enabled=False,total_timeout=120)
    assert result['advisory_counterexample']['failure']['category']=='functional_mismatch'
    assert result['tool_diagnosis']['rtl_repair_allowed'] is False
    assert result['self_test']['status']=='advisory_failed'
    assert result['validation_scope']=='failed_public_checks'


@pytest.mark.parametrize('status',['rtl_defect','test_defect','unknown'])
def test_corroborated_failure_routes_repair_but_unknown_does_not(tmp_path,stages,status):
    rtl,tb=files(tmp_path,WRONG); requests=[]; recoveries=[]
    class Repair:
        def repair(self,request):
            requests.append(request); return GOOD
    def review(*args):
        return {'status':status,'diagnostics':['A concrete public sampled-value conflict']}
    def recover(*args):
        recoveries.append(args); return None
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(max_rounds=2,total_timeout_seconds=100),
        knowledge_base=VivadoKnowledgeBase([]),self_testbench_file=tb,
        self_test_repair_eligible=False,require_behavioral_verification=True,
        repair_provider=Repair(),counterexample_review_provider=review,test_recovery_provider=recover)
    if status=='rtl_defect':
        assert len(requests)==1 and not result['passed']
        assert result['termination_reason']=='behavior_unverified'  # partial witness is not whole-test authority
        assert requests[0].failure['category']=='functional_mismatch'
        assert requests[0].public_test_source is None  # no blanket test authority
        assert not recoveries
    else:
        assert not requests and not result['passed'] and recoveries


def test_test_compiler_feedback_is_refreshed_after_each_recovery(tmp_path):
    rtl,tb=files(tmp_path); calls=[]; feedback=[]; evaluations=[0]
    def evaluator(**kw):
        evaluations[0]+=1
        kw['run_dir'].mkdir(parents=True,exist_ok=True)
        (kw['run_dir']/'candidate.sv').write_text(GOOD)
        passed=evaluations[0]==3
        return dict(task_id='unseen',feedback_scope='public_agent',repair_eligible=True,
            candidate_sha256=hashlib.sha256(GOOD.encode()).hexdigest(),static_check={'passed':True,'issues':[]},
            passed=True,stop_reason='all_passed',validation_scope='public_self_test' if passed else 'structural_only',
            behavioral_verification='public_self_test_passed' if passed else 'unverified',failure=None,
            self_test={'status':'passed' if passed else 'invalid_discarded'},
            tool_diagnosis={'diagnostics':[f'TEST compiler error {evaluations[0]}']},
            verification={'highest_stage':'elaborate','stages':{},'passed':True})
    def recovery(*args): calls.append(args); return tb,False
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=100),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),self_testbench_file=tb,
        require_behavioral_verification=True,test_recovery_provider=recovery,
        test_feedback_provider=lambda ev:feedback.append(ev['tool_diagnosis']['diagnostics']))
    assert result['passed'] and len(calls)==2
    assert feedback==[['TEST compiler error 1'],['TEST compiler error 2']]


@pytest.mark.parametrize('retryable,source,expected',[
    (False,'deterministic_only',1), (False,'public_interface_guard',1),
    (True,'deterministic_only',2), (False,'llm_public_prompt',2)])
def test_permanent_capability_gap_does_not_repeat_identical_recovery(tmp_path,stages,retryable,source,expected):
    rtl,tb=files(tmp_path,GOOD);calls=[]
    def recover(directory,budget):
        calls.append(directory);directory.mkdir(parents=True,exist_ok=True)
        (directory/'result.json').write_text(json.dumps(dict(accepted=False,retryable=retryable,
            source=source,reason='no applicable public check')))
        return None
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=100),
        knowledge_base=VivadoKnowledgeBase([]),require_behavioral_verification=True,
        test_recovery_provider=recover)
    assert len(calls)==expected
    assert result['behavioral_verification']=='unverified'
    assert result['termination_reason']=='behavior_unverified'


def test_passing_model_test_does_not_add_witness_review(tmp_path,stages):
    rtl,tb=files(tmp_path,GOOD)
    def unexpected(*args):
        pytest.fail('Passing test must not enter failed-witness review')
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=100),
        knowledge_base=VivadoKnowledgeBase([]),self_testbench_file=tb,
        require_behavioral_verification=True,counterexample_review_provider=unexpected)
    assert not result['passed'] and result['termination_reason']=='behavior_unverified'


@pytest.mark.parametrize('status',['test_defect','unknown'])
def test_unavailable_test_cannot_regenerate_rtl_even_with_spare_budget(tmp_path,stages,status):
    rtl,tb=files(tmp_path,WRONG)
    class Repair:
        def repair(self,request):
            pytest.fail('Unavailable test must never request a replacement design')
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(max_rounds=4,total_timeout_seconds=900),
        knowledge_base=VivadoKnowledgeBase([]),self_testbench_file=tb,
        self_test_repair_eligible=False,require_behavioral_verification=True,
        repair_provider=Repair(),counterexample_review_provider=lambda *a:{'status':status},
        test_recovery_provider=lambda *a:None)
    # The mocked public simulator returns a failure. A rejected/unknown oracle
    # cannot make that evidence authoritative, and spare time changes nothing.
    assert not result['passed']
    assert result['termination_reason']=='behavior_unverified'
    assert Path(result['best_candidate_file']).read_text()==WRONG


def test_equal_candidate_evidence_does_not_prefer_recency():
    from dataclasses import replace
    from fpga_agent.candidate import CandidateRecord,prefer_candidate
    old=CandidateRecord(0,'initial','old','a',3,3.0,None,None,None,False,'behavior_unverified',None,1,
                        verification_key='same')
    new=replace(old,round_index=1,candidate_file='new',sha256='b')
    assert prefer_candidate(new,old)==(False,'same_suite_equal_preserve_incumbent')
    old=replace(old,mismatch_count=3,mismatch_total=20)
    new=replace(new,mismatch_count=3,mismatch_total=20)
    assert not prefer_candidate(new,old)[0]
    assert prefer_candidate(replace(new,mismatch_count=2),old)[0]


def test_correct_initial_design_survives_unavailable_test(tmp_path,stages):
    rtl,_=files(tmp_path,GOOD)
    class Repair:
        def repair(self,request):
            pytest.fail('No functional evidence justifies design regeneration')
    result=run_controller(allow_advisory_repair=True,task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(max_rounds=4,total_timeout_seconds=900),
        knowledge_base=VivadoKnowledgeBase([]),require_behavioral_verification=True,
        repair_provider=Repair(),test_recovery_provider=lambda *a:None)
    assert not result['passed'] and result['termination_reason']=='behavior_unverified'
    assert Path(result['best_candidate_file']).read_text()==GOOD
