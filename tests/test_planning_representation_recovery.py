import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from fpga_agent.compact_plan import (build_compact_plan, format_only_failure,
    recover_behavior_checklist, validate_compact_plan)
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.read_router import route_public_reading
from fpga_agent.reasoning import decide_initial_reasoning
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.verilog_eval import PublicRTLTask


PROMPT = ('Implement TopModule.\n - input source\n - output result\n'
          'The output follows the input. No storage is required.')
CHECKLIST = ('INTERFACE: source is input, result is output, both one bit.\n'
    'UPDATES: no storage.\nOUTPUTS: result equals source continuously.\n'
    'CONTROLS: no clock or reset.\nSCENARIOS: source=1 gives result=1.\n'
    'UNCERTAINTIES: none.')


def card():
    return dict(schema_version=1,design_type='combinational',
        ports=[dict(name='source',direction='input',width=1),dict(name='result',direction='output',width=1)],
        clock_reset=dict(clock=None,edge=None,reset=None),registers=[],states=[],rules=[],
        outputs=[dict(name='result',width=1,expression='source',timing='combinational',latency_cycles=0)],
        boundary_checks=[],unresolved=[])


def review(accepted=True,valid=True):
    return SimpleNamespace(accepted=accepted,output_valid=valid,issues=[] if accepted else ['Concrete public conflict'],
        to_dict=lambda:dict(accepted=accepted,output_valid=valid))


@pytest.mark.parametrize('nested',[False,True])
def test_multiple_public_clauses_keep_one_output_without_extra_call(tmp_path,nested):
    rows=[dict(name='result',timing='current_inputs',quote='The output follows the input.',explanation='current mapping'),
          dict(name='result',timing='current_inputs',quote='No storage is required.',explanation='no sampled delay')]
    if nested:
        rows=[dict(name='result',behaviors=[{k:v for k,v in row.items() if k!='name'} for row in rows])]
    reading=dict(route='direct',behavior='combinational',outputs=rows,uncertainties=[],reason='simple mapping')
    calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(reading),'local',0,'stop')
    _,route,context=route_public_reading(prompt=PROMPT,contract=extract_design_contract(PROMPT),
        decision=decide_initial_reasoning(PROMPT,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    saved=json.loads((tmp_path/'reading.json').read_text())
    assert route=='direct' and len(calls)==1 and len(saved['reading']['outputs'])==1
    assert len(saved['reading']['outputs'][0]['behaviors'])==2
    assert 'The output follows the input.' in context and 'No storage is required.' in context


@pytest.mark.parametrize('bad',['quote','timing','missing_output'])
def test_grouping_does_not_hide_invalid_or_missing_behavior(tmp_path,bad):
    rows=[dict(name='result',timing='current_inputs',quote='The output follows the input.',explanation='mapping')]
    second=copy.deepcopy(rows[0])
    if bad=='quote':second['quote']='Invented requirement.'
    if bad=='timing':second['timing']='invented_phase'
    rows.append(second)
    if bad=='missing_output': rows=[]
    value=dict(route='direct',behavior='combinational',outputs=rows,uncertainties=[],reason='mapping')
    def generate(**kw):return GenerationResponse(json.dumps(value),'local',0,'stop')
    _,route,_=route_public_reading(prompt=PROMPT,contract=extract_design_contract(PROMPT),
        decision=decide_initial_reasoning(PROMPT,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert route=='script' and json.loads((tmp_path/'reading.json').read_text())['validation_errors']


def test_missing_scenario_gets_specific_feedback_and_a_real_model_patch(tmp_path,monkeypatch):
    contract=extract_design_contract(PROMPT); bad=card(); good=copy.deepcopy(bad)
    good['boundary_checks']=['source=1 gives result=1, continuously without a clock.']
    assert any('root.boundary_checks' in x for x in validate_compact_plan(json.dumps(bad),contract)[1])
    replies=iter([bad,good]);calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(next(replies)),'local',0,'stop')
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan',lambda **kw:review())
    plan,meta,failure=build_compact_plan(task=PublicRTLTask('unseen',PROMPT),contract=contract,
        semantic_contract=extract_semantic_contract(PROMPT,contract),public_context=PROMPT,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,
        timeout_seconds=120,planning_effort='low')
    assert plan and failure is None and len(calls)==2
    assert 'root.boundary_checks is empty' in calls[1]['messages'][1]['content']
    assert 'never be []' in calls[1]['messages'][1]['content']
    assert json.loads(plan)['boundary_checks']==good['boundary_checks']


def test_repeated_missing_field_switches_instead_of_third_identical_json(tmp_path):
    contract=extract_design_contract(PROMPT);calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(card()),'gpt-oss-20b',0,'stop')
    plan,meta,failure=build_compact_plan(task=PublicRTLTask('unseen',PROMPT),contract=contract,
        semantic_contract=extract_semantic_contract(PROMPT,contract),public_context=PROMPT,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('gpt-oss-20b'),run_dir=tmp_path,
        timeout_seconds=120,planning_effort='low')
    assert plan is None and failure=='compact_planning_failed' and len(calls)==2
    assert format_only_failure(meta)
    assert meta['attempts'][-1]['recovery_action']=='switch_representation_after_repeated_missing_fields'


@pytest.mark.parametrize('model',['gpt-oss-20b','qwen3-14b-awq','local'])
@pytest.mark.parametrize('status',['accepted','semantic_rejected','review_unavailable','incomplete','no_budget'])
def test_independent_checklist_is_reviewed_or_abstains(tmp_path,monkeypatch,status,model):
    calls=[];reviews=[];contract=extract_design_contract(PROMPT)
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(CHECKLIST if status!='incomplete' else 'INTERFACE: source,result', 'local',0,'stop')
    def check(**kw):reviews.append(kw);return review(status=='accepted',status!='review_unavailable')
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan',check)
    plan,meta=recover_behavior_checklist(task=PublicRTLTask('unseen',PROMPT),
        semantic_contract=extract_semantic_contract(PROMPT,contract),client=SimpleNamespace(generate=generate),
        config=GenerationConfig(model),run_dir=tmp_path,timeout_seconds=0 if status=='no_budget' else 60)
    assert bool(plan)==(status=='accepted')
    if calls:
        assert calls[0]['messages'][1]['content']=='ORIGINAL PUBLIC SPECIFICATION:\n'+PROMPT
        assert calls[0]['timeout_seconds']<=30
    assert bool(reviews)==(status in ('accepted','semantic_rejected','review_unavailable'))
    if status=='semantic_rejected':
        assert meta['confirmed_semantic_conflict']
        assert not format_only_failure({'attempts':[{'status':'schema_rejected','issues':['compact_plan_incomplete: missing']}],
                                        'checklist_recovery':meta})


@pytest.mark.parametrize('alternate',['accepted','unavailable','semantic_rejected'])
def test_actual_agent_recovers_incomplete_plan_without_accepting_it(tmp_path,alternate):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    # A different counter interface/range, not the observed dataset task.
    prompt=('Implement TopModule.\n - input clk\n - input reset\n - output value (5 bits)\n'
        'A counter increments on positive edge, wrapping at 23. Synchronous active high reset sets value to 0.')
    rtl='module TopModule(input clk,reset,output reg [4:0] value); always @(posedge clk) if(reset) value<=0; else if(value==23) value<=0; else value<=value+1; endmodule'
    best=tmp_path/'best.sv';best.write_text(rtl);tb=tmp_path/'tb.sv';tb.write_text('fixture')
    calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(rtl,'local',0,'stop')
    meta={'attempts':[{'status':'schema_rejected','issues':['compact_plan_incomplete: root.boundary_checks is empty']}]}
    altmeta={'status':alternate,'plan_accepted':alternate=='accepted','confirmed_semantic_conflict':alternate=='semantic_rejected'}
    with patch('fpga_agent.agent.build_compact_plan',return_value=(None,meta,'compact_planning_failed')), \
         patch('fpga_agent.agent.recover_behavior_checklist',return_value=(CHECKLIST if alternate=='accepted' else None,altmeta)) as alt, \
         patch('fpga_agent.agent.generate_public_self_test',return_value=SimpleNamespace(accepted=True,
               testbench_file=str(tb),repair_eligible=False,to_dict=lambda:{'accepted':True})), \
         patch('fpga_agent.agent.run_controller',return_value=dict(passed=True,termination_reason='passed',
               best_candidate_file=str(best),behavioral_verification='public_self_test_passed')) as controller:
        result=run_agent(task=PublicRTLTask('unseen',prompt),run_dir=tmp_path/'run',tools=None,
            client=SimpleNamespace(generate=generate),generation_config=GenerationConfig('local',read_routing='script',
                reasoning_mode='adaptive',self_test_enabled=True,planning_effort='high',planning_max_tokens=4096),
            controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert alt.called and alt.call_args.kwargs['timeout_seconds']<=60
    if alternate=='semantic_rejected':
        assert not calls and not controller.called and not result['passed']
    else:
        assert calls and controller.called and result['passed']
        assert controller.call_args.kwargs['require_behavioral_verification']
        planmeta=result['initial_generation']['reasoning']['planning']
        assert planmeta['plan_accepted']==(alternate=='accepted')
        assert 'compact_plan_incomplete' not in calls[-1]['messages'][1]['content']


def test_real_builder_to_checklist_to_rtl_path_does_not_return_empty(tmp_path,monkeypatch):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    rtl='module TopModule(input source,output result); assign result=source; endmodule'
    best=tmp_path/'best.sv';best.write_text(rtl);tb=tmp_path/'test.sv';tb.write_text('fixture')
    replies=iter([json.dumps(card()),json.dumps(card()),CHECKLIST,rtl]);calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(next(replies),'local',0,'stop')
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan',lambda **kw:review())
    with patch('fpga_agent.agent.generate_public_self_test',return_value=SimpleNamespace(accepted=True,
               testbench_file=str(tb),repair_eligible=False,to_dict=lambda:{'accepted':True})), \
         patch('fpga_agent.agent.run_controller',return_value=dict(passed=True,termination_reason='passed',
               best_candidate_file=str(best),behavioral_verification='public_self_test_passed')) as controller:
        result=run_agent(task=PublicRTLTask('unseen',PROMPT),run_dir=tmp_path/'run',tools=None,
            client=SimpleNamespace(generate=generate),generation_config=GenerationConfig('local',read_routing='script',
                reasoning_mode='always',self_test_enabled=True,planning_effort='low',planning_max_tokens=4096),
            controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==4 and result['final_rtl_file'] and controller.called
    assert calls[2]['messages'][1]['content']=='ORIGINAL PUBLIC SPECIFICATION:\n'+PROMPT
    assert 'CURRENT FINAL-CONTENT OBJECT' not in calls[2]['messages'][1]['content']
    assert result['initial_generation']['reasoning']['planning']['status']=='independent_checklist_accepted'
    assert controller.call_args.kwargs['require_behavioral_verification']
