"""Representation and evidence invariants, independent of benchmark answers."""
import copy
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpga_agent.candidate import CandidateLedger, evaluation_rank
from fpga_agent.compact_plan import format_only_failure
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.rtl_checks import PortContract
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.semantic_ir import validate_semantic_ir
from test_synthesis_scheduling import stages, TASK, TOOLS


def evaluation(static=True, compile='passed', elaborate='passed', suite='one'):
    return dict(passed=False,static_check={'passed':static},verification_key=suite,
        structural_key='same-public-interface-and-tools',stop_reason='behavior_unverified',
        verification={'highest_stage':'elaborate','stages':{
            'compile':{'status':compile},'elaborate':{'status':elaborate}}})


@pytest.mark.parametrize('old',[
    evaluation(elaborate='failed'),evaluation(compile='failed',elaborate='not_run'),
    evaluation(static=False,compile='not_run',elaborate='not_run')])
@pytest.mark.parametrize('suite',['one','different-model-test'])
def test_structural_progress_survives_suite_change_and_ties(tmp_path,old,suite):
    ledger=CandidateLedger(tmp_path/'ledger');p=tmp_path/'candidate.sv'
    p.write_text('old');ledger.record(round_index=0,origin='initial',candidate_file=p,evaluation=old)
    p.write_text('new');new=evaluation(suite=suite)
    ledger.record(round_index=1,origin='repair',candidate_file=p,evaluation=new)
    assert ledger.best_round==1 and (ledger.run_dir/'best_candidate.sv').read_text()=='new'
    p.write_text('unproven alternative')
    ledger.record(round_index=2,origin='repair',candidate_file=p,evaluation=new)
    assert ledger.best_round==1
    assert evaluation_rank(new)>evaluation_rank(old)


def contracts(name='result',left=2,right=0):
    prompt=('Implement TopModule.\n - input clk\n - input command\n - output '+name+' (3 bits)\n'
        'A finite state machine uses the positive clock edge. The state changes with command.')
    d=extract_design_contract(prompt)
    d=replace(d,ports=tuple(replace(p,packed_range=f'[{left}:{right}]') if p.name==name else p for p in d.ports))
    s=replace(extract_semantic_contract(prompt,d),enabled=True,requires_history=False,
        requires_priority_resolution=False,priority_rules=(),semantic_inputs=('command',),semantic_outputs=(name,))
    return d,s


def ir(name='result',indices=(0,1,2)):
    return dict(version=1,states=[dict(id='idle',meaning='idle'),dict(id='busy',meaning='busy')],
        inputs=[dict(signal='clk',role='event',active_value=1),dict(signal='command',role='control',active_value=1)],
        priorities=[],transitions=[{'from':'*','when':[{'signal':'command','value':1}],'to':'busy','updates':[]}],
        outputs=[dict(signal=f'{name}[{i}]',kind='state_decode',latency_cycles=0,asserted_in=['busy']) for i in indices],
        reset=None,history=[])


@pytest.mark.parametrize('name,left,right',[('answer',2,0),('renamed',7,5),('ascending',-2,0)])
def test_bit_coverage_uses_actual_indices_and_clock_is_not_a_data_guard(name,left,right):
    d,s=contracts(name,left,right);value=ir(name,range(min(left,right),max(left,right)+1))
    value['inputs'].append(copy.deepcopy(value['inputs'][1]))
    result=validate_semantic_ir(json.dumps(value),d,s)
    assert result.accepted, result.to_dict()
    assert len(result.ir['inputs'])==2
    assert {r['from'] for r in result.ir['transitions']}=={'idle','busy'}
    assert value['transitions'][0]['from']=='*'


@pytest.mark.parametrize('defect',['missing','out_of_range','overlap','conflicting_input','invented_control'])
def test_normalization_preserves_real_contract_failures(defect):
    d,s=contracts();value=ir()
    if defect=='missing':value['outputs'].pop()
    if defect=='out_of_range':value['outputs'][0]['signal']='result[3]'
    if defect=='overlap':value['outputs'].append(copy.deepcopy(value['outputs'][0]))
    if defect=='conflicting_input':value['inputs'].append(dict(signal='command',role='data',active_value=None))
    if defect=='invented_control':value['inputs'].append(dict(signal='fiction',role='control',active_value=1))
    assert not validate_semantic_ir(json.dumps(value),d,s).accepted


def test_schema_only_recovery_does_not_hide_semantic_conflict():
    meta={'status':'semantic_card_rejected','initial':{'validation':{'issues':[{'code':'truncated_semantic_card'}]}},
        'retry':{'validation':{'issues':[{'code':'semantic_ir_missing_or_invalid_json'}]}}}
    assert format_only_failure(meta)
    meta['retry']['validation']['issues']=[{'code':'semantic_ir_reset_polarity'}]
    assert not format_only_failure(meta)


@pytest.mark.parametrize('left,right',[(2,0),(5,7),(-2,0)])
@pytest.mark.parametrize('defect',['none','partial','outside','overlap','dynamic','wrong_direction'])
def test_input_and_condition_selections_share_public_range_validation(left,right,defect):
    d,s=contracts()
    d=replace(d,ports=tuple(PortContract('input','request',3,f'[{left}:{right}]') if p.name=='command' else p for p in d.ports))
    s=replace(s,semantic_inputs=('request',))
    indices=list(range(min(left,right),max(left,right)+1))
    value=ir()
    value['inputs']=[value['inputs'][0]]+[dict(signal=f'request[{i}]',role='control',active_value=1) for i in indices]
    value['transitions'][0]['when']=[dict(signal=f'request[{i}]',value=1) for i in indices]
    if defect=='partial':value['inputs'].pop()
    if defect=='outside':value['transitions'][0]['when'][0]['signal']=f'request[{max(indices)+1}]'
    if defect=='overlap':value['inputs'].append(dict(signal='request',role='control',active_value=1))
    if defect=='dynamic':value['inputs'][1]['signal']='request[index]'
    if defect=='wrong_direction':value['inputs'][1]['signal']='result[0]'
    verdict=validate_semantic_ir(json.dumps(value),d,s)
    assert verdict.accepted==(defect=='none'),verdict.to_dict()


def test_static_failure_and_tool_success_have_same_configured_structure_scope(tmp_path,stages):
    from fpga_agent.evaluation import evaluate_public_candidate
    p=tmp_path/'candidate.sv'
    results=[]
    for index,source in enumerate((
        'module TopModule(input a,output y); assign y=a; assign y=~a; endmodule',
        'module TopModule(input a,output y); assign y=a; endmodule')):
        p.write_text(source)
        results.append(evaluate_public_candidate(task=TASK,candidate_file=p,run_dir=tmp_path/str(index),
            tools=TOOLS,defer_synthesis=True,lint_enabled=False,total_timeout=60))
    assert not results[0]['static_check']['passed'] and results[1]['static_check']['passed']
    assert results[0]['structural_key']==results[1]['structural_key']


@pytest.mark.parametrize('issue',['semantic_ir_missing_or_invalid_json','semantic_ir_reset_polarity',
    'semantic_ir_output_state','semantic_ir_transition_level','semantic_ir_unrequested_reset',
    'semantic_ir_transition_input'])
def test_state_card_failure_routes_by_cause_not_planner_encoding(tmp_path,monkeypatch,issue):
    import fpga_agent.agent as module
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.llm import GenerationResponse
    from fpga_agent.self_test import SelfTestGenerationResult
    from fpga_agent.verilog_eval import PublicRTLTask
    prompt='Implement TopModule.\n - input clk\n - input command\n - output result\nA finite state machine uses the positive edge of clk; result indicates its active state.'
    source='module TopModule(input clk,command,output result); assign result=command; endmodule'
    best=tmp_path/'best.sv';best.write_text(source);calls=[]
    meta={'status':'semantic_card_rejected','initial':{'validation':{'issues':[{'code':issue}]}}}
    monkeypatch.setattr(module,'_uses_compact_semantic_card',lambda **kw:True)
    monkeypatch.setattr(module,'_build_compact_semantic_card',lambda **kw:(None,None,meta,'semantic_card_rejected'))
    monkeypatch.setattr(module,'generate_public_self_test',lambda **kw:SelfTestGenerationResult(False,'unavailable',None))
    monkeypatch.setattr(module,'run_controller',lambda **kw:dict(passed=False,termination_reason='behavior_unverified',
        best_candidate_file=str(best),behavioral_verification='unverified'))
    def generate(**kw):calls.append(kw);return GenerationResponse(source,'local',0,'stop')
    result=module.run_agent(task=PublicRTLTask('new_task',prompt),run_dir=tmp_path/'run',tools=None,
        client=SimpleNamespace(generate=generate,timeout_seconds=355),
        generation_config=GenerationConfig('local',reasoning_mode='always',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert calls  # Both causes may try a fresh checklist, never accept the rejected card.
    assert len(calls) == 1  # Fresh RTL replaces another checklist/review call.
    assert 'SEMANTIC_IR_JSON' not in calls[0]['messages'][1]['content']
    assert result['final_rtl_file'] and not result['passed']
    assert result['initial_generation']['reasoning']['planning']['plan_accepted'] is False
