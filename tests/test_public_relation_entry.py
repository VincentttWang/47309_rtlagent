"""Behavior extraction is separate from execution and oracle authority."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_relations import (validate_relation, reading_relations,
    literal_temporal_relation,resolve_relations)
from fpga_agent.public_temporal import temporal_scenarios
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.test_scenarios import validate_scenarios,bound_scenarios
from fpga_agent.verilog_eval import PublicRTLTask


def sequence_prompt(pattern='101',timing='Mealy',names=('rst_n','payload','hit')):
    reset,sample,out=names
    return (f'Implement TopModule.\n - input clk\n - input {reset}\n - input {sample}\n - output {out}\n'
        f'The module should implement a {timing}-type finite state machine that recognizes the sequence "{pattern}" on input {sample}. '
        f'Output {out} is 1 on a match and 0 otherwise. Recognize overlapping sequences. '
        'Assume a negative edge triggered asynchronous reset. '
        'All sequential logic uses the positive edge of the clock.')


def window_prompt(length=3,count=2,names=('reset','launch','sample','pulse'),value=1):
    reset,start,sample,out=names
    return (f'Implement TopModule.\n - input clk\n - input {reset}\n - input {start}\n - input {sample}\n - output {out}\n'
        f'The module should begin in reset state WAIT. It moves to state RUN when {start} = 1. '
        f'It examines the value of the input {sample} in the next {length} clock cycles. '
        f'If {sample} = {value} in exactly {count} of these clock cycles, assert {out} in the following clock cycle, otherwise zero. '
        f'It continues checking the next groups. The {start} input is used only in state WAIT. '
        'The reset input is active high synchronous. All sequential logic uses the positive edge of the clock.')


def generate(prompt,directory,rows=None):
    return generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No new model invocation')),
        model='local',run_dir=directory,max_tokens=2048,timeout_seconds=0,seed=0,
        reading_relation_rows=rows)


@pytest.mark.parametrize('pattern',['00','01','101','110','1001','00110011'])
@pytest.mark.parametrize('timing',['Mealy','Moore'])
@pytest.mark.parametrize('names',[('rst_n','payload','hit'),('aresetn','bit_in','match_out')])
def test_sequence_relation_variants_use_the_same_driver(tmp_path,pattern,timing,names):
    prompt=sequence_prompt(pattern,timing,names);contract=extract_design_contract(prompt)
    relation=literal_temporal_relation(prompt,contract)
    assert relation and relation.parameters['pattern']==pattern
    assert relation.parameters['timing']==timing.lower()
    result=generate(prompt,tmp_path)
    assert result.accepted and result.repair_eligible
    value=bound_scenarios(Path(result.testbench_file),PublicRTLTask('unseen',prompt))
    assert value and not validate_scenarios(value,contract,prompt)
    # Independent oracle: a raw history string, not the prefix-state algorithm.
    for trace in value['traces']:
        history='';previous=False
        for step in trace['steps']:
            drive=step['inputs'];bit=drive[relation.signals['sample']]
            if drive[relation.signals['reset']]==0:
                history='';previous=False;continue
            if step['phase']=='edge':
                for _ in range(step['cycles']):
                    history+=str(bit);previous=history.endswith(pattern)
            expected=int((history+str(bit)).endswith(pattern)) if timing=='Mealy' else int(previous)
            if step['expect']:assert step['expect']=={names[2]:expected}


@pytest.mark.parametrize('length,count',[(2,0),(2,1),(3,2),(5,3),(8,8)])
@pytest.mark.parametrize('value',[0,1])
def test_window_relation_boundary_and_start_only_semantics(tmp_path,length,count,value):
    prompt=window_prompt(length,count,('rst','trigger','data_bit','answer'),value);contract=extract_design_contract(prompt)
    relation=literal_temporal_relation(prompt,contract)
    assert relation and relation.parameters['length']==length
    result=generate(prompt,tmp_path);assert result.accepted and result.repair_eligible
    scenarios=json.loads((tmp_path/'scenarios.json').read_text())
    for trace in scenarios['traces']:
        armed=False;pending=[];expected=0
        for step in trace['steps']:
            inputs=step['inputs']
            if step['phase']=='edge':
                for _ in range(step['cycles']):
                    if inputs['rst']:armed=False;pending=[];expected=0
                    elif not armed:armed=bool(inputs['trigger']);expected=0
                    else:
                        pending.append(inputs['data_bit'])
                        expected=int(sum(bit==value for bit in pending)==count) if len(pending)==length else 0
                        if len(pending)==length:pending=[]
            if step['expect']:assert step['expect']=={'answer':expected}


def paraphrased_relation():
    prompt=('Implement TopModule.\n - input clk\n - input reset\n - input kick\n - input bit_in\n - output flag\n'
        'Use a positive edge of the clock and an active high synchronous reset. '
        'After kick, process successive groups of four sampled bits without rearming. '
        'Report whether one and only one sampled bit was high; the result lasts until the next group starts advancing.')
    row={'kind':'window_count','signals':{'clock':'clk','reset':'reset','start':'kick','sample':'bit_in','output':'flag'},
         'parameters':{'length':4,'count':1,'value':1,'repeat':True,'start_once':True},
         'quotes':['After kick, process successive groups of four sampled bits without rearming.',
                   'Report whether one and only one sampled bit was high; the result lasts until the next group starts advancing.']}
    return prompt,row


def test_same_executor_accepts_reading_of_equivalent_prose_but_not_as_truth(tmp_path):
    prompt,row=paraphrased_relation();contract=extract_design_contract(prompt)
    assert literal_temporal_relation(prompt,contract) is None
    result=generate(prompt,tmp_path,[row])
    assert result.accepted and not result.repair_eligible
    assert result.source=='reading_relation_history'
    assert bound_scenarios(Path(result.testbench_file),PublicRTLTask('unseen',prompt))
    metadata=json.loads((tmp_path/'public_behavior_resolution.json').read_text())
    assert metadata['adds_model_calls'] is False


@pytest.mark.parametrize('defect',['quote','signal','direction','number','clock','source_claim'])
def test_optional_reading_relation_never_overrides_public_facts_or_grants_authority(tmp_path,defect):
    prompt,row=paraphrased_relation()
    if defect=='quote':row['quotes']=['Invented semantics.']
    if defect=='signal':row['signals']['sample']='private_register'
    if defect=='direction':row['signals']['output']='bit_in';row['signals']['sample']='flag'
    if defect=='number':row['parameters']['length']='4+0'
    if defect=='clock':row['signals']['clock']='kick';row['signals']['start']='clk'
    if defect=='source_claim':row['source']='literal_public_relation';row['repair_authorized']=True
    result=generate(prompt,tmp_path,[row])
    assert not result.repair_eligible
    if defect!='source_claim':assert not result.accepted
    else:assert result.accepted and result.source=='reading_relation_history'


def test_conflicting_readings_do_not_choose_the_newest_or_change_known_relation(tmp_path):
    prompt,row=paraphrased_relation();other=copy.deepcopy(row);other['parameters']['count']=2
    result=generate(prompt,tmp_path,[row,other])
    assert not result.accepted
    literal_prompt=window_prompt();contract=extract_design_contract(literal_prompt)
    literal=literal_temporal_relation(literal_prompt,contract)
    proposal=literal.to_dict();proposal['parameters']=dict(proposal['parameters'],count=1)
    _,selected,metadata=resolve_relations([proposal],literal_prompt,contract)
    assert selected.parameters['count']==2 and metadata['conflicts']


@pytest.mark.parametrize('phrase',['Recognize non-overlapping sequences.','Do not recognize overlapping sequences.'])
def test_negative_overlap_policy_is_not_turned_into_positive_by_a_keyword(phrase):
    prompt=sequence_prompt().replace('Recognize overlapping sequences.',phrase)
    relation=literal_temporal_relation(prompt,extract_design_contract(prompt))
    assert relation and relation.parameters['overlap'] is False
    contradictory=sequence_prompt()+' Non-overlapping sequences only.'
    assert literal_temporal_relation(contradictory,extract_design_contract(contradictory)) is None


@pytest.mark.parametrize('phrase',['sliding windows','overlapping windows'])
def test_unsupported_window_semantics_do_not_enter_the_repeating_window_executor(phrase):
    prompt=window_prompt()+' Use '+phrase+'.'
    assert literal_temporal_relation(prompt,extract_design_contract(prompt)) is None


def test_negated_detection_is_not_a_positive_detector():
    prompt=sequence_prompt().replace('recognizes the sequence','must not recognize the sequence')
    assert literal_temporal_relation(prompt,extract_design_contract(prompt)) is None


@pytest.mark.parametrize('active',[0,1])
@pytest.mark.parametrize('kind',['sequence','window'])
def test_explicit_output_values_are_executed_not_inferred_from_signal_name(tmp_path,active,kind):
    if kind=='sequence':
        prompt=sequence_prompt().replace('Output hit is 1 on a match and 0 otherwise.',
            f'Output hit is active-{"low" if active==0 else "high"}: it is {active} on a match and {1-active} otherwise.')
    else:
        prompt=window_prompt().replace('assert pulse in the following clock cycle, otherwise zero.',
            f'set pulse to {active} in the following clock cycle, otherwise {1-active}.')
    relation=literal_temporal_relation(prompt,extract_design_contract(prompt))
    assert relation.source=='literal_public_relation'
    assert relation.parameters['output_active_value']==active
    value=temporal_scenarios(relation,extract_design_contract(prompt))
    positive_prompt=sequence_prompt() if kind=='sequence' else window_prompt()
    positive=literal_temporal_relation(positive_prompt,extract_design_contract(positive_prompt))
    reference=temporal_scenarios(positive,extract_design_contract(positive_prompt))
    assert [[step['inputs'] for step in t['steps']] for t in value['traces']]==[
        [step['inputs'] for step in t['steps']] for t in reference['traces']]
    for trace,other in zip(value['traces'],reference['traces']):
        for step,old in zip(trace['steps'],other['steps']):
            assert step['expect']=={name:number if active else 1-number for name,number in old['expect'].items()}
    assert generate(prompt,tmp_path).repair_eligible


@pytest.mark.parametrize('clause',[
    'Output hit identifies a match.',
    'Output hit is 1 on a match and 0 otherwise, unless payload is low.',
    'Output hit is active-low: it is 1 on a match and 0 otherwise.',
    'Output hit is 1 on a match and 0 otherwise. Hold hit until reset.',
    'Output hit is 1 on a match and 1 otherwise.',
])
def test_incomplete_or_conflicting_output_semantics_cannot_authorize_repair(tmp_path,clause):
    prompt=sequence_prompt().replace('Output hit is 1 on a match and 0 otherwise.',clause)
    relation=literal_temporal_relation(prompt,extract_design_contract(prompt))
    assert relation and relation.source!='literal_public_relation'
    result=generate(prompt,tmp_path)
    assert result.accepted and not result.repair_eligible
    assert result.confidence=='per_assertion_authority'


def test_all_supported_sequence_patterns_keep_full_two_match_history_within_driver_bounds():
    import itertools
    for length in range(2,9):
        for bits in itertools.product('01',repeat=length):
            pattern=''.join(bits)
            for overlap in (True,False):
                prompt=sequence_prompt(pattern)
                if not overlap:prompt=prompt.replace('Recognize overlapping sequences.','Recognize non-overlapping sequences.')
                contract=extract_design_contract(prompt);relation=literal_temporal_relation(prompt,contract)
                suite=temporal_scenarios(relation,contract)
                assert not validate_scenarios(suite,contract,prompt),(pattern,overlap)
                trace=suite['traces'][0];history='';matches=0
                for step in trace['steps'][2:]:
                    if step['phase']=='edge':
                        history+=str(step['inputs']['payload'])
                        if history.endswith(pattern):
                            matches+=1
                            if not overlap:history=''
                assert matches>=2,(pattern,overlap)


def _extra_trusted_check(output='hit'):
    return ('module fpga_agent_selftest; logic '+output+'; initial begin '+output+'=0; #1; '
        'if ('+output+' !== 1\'b0) begin $display("SELFTEST_FAIL fixture"); end '
        '$display("PUBLIC_POINT fixture 0 1"); $display("PUBLIC_POINTS_DONE fixture 1"); '
        '$display("SELFTEST_PASS"); $finish; end endmodule', 'fixture_contract')


@pytest.fixture(autouse=True)
def audited_fixture_authority(monkeypatch):
    # These tests inject a synthetic trusted builder. Production unknown
    # builders deliberately fail closed; trust is part of this fixture only.
    import fpga_agent.oracle_authority as policy
    monkeypatch.setattr(policy, 'LITERAL_CHECKS', policy.LITERAL_CHECKS | {'fixture_contract'})


def test_existing_check_does_not_hide_trusted_temporal_history(tmp_path,monkeypatch):
    import fpga_agent.self_test as module
    monkeypatch.setattr(module,'_deterministic_public_tests',lambda *a,**k:([_extra_trusted_check()],[]))
    result=generate(sequence_prompt('00110011'),tmp_path)
    assert result.repair_eligible
    source=Path(result.testbench_file).read_text()
    assert 'RELATION_LOG 0 PUBLIC_POINT fixture' in source and 'RELATION_LOG 1 SCENARIO_POINT' in source
    assert 'RELATION_LOG 1 RELATION_DONE 1' in source
    inventory=json.loads((tmp_path/'coverage_inventory.json').read_text())
    assert set(inventory['selected_checks'])=={'fixture_contract','sequence_match_public_history'}


def test_advisory_history_does_not_downgrade_or_contaminate_trusted_check(tmp_path,monkeypatch):
    import fpga_agent.self_test as module
    monkeypatch.setattr(module,'_deterministic_public_tests',lambda *a,**k:([_extra_trusted_check()],[]))
    prompt=sequence_prompt().replace('Output hit is 1 on a match and 0 otherwise.','Output hit identifies a match.')
    result=generate(prompt,tmp_path)
    assert result.repair_eligible
    packet=json.loads((tmp_path/'relation_suite.json').read_text())
    assert len(packet['components'])==2
    assert any(a['repair_eligible'] for a in packet['components'][0]['assertions'])
    assert not any(a['repair_eligible'] for a in packet['components'][1]['assertions'])
    inventory=json.loads((tmp_path/'coverage_inventory.json').read_text())
    assert inventory['checks'][-1]['status']=='applicable'


def test_unconfirmed_matrix_does_not_downgrade_other_trusted_components(tmp_path,monkeypatch):
    import fpga_agent.self_test as module
    from test_public_matrix_bindings import PUBLIC_TABLE
    contract=extract_design_contract(PUBLIC_TABLE)
    matrix=module._karnaugh_map_testbench(contract,PUBLIC_TABLE)
    monkeypatch.setattr(module,'_deterministic_public_tests',lambda *a,**k:(
        [(matrix,'complete_public_karnaugh_map'),_extra_trusted_check('f')],
        [{'check':'complete_public_karnaugh_map','status':'applicable'}]))
    result=generate(PUBLIC_TABLE,tmp_path)
    assert result.repair_eligible
    packet=json.loads((tmp_path/'relation_suite.json').read_text())
    assert not any(a['repair_eligible'] for a in packet['components'][0]['assertions'])
    assert any(a['repair_eligible'] for a in packet['components'][1]['assertions'])
    evidence=json.loads((tmp_path/'public_matrix.json').read_text())
    assert not evidence['public_indices_verified'] and evidence['execution_status'].startswith('composed')


@pytest.mark.parametrize('kind',['sequence','window'])
def test_public_output_clause_forms_bind_values_without_fixed_port_names(tmp_path,kind):
    if kind=='sequence':
        prompt=sequence_prompt('110',names=('rst','bit_in','found')).replace(
            'Output found is 1 on a match and 0 otherwise.',
            'Your FSM should have an output signal, found, that is asserted to logic-1 when the "110" sequence is detected.')
        prompt+=' The reset input rst is active low.'
    else:
        prompt=window_prompt(5,3,names=('rst','kick','bit_in','found')).replace(
            'assert found in the following clock cycle, otherwise zero.',
            'then the FSM has to set an output found to 1 in the following clock cycle. Otherwise found has to be 0.')
    assert generate(prompt,tmp_path).repair_eligible


def test_window_output_condition_must_be_the_same_relation_not_another_input(tmp_path):
    prompt=window_prompt().replace('If sample = 1 in exactly 2 of these clock cycles,',
        'sample = 1 in exactly 2 of these clock cycles is discussed separately. If launch = 1 in exactly 1 of these clock cycles,')
    result=generate(prompt,tmp_path)
    assert result.accepted and not result.repair_eligible


def test_composer_uses_fresh_completion_port_and_keeps_conditional_success_scoped():
    from fpga_agent.behavior_coverage import combine_deterministic_tests
    source='module fpga_agent_selftest; reg completed,coverage_finished_0; initial begin if(completed) $display("SELFTEST_PASS"); else $finish; end endmodule'
    combined=combine_deterministic_tests([(source,'first'),_extra_trusted_check()])
    assert 'output reg coverage_finished_0_' in combined
    assert 'if(completed) begin coverage_finished_0_' in combined
    assert "wait (1'b0); end else $finish" in combined


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_composed_temporal_suite_preserves_complete_execution_evidence(tmp_path,monkeypatch,wrong):
    import fpga_agent.self_test as module
    from test_public_behavior_families import evaluate_actual
    monkeypatch.setattr(module,'_deterministic_public_tests',lambda *a,**k:([_extra_trusted_check()],[]))
    result=evaluate_actual(tmp_path,sequence_prompt('1001'),sequence_dut('1001',wrong=wrong))
    assert result['passed'] is (not wrong),result
    assert result['executed_public_points']['status']=='complete',result
    assert any('check_1_temporal' in p for p in result['executed_public_points']['passed'])


@pytest.mark.parametrize('valid',[False,True])
def test_optional_relations_reuse_one_reading_call_and_do_not_poison_routing(tmp_path,valid):
    from fpga_agent.read_router import route_public_reading
    from fpga_agent.reasoning import decide_initial_reasoning
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.llm import GenerationResponse
    prompt,row=paraphrased_relation()
    if not valid:row['quotes']=['nonpublic evidence']
    reading={'route':'general_plan','behavior':'sequential','outputs':[{'name':'flag','timing':'state_based',
        'quote':row['quotes'][0] if valid else 'After kick, process successive groups of four sampled bits without rearming.',
        'explanation':'Group processing needs retained state.'}], 'uncertainties':[],
        'reason':'Interacting start and count history.','behavior_relations':[row]}
    calls=[]
    def response(**kw):calls.append(kw);return GenerationResponse(json.dumps(reading),'local',0,'stop')
    _,route,context=route_public_reading(prompt=prompt,contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=response),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==1 and route=='general_plan'
    assert 'behavior_relations' not in context  # No verification oracle fed to RTL.
    packet=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
    assert bool(packet['relations']) is valid


def test_matrix_binding_proposal_is_a_bijection_not_an_automatic_proof(tmp_path):
    from test_public_matrix_bindings import PUBLIC_TABLE
    row={'kind':'index_binding','signals':{'vector':'x'},'parameters':{
        'logical_indices':[1,2,3,4],'physical_indices':[3,2,1,0]},'quotes':['x[1]x[2]']}
    result=generate(PUBLIC_TABLE,tmp_path,[row])
    assert result.accepted and not result.repair_eligible
    metadata=json.loads((tmp_path/'public_matrix.json').read_text())
    assert metadata['mapping_basis']=='model_binding_unconfirmed'
    assert metadata['bindings']['x[1]']['index']==3
    assert (tmp_path/'scenarios.json').exists()
    bad=copy.deepcopy(row);bad['parameters']['physical_indices']=[0,0,1,2]
    assert reading_relations({'behavior_relations':[bad]},PUBLIC_TABLE,extract_design_contract(PUBLIC_TABLE))['rejected']


def test_truncated_optional_relation_does_not_retry_or_discard_complete_reading(tmp_path):
    from fpga_agent.read_router import route_public_reading,parse_reading_payload
    from fpga_agent.reasoning import decide_initial_reasoning
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.llm import GenerationResponse
    prompt,row=paraphrased_relation()
    core={'route':'general_plan','behavior':'sequential','outputs':[{'name':'flag','timing':'state_based',
        'quote':row['quotes'][0],'explanation':'Requires retained group history.'}],
        'uncertainties':[],'reason':'Count groups after start.'}
    partial=json.dumps(core)[:-1]+', "behavior_relations":[{"kind":"window_count","signals":'
    calls=[]
    def response(**kw):calls.append(kw);return GenerationResponse(partial,'local',0,'length')
    _,route,_=route_public_reading(prompt=prompt,contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=response),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert route=='general_plan' and len(calls)==1
    metadata=json.loads((tmp_path/'reading.json').read_text())
    assert metadata['status']=='selected' and metadata['optional_tail_unavailable']
    assert not json.loads((tmp_path/'reading_behavior_relations.json').read_text())['relations']
    with pytest.raises(ValueError):parse_reading_payload('{"route":"general_plan","outputs":[')


@pytest.mark.parametrize('packet_kind',['valid','malformed','stale'])
def test_agent_forwards_only_current_valid_relation_packet_without_a_new_call(tmp_path,monkeypatch,packet_kind):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.llm import GenerationResponse
    from dataclasses import replace
    prompt,row=paraphrased_relation();events=[]
    def route(**kw):
        directory=kw['run_dir'];directory.mkdir(parents=True,exist_ok=True)
        (directory/'reading.json').write_text(json.dumps({'status':'selected','reading':{},'failure_kind':None}),encoding='utf-8')
        packet=reading_relations({'behavior_relations':[row]},prompt,kw['contract'])
        if packet_kind=='stale':packet['prompt_sha256']='old'
        (directory/'reading_behavior_relations.json').write_text('{' if packet_kind=='malformed' else json.dumps(packet),encoding='utf-8')
        events.append('existing_read');return replace(kw['decision'],enabled=False),'direct',''
    def response(**kw):
        events.append('rtl')
        return GenerationResponse(window_dut(4,1,('reset','kick','bit_in','flag')),'local',0,'stop')
    def controller(**kw):
        events.append('controller')
        assert bool(kw['self_testbench_file']) is (packet_kind=='valid')
        assert not kw['self_test_repair_eligible']
        return {'passed':False,'termination_reason':'behavior_unverified','behavioral_verification':'unverified',
                'best_candidate_file':str(kw['initial_candidate_file'])}
    monkeypatch.setattr(module,'route_public_reading',route);monkeypatch.setattr(module,'run_controller',controller)
    result=module.run_agent(task=PublicRTLTask('unseen',prompt),run_dir=tmp_path/'run',tools=None,
        client=SimpleNamespace(generate=response),generation_config=GenerationConfig('local',read_routing='hybrid',
            reasoning_mode='adaptive',self_test_enabled=True),controller_config=ControllerConfig(total_timeout_seconds=900),
        knowledge_base=VivadoKnowledgeBase([]))
    assert events==['existing_read','rtl','controller'] and result['final_rtl_file']


def sequence_dut(pattern='101',names=('rst_n','payload','hit'),wrong=False):
    reset,sample,out=names;n=len(pattern)
    expression=f"(past=={n-1}'b{pattern[:-1]})"+(f" && ({sample}==1'b{pattern[-1]})" if not wrong else '')
    return (f'module TopModule(input clk,{reset},{sample},output {out}); reg [{n-2}:0] past; '
        f'always @(posedge clk or negedge {reset}) if(!{reset}) past<=0; else past<=(past<<1)|{sample}; '
        f'assign {out}={expression}; endmodule')


def window_dut(length=3,count=2,names=('reset','launch','sample','pulse'),wrong=False):
    reset,start,sample,out=names
    output='delayed' if wrong else 'result'
    return (f'module TopModule(input clk,{reset},{start},{sample},output {out}); '
        'integer position,total; reg armed,result,delayed; '
        f'assign {out}={output}; always @(posedge clk) if({reset}) begin '
        'position<=0;total<=0;armed<=0;result<=0;delayed<=0;end else begin delayed<=result; '
        f'if(!armed) begin if({start}) armed<=1; result<=0; end else '
        f'if(position=={length-1}) begin result<=((total+{sample})=={count});position<=0;total<=0;end '
        f'else begin position<=position+1;total<=total+{sample};result<=0;end end endmodule')


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('kind',['sequence','window'])
def test_real_amd_active_low_output_uses_inverted_oracle(tmp_path,kind):
    from test_public_behavior_families import evaluate_actual
    if kind=='sequence':
        prompt=sequence_prompt('1001').replace('Output hit is 1 on a match and 0 otherwise.',
            'Output hit is active-low: it is 0 on a match and 1 otherwise.')
        source=sequence_dut('1001').replace('assign hit=','assign hit=!(').replace('; endmodule','); endmodule')
    else:
        prompt=window_prompt().replace('assert pulse in the following clock cycle, otherwise zero.',
            'set pulse to 0 in the following clock cycle, otherwise 1.')
        source=window_dut().replace('assign pulse=result;','assign pulse=!result;')
    result=evaluate_actual(tmp_path,prompt,source)
    assert result['passed'] and result['executed_public_points']['status']=='complete',result


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_eight_bit_pattern_reaches_second_overlap_match(tmp_path):
    from test_public_behavior_families import evaluate_actual
    result=evaluate_actual(tmp_path,sequence_prompt('00110011'),sequence_dut('00110011'))
    assert result['passed'] and result['executed_public_points']['status']=='complete',result


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('kind,wrong',[('sequence',False),('sequence',True),('window',False),('window',True)])
def test_real_amd_temporal_histories_distinguish_phase_errors(tmp_path,kind,wrong):
    from test_public_behavior_families import evaluate_actual
    prompt=sequence_prompt('1001') if kind=='sequence' else window_prompt(5,3)
    source=sequence_dut('1001',wrong=wrong) if kind=='sequence' else window_dut(5,3,wrong=wrong)
    result=evaluate_actual(tmp_path,prompt,source)
    assert result['passed'] is (not wrong),result
    assert result['executed_public_points']['status']=='complete'
    assert bool(result['executed_public_points']['failed']) is wrong
    assert result['whole_spec_coverage']=='not_proven'


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('kind',['sequence','window'])
def test_real_amd_temporal_repair_replays_same_public_points(tmp_path,kind):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import run_controller,ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    prompt=sequence_prompt() if kind=='sequence' else window_prompt()
    factory=sequence_dut if kind=='sequence' else window_dut
    task=PublicRTLTask('unseen',prompt);test=generate(prompt,tmp_path/'test')
    rtl=tmp_path/'dut.sv';rtl.write_text(factory(wrong=True),encoding='utf-8')
    class Repair:
        def repair(self,request):
            assert request.failure['rtl_repair_allowed']
            assert any('SELFTEST_FAIL trace=' in s for s in request.failure['diagnostics'])
            return factory()
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=True,
        require_behavioral_verification=True)
    assert result['best_round']==1 and result['passed'],result
    meta=json.loads((tmp_path/'controller/meta.json').read_text())
    assert meta['records'][0]['witness_failed'] and meta['records'][1]['witness_passed']


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_matrix_mapping_needs_corroboration_then_retains_local_repair(tmp_path):
    from test_public_matrix_bindings import PUBLIC_TABLE,CARE,dut
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import run_controller,ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.counterexample_review import review_counterexample
    from fpga_agent.llm import GenerationResponse
    task=PublicRTLTask('unseen',PUBLIC_TABLE);test=generate(PUBLIC_TABLE,tmp_path/'test')
    values={i:CARE.get(i) for i in range(16)}
    rtl=tmp_path/'dut.sv';rtl.write_text(dut(values,flip=8),encoding='utf-8');good=dut(values)
    calls=[]
    def corroborate(evidence,test_source,run_dir,budget):
        diagnostic=next(s for s in evidence['failure']['diagnostics'] if s.startswith('SELFTEST_FAIL trace='))
        payload={'verdict':'rtl_defect','spec_quote':PUBLIC_TABLE.strip(),
            'test_quote':"x=4'd8;\n#1;",'check_phase':"x=4'd8;\n#1;",
            'failure_quote':diagnostic,'stimulus':['drive x=8','settle without an edge'],
            'expected':'0','test_expected':'0','actual':'1','assumptions':[],
            'explanation':'Fixture independently corroborates this one known care point only.'}
        def response(**kw):calls.append(kw);return GenerationResponse(json.dumps(payload),'local',0,'stop')
        return review_counterexample(client=SimpleNamespace(generate=response),model='local',task=task,
            evidence=evidence,test_source=test_source,run_dir=run_dir,timeout_seconds=budget,seed=7)
    class Repair:
        def repair(self,request):
            assert request.failure['evidence_scope']=='model_corroborated_public_witness_only'
            return good
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=False,
        counterexample_review_provider=corroborate,candidate_review_provider=lambda *a:{'status':'unknown','diagnostics':[]},
        require_behavioral_verification=True,
        test_recovery_provider=lambda *a:pytest.fail('Valid advisory map must not regenerate a test'))
    assert len(calls)==2 and calls[0]['messages']==calls[1]['messages']
    assert result['best_round']==1,result
    assert not result['passed'] and result['termination_reason']=='behavior_unverified'
    assert Path(result['best_candidate_file']).read_text()==good
    meta=json.loads((tmp_path/'controller/meta.json').read_text())
    assert len(meta['records'][0]['witness_failed'])==1 and len(meta['records'][1]['witness_passed'])==1
