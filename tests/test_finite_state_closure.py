"""State-dependent events, retained-state metadata and bounded executable coverage."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.semantic_review import _card_input_cases, public_recovery_scope
from fpga_agent.state_relations import semantic_card_relation, compile_state_machine, state_machine_scenarios
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.test_scenarios import validate_scenarios
from fpga_agent.verilog_eval import PublicRTLTask


def fixture(names=('clear','alpha','beta','first','second'), global_toggle=False):
    reset,a,b,x,y=names
    rule=(f'In FIRST, {a}=1 selects SECOND and otherwise FIRST is retained. '
          f'In SECOND, {b}=1 selects FIRST and otherwise SECOND is retained. '
          if not global_toggle else
          f'In either state, either {a}=1 or {b}=1 switches to the other state; both zero hold. ')
    prompt=(f'module TopModule(input clk,{reset},{a},{b},output {x},{y});\n'
        f'This is a Moore state machine. {reset} is an active-high asynchronous reset selecting FIRST. '
        f'States update on the positive edge of clk. {x} is one only in FIRST; {y} is one only in SECOND. '+rule)
    rows=[]
    for state,event in [('FIRST',a),('SECOND',b)]:
        if global_toggle:
            for av in (0,1):
                for bv in (0,1):
                    rows.append({'from':state,'to':('SECOND' if state=='FIRST' else 'FIRST') if av or bv else state,
                                 'when':[{'signal':a,'value':av},{'signal':b,'value':bv}],'updates':[]})
        else:
            for v in (0,1):
                rows.append({'from':state,'to':('SECOND' if state=='FIRST' else 'FIRST') if v else state,
                             'when':[{'signal':event,'value':v}],'updates':[]})
    card={'version':1,'states':[{'id':s,'meaning':s} for s in ('FIRST','SECOND')],
          'inputs':[{'signal':n,'role':'event','active_value':1} for n in (a,b)],
          'transitions':rows,'priorities':[],
          'outputs':[{'signal':n,'kind':'state_decode','latency_cycles':0,'asserted_in':[s]}
                     for n,s in [(x,'FIRST'),(y,'SECOND')]],
          'history':[{'id':'retained_mode','captures':'current state','holds':'current state','restores':'current state'}],
          'reset':{'signal':reset,'active_value':1,'asynchronous':True,'state':'FIRST'}}
    return prompt,card


@pytest.mark.parametrize('names',[('clear','alpha','beta','first','second'),('rst','push','pull','leftward','rightward')])
@pytest.mark.parametrize('global_toggle',[False,True])
def test_retained_state_metadata_does_not_disable_finite_case_review(names,global_toggle):
    prompt,card=fixture(names,global_toggle)
    cases=_card_input_cases(card)
    assert len(cases)==8 and all(len(c['planned_targets'])==1 for c in cases)
    without=copy.deepcopy(card);without['history']=[]
    assert cases==_card_input_cases(without)
    # The same words/ports may specify a genuinely global toggle instead.
    opposite=next(c for c in cases if c['source']=='FIRST'
                  and c['inputs'][names[1]]==0 and c['inputs'][names[2]]==1)
    assert opposite['planned_targets']==['SECOND' if global_toggle else 'FIRST']


@pytest.mark.parametrize('change',['guard','updates','datapath','symbol','private_condition'])
def test_real_auxiliary_history_is_not_silently_projected(change):
    _,card=fixture()
    if change=='guard':card['transitions'][0]['guard']={'ref':'retained_mode'}
    if change=='updates':card['transitions'][0]['updates']=['increment payload']
    if change=='datapath':card['outputs'][0]['kind']='datapath'
    if change=='symbol':card['symbols']=[{'id':'payload','width':3}]
    if change=='private_condition':card['transitions'][0]['when']=[{'signal':'retained_mode','value':1}]
    assert not _card_input_cases(card)


def test_overlap_and_missing_cases_are_visible_not_completed_by_guessing():
    _,card=fixture();card['transitions'].pop()
    assert any(not c['planned_targets'] for c in _card_input_cases(card))
    card['transitions'].append({'from':'FIRST','to':'SECOND','when':[],'updates':[]})
    assert any(len(c['planned_targets'])>1 for c in _card_input_cases(card))


def test_binary_card_conditions_do_not_shrink_a_public_vector_domain():
    prompt,card=fixture()
    prompt=prompt.replace('input clk,clear,alpha,beta,output first,second',
                          'input clk,clear,beta,input [2:0] alpha,output first,second')
    assert not _card_input_cases(card,extract_design_contract(prompt))


@pytest.mark.parametrize('global_toggle',[False,True])
def test_accepted_card_uses_existing_advisory_executor_and_covers_all_eight_edges(tmp_path,global_toggle):
    prompt,card=fixture(global_toggle=global_toggle);contract=extract_design_contract(prompt)
    row=semantic_card_relation(card,contract,prompt)
    assert row['repair_authorized'] is False and row['semantic_correctness']=='not_proven'
    machine=compile_state_machine(row['signals'],row['parameters'],contract)
    history=state_machine_scenarios(machine,contract,row['quotes'])
    assert not validate_scenarios(history,contract,prompt)
    covered=set()
    for trace in history['traces']:
        state='FIRST'
        for step in trace['steps']:
            if step['inputs']['clear']:
                state='FIRST';assert step['expect']=={'first':1,'second':0}
            elif step['phase']=='edge':
                inputs={n:step['inputs'][n] for n in machine.inputs}
                covered.add((state,tuple(inputs.items())))
                state=machine.step(state,inputs)[0]
                assert step['expect']==machine.states[state]['outputs']
    assert len(covered)==8
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('no additional model call')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    assert result.accepted and not result.repair_eligible and result.source=='reading_relation_history'


def test_recovery_questions_contain_public_cases_not_rejected_destinations():
    prompt,_=fixture();scope=public_recovery_scope(prompt,extract_design_contract(prompt))
    assert len(scope['input_valuations'])==4
    assert not scope['rejected_plan_supplied'] and not scope['expected_targets_supplied']
    assert 'required_target' not in json.dumps(scope) and 'planned_targets' not in json.dumps(scope)


def test_card_adapter_abstains_for_guards_priority_or_reset_disagreement():
    prompt,card=fixture();contract=extract_design_contract(prompt)
    for change in ('guard','priority','reset'):
        other=copy.deepcopy(card)
        if change=='guard':other['outputs'][0]['guard']={'state':'FIRST'}
        if change=='priority':other['priorities']=[{'higher':'alpha'}]
        if change=='reset':other['reset']['active_value']=0
        with pytest.raises(ValueError):semantic_card_relation(other,contract,prompt)


@pytest.mark.parametrize('accepted',[False,True])
def test_actual_agent_only_bridges_accepted_cards_and_preserves_public_recovery_scope(tmp_path,monkeypatch,accepted):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.llm import GenerationResponse
    prompt,card=fixture();calls=[];tests=[]
    source=('module TopModule(input clk,clear,alpha,beta,output first,second); reg s; '
            'always @(posedge clk or posedge clear) if(clear) s<=0; else s<=s?~beta:alpha; '
            'assign first=~s; assign second=s; endmodule')
    best=tmp_path/'best.sv';best.write_text(source)
    def generate(**kw):calls.append(kw);return GenerationResponse(source,'local',0,'stop')
    def testgen(**kw):
        tests.append(kw)
        return SimpleNamespace(accepted=False,testbench_file=None,repair_eligible=False,
                               to_dict=lambda:dict(accepted=False,retryable=False,source='deterministic_only'))
    monkeypatch.setattr('fpga_agent.agent._uses_compact_semantic_card',lambda **kw:True)
    monkeypatch.setattr('fpga_agent.agent._build_compact_semantic_card',lambda **kw:(
        'accepted plan' if accepted else None,card if accepted else None,
        {'status':'semantic_card_accepted' if accepted else 'semantic_card_review_rejected'},None if accepted else 'semantic_card_review_rejected'))
    monkeypatch.setattr('fpga_agent.agent.generate_public_self_test',testgen)
    monkeypatch.setattr('fpga_agent.agent.run_controller',lambda **kw:dict(passed=False,
        termination_reason='behavior_unverified',best_candidate_file=str(best),behavioral_verification='unverified'))
    run=tmp_path/'run'
    run_agent(task=PublicRTLTask('unseen',prompt),run_dir=run,tools=None,
        client=SimpleNamespace(generate=generate),generation_config=GenerationConfig('local',
            read_routing='script',reasoning_mode='always',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=900),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==1 and len(tests)==1
    assert len(tests[0]['reading_relation_rows'])==int(accepted)
    if accepted:
        assert tests[0]['reading_relation_rows'][0]['repair_authorized'] is False
    else:
        scope=json.loads((run/'initial_generation/planning_recovery_scope.json').read_text())
        assert scope['input_valuations'] and not scope['expected_targets_supplied']
        assert 'UNRESOLVED PUBLIC OBLIGATIONS' in calls[0]['messages'][1]['content']


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('global_toggle',[False,True])
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_distinguishes_state_specific_and_global_events(tmp_path,global_toggle,wrong):
    from test_public_behavior_families import evaluate_actual
    import test_public_behavior_families as fixture_module
    from unittest.mock import patch
    prompt,card=fixture(global_toggle=global_toggle)
    row=semantic_card_relation(card,extract_design_contract(prompt),prompt)
    toggle=global_toggle ^ wrong
    expr='s ^ (alpha | beta)' if toggle else '(s ? ~beta : alpha)'
    source=('module TopModule(input clk,clear,alpha,beta,output first,second); reg s; '
            'always @(posedge clk or posedge clear) if(clear) s<=0; else s<='+expr+'; '
            'assign first=~s; assign second=s; endmodule')
    with patch.object(fixture_module,'generate_public_self_test',
                      lambda **kw:generate_public_self_test(**kw,reading_relation_rows=[row])):
        result=evaluate_actual(tmp_path,prompt,source)
    assert result['self_test']['status']==('advisory_failed' if wrong else 'passed'), result
    assert result['executed_public_points']['status']=='unavailable'
