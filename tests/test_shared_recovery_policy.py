import copy
import json
from types import SimpleNamespace

import pytest

from fpga_agent.compact_plan import build_compact_plan, plan_behavior_signature
from fpga_agent.controller import RepairRequest
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.plan_quality import PlanIssue, PlanQualityResult
from fpga_agent.repair import LLMRepairProvider, RepairModelConfig
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.semantic_review import SemanticReviewResult, review_semantic_plan, _review_single_batch
from fpga_agent.verilog_eval import PublicRTLTask


PROMPT='Implement TopModule.\n - input request\n - output response\nOutput response follows the current request.'


def card():
    c=extract_design_contract(PROMPT)
    return dict(schema_version=1, design_type='combinational',
        ports=[dict(name=p.name,direction=p.direction,width=p.width) for p in c.ports],
        clock_reset=dict(clock=None,edge=None,reset=None),registers=[],states=[],rules=[],
        outputs=[dict(name='response',width=1,expression='request',timing='combinational',latency_cycles=0)],
        boundary_checks=['Check both input values.'],unresolved=[])


def verdict(accepted):
    return SemanticReviewResult(accepted=accepted, issues=() if accepted else ('Public output relation is contradicted.',),
                                rule_checks=(),raw_response='',elapsed_seconds=0)


def test_behavior_signature_ignores_layout_but_preserves_all_equation_sources():
    first=card(); second=copy.deepcopy(first)
    second['boundary_checks']=['Check both\ninput values.']
    second['outputs'][0]['expression']='  request  '
    assert plan_behavior_signature(first)==plan_behavior_signature(second)
    second['outputs'][0]['expression']='~request'
    assert plan_behavior_signature(first)!=plan_behavior_signature(second)
    second=copy.deepcopy(first)
    second['boundary_checks']=['An auxiliary expression is defined here: next_value = request.']
    assert plan_behavior_signature(first)!=plan_behavior_signature(second)


@pytest.mark.parametrize('model',['gpt-oss-20b','qwen3-14b-awq','ds-r1-0528-qwen3-8b'])
@pytest.mark.parametrize('fixed',[False,True])
def test_repeated_rejected_behavior_gets_one_independent_rebuild(tmp_path,monkeypatch,model,fixed):
    first=card(); first['outputs'][0]['expression']='~request'
    repeated=copy.deepcopy(first); repeated['boundary_checks']=['Check both\ninput values.']
    final=card() if fixed else copy.deepcopy(repeated)
    responses=iter([first,repeated,final])
    calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(next(responses)),model,0,'stop')
    reviews=[]
    def review(**kw):
        reviews.append(kw)
        return verdict(json.loads(kw['plan'])['outputs'][0]['expression']=='request')
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan',review)
    c=extract_design_contract(PROMPT)
    plan,meta,failure=build_compact_plan(task=PublicRTLTask('unseen',PROMPT),contract=c,
        semantic_contract=extract_semantic_contract(PROMPT,c),public_context=PROMPT,
        client=SimpleNamespace(generate=generate,endpoint='http://127.0.0.1:8000/v1/chat/completions'),
        config=GenerationConfig(model,planning_max_tokens=4096),run_dir=tmp_path,
        timeout_seconds=300,planning_effort='high')
    assert len(calls)==3
    assert meta['attempts'][1]['status']=='repeated_semantic_rejection'
    assert 'INDEPENDENT PUBLIC-SPEC REBUILD' in calls[2]['messages'][1]['content']
    assert '~request' not in calls[2]['messages'][1]['content']
    if fixed:
        assert plan and failure is None and len(reviews)==2
    else:
        assert plan is None and failure=='compact_planning_failed' and len(reviews)==1
        assert meta['attempts'][-1]['recovery_action']=='stop_repeated_rejected_behavior'


@pytest.mark.parametrize('model',['gpt-oss-20b','qwen3-14b-awq','ds-r1-0528-qwen3-8b','local'])
def test_scoped_review_is_based_on_obligations_not_model(tmp_path,monkeypatch,model):
    import fpga_agent.semantic_review as module
    rules=tuple('Public obligation '+str(i) for i in range(7))
    monkeypatch.setattr(module,'public_condition_rules',lambda _:rules)
    clock=[0.0]; calls=[]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    def review(**kw):
        calls.append(kw)
        clock[0]+=kw['timeout_seconds']
        required=kw.get('required_rules',rules)
        return SemanticReviewResult(accepted=True,issues=(),rule_checks=tuple({'rule':r} for r in required),
            raw_response='',elapsed_seconds=0,attempts=({'status':'accepted'},))
    monkeypatch.setattr(module,'_review_single_batch',review)
    r=review_semantic_plan(client=None,model=model,public_prompt=PROMPT,
        semantic_contract=SimpleNamespace(priority_rules=()),plan='Complete plan',top_p=1,seed=0,timeout_seconds=60)
    assert r.accepted and len(calls)==3 and clock[0]<=60
    assert [len(c.get('required_rules',())) for c in calls]==[4,3,0]
    assert [r['rule'] for r in r.rule_checks]==list(rules)
    assert all(c['public_prompt']==PROMPT and c['plan']=='Complete plan' for c in calls)


@pytest.mark.parametrize('rules,budget',[(2,300),(7,10)])
def test_simple_or_time_limited_review_does_not_add_scopes(monkeypatch,rules,budget):
    import fpga_agent.semantic_review as module
    monkeypatch.setattr(module,'public_condition_rules',lambda _:tuple(str(i) for i in range(rules)))
    calls=[]
    monkeypatch.setattr(module,'_review_single_batch',lambda **kw:(calls.append(kw) or verdict(True)))
    assert review_semantic_plan(client=None,model='gpt-oss-20b',public_prompt=PROMPT,
        semantic_contract=SimpleNamespace(priority_rules=()),plan='Complete plan',top_p=1,seed=0,
        timeout_seconds=budget).accepted
    assert len(calls)==1 and not calls[0].get('focus_only')


@pytest.mark.parametrize('conflict',[False,True])
def test_scoped_review_retains_remaining_obligations_and_protocol_recovery(monkeypatch,conflict):
    import fpga_agent.semantic_review as module
    rules=tuple('If input '+str(i)+' is active, apply its public effect.' for i in range(5))
    monkeypatch.setattr(module,'public_condition_rules',lambda _:rules)
    empty_calls=[0]; calls=[]
    def generate(**kw):
        calls.append(kw)
        scope,_=json.JSONDecoder().raw_decode(kw['messages'][1]['content'].split('MANDATORY PUBLIC CONDITIONS JSON:\n')[1])
        value={'accepted':True,'issues':[], 'rule_checks':[
            {'rule_id':'R'+str(i+1),'consistent':True,'reason':'Public effect compared against the unchanged plan.'}
            for i in range(len(scope))]}
        if not scope:
            empty_calls[0]+=1
            if empty_calls[0]==1:
                value['rule_checks']=[{'rule_id':'R1','consistent':True,'reason':'Invalid copied ID'}]
            elif conflict:
                value.update(accepted=False,issues=['The plan adds an output clock delay not present in the public specification.'])
        return GenerationResponse(json.dumps(value),'gpt-oss-20b',0,'stop')
    r=review_semantic_plan(client=SimpleNamespace(generate=generate),model='gpt-oss-20b',
        public_prompt=PROMPT,semantic_contract=SimpleNamespace(priority_rules=(),enabled=False),
        plan='Complete unchanged plan',top_p=1,seed=0,timeout_seconds=120)
    assert r.accepted is not conflict and r.output_valid
    assert len(calls)==4 and empty_calls[0]==2
    assert 'remaining non-conditional obligations' in calls[2]['messages'][1]['content']
    assert all('Complete unchanged plan' in call['messages'][1]['content'] for call in calls)


def test_gpt_review_reserves_retry_and_increases_tokens_only_after_truncation(monkeypatch):
    calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse('' if len(calls)==1 else '{"accepted":true,"issues":[],"rule_checks":[]}',
            kw['model'],0,'length' if len(calls)==1 else 'stop',reasoning='analysis' if len(calls)==1 else None)
    r=_review_single_batch(client=SimpleNamespace(generate=generate),model='gpt-oss-20b',
        public_prompt=PROMPT,semantic_contract=SimpleNamespace(priority_rules=(),enabled=False),plan='Complete plan',
        top_p=1,seed=0,timeout_seconds=300,required_rules=())
    assert r.accepted and len(calls)==2
    assert calls[0]['timeout_seconds']<300
    assert [c['max_tokens'] for c in calls]==[2048,4096]
    assert all(c['reasoning_effort']=='low' for c in calls)


@pytest.mark.parametrize('model',['gpt-oss-20b','qwen3-14b-awq','ds-r1-0528-qwen3-8b','local'])
def test_repair_revision_shares_plan_budget_and_leaves_time_for_rtl(tmp_path,monkeypatch,model):
    import fpga_agent.repair as module
    import fpga_agent.llm as llm
    clock=[0.0]; calls=[]
    fake_time=SimpleNamespace(monotonic=lambda:clock[0])
    monkeypatch.setattr(module,'time',fake_time); monkeypatch.setattr(llm,'time',fake_time)
    rtl='module TopModule(input request,output response); assign response=request; endmodule'
    def generate(**kw):
        calls.append(kw)
        if len(calls)==1:
            clock[0]+=min(20,kw['timeout_seconds'])
            return GenerationResponse('A wrong proposed plan.',model,20,'stop')
        if len(calls)==2:
            # Simulate revision consuming all of its allotted stage remainder.
            clock[0]+=kw['timeout_seconds']
            return GenerationResponse('A corrected public plan.',model,kw['timeout_seconds'],'stop')
        return GenerationResponse(rtl,model,0,'stop')
    def quality(text,*args):
        return PlanQualityResult(issues=[PlanIssue('error','fixture','A concrete public mismatch')]
            if text.startswith('A wrong') else [])
    monkeypatch.setattr(module,'evaluate_plan',quality)
    monkeypatch.setattr(module,'find_priority_contradictions',lambda *a:())
    monkeypatch.setattr(module,'index_witness_conflicts',lambda *a:())
    provider=LLMRepairProvider(client=SimpleNamespace(generate=generate,timeout_seconds=300),
        config=RepairModelConfig(model,reasoning_mode='adaptive',planning_effort='high',
            planning_max_tokens=4096,planning_timeout_seconds=300),artifact_dir=tmp_path)
    request=RepairRequest(task=PublicRTLTask('unseen',PROMPT),round_index=1,candidate=rtl,
        failure={'category':'functional_mismatch','diagnostics':['public output disagrees']},
        static_issues=[],knowledge=[],force_reasoning=True,remaining_seconds=100)
    assert provider.repair(request)==rtl
    assert len(calls)==3
    assert calls[1]['timeout_seconds']<=40.01
    assert calls[2]['timeout_seconds']>=39.99
    assert clock[0]<=60.01  # At least 40 seconds remain for code + later validation.
