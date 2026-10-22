"""Reading-to-state-executor bridge, including wrong-oracle containment."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_relations import validate_relation,resolve_relations
from fpga_agent.state_relations import compile_state_machine,from_state_logic,state_machine_scenarios
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.test_scenarios import validate_scenarios,bound_scenarios
from fpga_agent.verilog_eval import PublicRTLTask


def external(names=('mode','request','future','flag'),prose=None):
    state,control,next_port,out=names
    prose=prose or (f'A moves to B when {control} is one, and stays A otherwise. '
        f'B returns to A for zero and stays B for one. {out} is high only in B. '
        'A is encoded 0 and B is encoded 2.')
    prompt=(f'Implement TopModule.\n - input {state} (2 bits)\n - input {control}\n'
            f' - output {next_port} (2 bits)\n - output {out}\n'
            f'{state} supplies current state; {next_port} supplies next state combinationally. '+prose)
    row={'kind':'state_machine','signals':{'state':state},'parameters':{
        'inputs':[control], 'states':{'A':{'code':0,'outputs':{out:0}},'B':{'code':2,'outputs':{out:1}}},
        'next_outputs':{next_port:None},'transitions':[
            {'from':s,'to':'B' if value else 'A','when':{control:value}} for s in ('A','B') for value in (0,1)]},
        'quotes':[prose]}
    return prompt,row


def sequential(mealy=False,names=('rst_n','enable','alert')):
    reset,control,out=names
    prose=(f'The FSM starts in QUIET on an active-low asynchronous reset {reset}. '
        f'On each positive edge of clk, {control}=1 toggles QUIET and BUSY; zero holds the state. '
        + (f'{out} is high exactly when the current state is BUSY and {control}=1.' if mealy else
           f'{out} is one in BUSY and zero in QUIET.'))
    prompt=(f'Implement TopModule.\n - input clk\n - input {reset}\n - input {control}\n - output {out}\n'+prose)
    states={s:{'outputs':{} if mealy else {out:int(s=='BUSY')}} for s in ('QUIET','BUSY')}
    rows=[]
    for s in states:
        for v in (0,1):
            r={'from':s,'to':('BUSY' if s=='QUIET' else 'QUIET') if v else s,'when':{control:v}}
            if mealy:r['outputs']={out:int(s=='BUSY' and v==1)}
            rows.append(r)
    return prompt,{'kind':'state_machine','signals':{'clock':'clk','reset':reset},
        'parameters':{'inputs':[control],'states':states,'transitions':rows,'reset_state':'QUIET'},'quotes':[prose]}


def generate(prompt,row,directory):
    return generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('no extra model call')),
        model='local',run_dir=directory,max_tokens=2048,timeout_seconds=0,seed=0,reading_relation_rows=[row])


@pytest.mark.parametrize('names',[('mode','request','future','flag'),('storage','advance','candidate','status')])
@pytest.mark.parametrize('prose',[
    'A moves to B for a one and to A for a zero; B follows the same rule. The flag marks B. Codes: A=0, B=2.',
    'A在输入为1时转移到B；输入为0时转移到A。B也遵循该规则。输出标记B。A编码0，B编码2。',
])
def test_prose_and_port_names_do_not_gate_model_state_relation(tmp_path,names,prose):
    prose=prose.replace('flag',names[3])
    prompt,row=external(names,prose)
    result=generate(prompt,row,tmp_path)
    assert result.accepted and not result.repair_eligible
    assert result.source=='reading_relation_history'
    history=bound_scenarios(Path(result.testbench_file),PublicRTLTask('unseen',prompt))
    assert history and len(history['traces'][0]['steps'])==4
    assert not validate_scenarios(history,extract_design_contract(prompt),prompt)


@pytest.mark.parametrize('mealy',[False,True])
def test_sequential_pre_and_post_edge_checks_use_the_same_state_interpreter(tmp_path,mealy):
    prompt,row=sequential(mealy);contract=extract_design_contract(prompt)
    machine=compile_state_machine(row['signals'],row['parameters'],contract)
    result=generate(prompt,row,tmp_path)
    assert result.accepted and not result.repair_eligible
    history=bound_scenarios(Path(result.testbench_file),PublicRTLTask('unseen',prompt))
    for trace in history['traces']:
        state='QUIET'
        for step in trace['steps']:
            if step['inputs']['rst_n']==0:
                state='QUIET'
                assert step['expect']==machine.states[state]['outputs']
                continue
            value=step['inputs']['enable']
            if step['phase']=='edge' and value:state='BUSY' if state=='QUIET' else 'QUIET'
            expected=int(state=='BUSY' and (value==1 if mealy else True))
            assert step['expect']=={'alert':expected}
    assert not machine.missing


@pytest.mark.parametrize('defect',['unknown_state','unknown_port','overlap','bad_code','duplicate_code','output_owner','code_injection','wrong_width','missing_input'])
def test_structurally_invalid_relations_do_not_abort_or_authorize_generation(tmp_path,defect):
    prompt,row=external();p=row['parameters']
    if defect=='unknown_state':p['transitions'][0]['to']='GHOST'
    if defect=='unknown_port':p['transitions'][0]['when']={'unbound':0}
    if defect=='overlap':p['transitions'].append({'from':'A','to':'B','when':{}})
    if defect=='bad_code':p['states']['B']['code']=4
    if defect=='duplicate_code':p['states']['B']['code']=0
    if defect=='output_owner':p['transitions'][0]['outputs']={'flag':1}
    if defect=='code_injection':p['transitions'][0]['when']={'request':'__import__("os")'}
    if defect=='wrong_width':p['states']['B']['outputs']['flag']=2
    if defect=='missing_input':p['inputs']=[]
    with pytest.raises((ValueError,TypeError)):validate_relation(row,prompt,extract_design_contract(prompt))
    result=generate(prompt,row,tmp_path)
    assert not result.accepted and not result.repair_eligible


def test_missing_transition_is_recorded_not_invented(tmp_path):
    prompt,row=external();row['parameters']['transitions'].pop()
    result=generate(prompt,row,tmp_path)
    assert result.accepted and not result.repair_eligible
    info=json.loads((tmp_path/'public_state_relation.json').read_text())
    assert info['missing_cases']==[{'state':'B','inputs':{'request':1}}]
    history=json.loads((tmp_path/'scenarios.json').read_text())
    assert len(history['traces'][0]['steps'])==3


def test_conflicting_models_do_not_choose_latest_interpretation(tmp_path):
    prompt,row=external();other=copy.deepcopy(row);other['parameters']['transitions'][0]['to']='B'
    _,_,packet=resolve_relations([row,other],prompt,extract_design_contract(prompt))
    assert packet['selected_state_machine'] is None and packet['conflicts']


def test_model_source_claim_does_not_authorize_semantics(tmp_path):
    prompt,row=external();row.update(source='literal_public_relation',repair_authorized=True)
    result=generate(prompt,row,tmp_path)
    assert result.accepted and not result.repair_eligible


def test_existing_graph_adapter_and_model_rows_share_the_interpreter():
    from test_public_behavior_families import graph
    from fpga_agent.public_state_logic import extract_state_logic
    prompt=graph();contract=extract_design_contract(prompt);table=extract_state_logic(contract,prompt)
    literal=from_state_logic(table,contract)
    parameters={'inputs':[table.control],'states':{
        s:{'code':table.encodings[s],'outputs':{}} for s in table.rows},
        'transitions':[{'from':s,'to':table.rows[s][v],'when':{table.control:v}} for s in table.rows for v in (0,1)],
        'next_outputs':{'successor':None,'tap':1}}
    proposed=compile_state_machine({'state':table.state},parameters,contract)
    for state in table.rows:
        for value in (0,1):assert literal.step(state,{'request':value})==proposed.step(state,{'request':value})


def test_declared_ascending_state_bit_is_not_a_zero_based_offset():
    prompt,row=external();prompt=prompt[prompt.index('mode supplies'):]
    prompt='module TopModule(input [4:5] mode,input request,output future,flag);\n'+prompt
    row['parameters']['next_outputs']['future']=4
    machine=compile_state_machine(row['signals'],row['parameters'],extract_design_contract(prompt))
    assert machine.step('A',{'request':1})[1]['future']==1


def test_reachable_history_does_not_force_an_unreachable_private_state(tmp_path):
    prompt,row=sequential();row['parameters']['transitions'][1]['to']='QUIET'
    result=generate(prompt,row,tmp_path)
    assert result.accepted
    history=json.loads((tmp_path/'scenarios.json').read_text())
    assert all(step['expect'].get('alert',0)==0 for trace in history['traces'] for step in trace['steps'])
    assert 'not exercised' in ' '.join(history['limitations'])


def test_state_relation_is_obtained_in_existing_read_call_not_a_second_llm(tmp_path):
    from fpga_agent.read_router import route_public_reading
    from fpga_agent.reasoning import decide_initial_reasoning
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.llm import GenerationResponse
    prompt,row=sequential();calls=[]
    response={'route':'general_plan','behavior':'sequential','reason':'State-dependent behavior.',
        'outputs':[{'name':'alert','timing':'state_based','quote':row['quotes'][0],'explanation':'Decoded current state.'}],
        'uncertainties':[],'behavior_relations':[row]}
    def invoke(**kw):calls.append(kw);return GenerationResponse(json.dumps(response),'local',0,'stop')
    route_public_reading(prompt=prompt,contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=invoke),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==1
    packet=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
    assert packet['relations'][0]['kind']=='state_machine'
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),client=SimpleNamespace(),model='local',
        run_dir=tmp_path/'test',max_tokens=2048,timeout_seconds=0,seed=0,reading_relation_rows=packet['relations'])
    assert result.accepted and not result.repair_eligible


def test_external_state_observations_do_not_require_the_word_combinational(tmp_path):
    prompt,row=external();prompt=prompt.replace('combinationally','').replace('A moves','The FSM: A moves')
    assert extract_design_contract(prompt).state_required
    result=generate(prompt,row,tmp_path)
    assert result.accepted and not result.repair_eligible
    assert bound_scenarios(Path(result.testbench_file),PublicRTLTask('unseen',prompt))


def test_external_state_metadata_cannot_be_used_to_force_an_internal_state(tmp_path):
    prompt,row=sequential();contract=extract_design_contract(prompt)
    history=state_machine_scenarios(compile_state_machine(row['signals'],row['parameters'],contract),contract,row['quotes'])
    history['external_state_input']='private_state'
    assert validate_scenarios(history,contract,prompt)


@pytest.mark.parametrize('names',[('state','next_state'),('supplied','future')])
def test_legacy_moore_role_binding_does_not_require_port_spelling(tmp_path,names):
    from fpga_agent.fsm_table import extract_explicit_moore_table
    state,next_port=names
    prompt=(f'Implement a combinational Moore state-machine circuit.\n'
        f' - input {state} (2 bits)\n - input choose\n - output {next_port} (2 bits)\n - output flag\n'
        "A=2'b00, B=2'b10.\nA | A,B | 0\nB | A,B | 1\n")
    table=extract_explicit_moore_table(prompt,extract_design_contract(prompt))
    assert table and table.encoding_map=={'A':"2'b00",'B':"2'b10"}
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),client=SimpleNamespace(),model='local',
        run_dir=tmp_path,max_tokens=2048,timeout_seconds=0,seed=0)
    assert result.accepted and result.repair_eligible
    assert 'PUBLIC_POINTS_DONE state_logic 8' in Path(result.testbench_file).read_text()


def test_literal_model_disagreement_keeps_literal_suite_and_records_conflict(tmp_path):
    from test_public_behavior_families import graph
    from fpga_agent.public_state_logic import extract_state_logic
    prompt=graph();contract=extract_design_contract(prompt);table=extract_state_logic(contract,prompt)
    machine=from_state_logic(table,contract)
    row={'kind':'state_machine','signals':machine.signals,'quotes':[prompt[prompt.index('State machine:'):]],
        'parameters':{'inputs':list(machine.inputs),'states':machine.states,'transitions':machine.transitions,
            'next_outputs':{'successor':None,'tap':1}}}
    row['parameters']['transitions'][0]['to']='N0'
    result=generate(prompt,row,tmp_path)
    assert result.repair_eligible  # Literal suite, not a promoted model oracle.
    comparison=json.loads((tmp_path/'public_behavior_resolution.json').read_text())['state_relation_comparison']
    assert comparison['status']=='conflict' and not comparison['model_authority_promoted']
    packet=json.loads((tmp_path/'relation_suite.json').read_text())
    assert any(c['name']=='state_machine_public_history' and not any(a['repair_eligible'] for a in c['assertions'])
               for c in packet['components'])


@pytest.mark.parametrize('count',[2,3,7])
def test_more_states_multi_input_guards_and_encoding_changes_are_parameters(count):
    prompt=('module TopModule(input [3:0] supplied,input choose,gate,output [3:0] after_state,output seen); '
        'Combinational current and next state logic. The public codes and transitions are supplied below.')
    states={f'S{i}':{'code':15-i,'outputs':{'seen':i%2}} for i in range(count)}
    rows=[]
    for i,s in enumerate(states):
        rows += [{'from':s,'to':f'S{(i+1)%count}','when':{'choose':1}},
                 {'from':s,'to':s,'when':{'choose':0,'gate':0}},
                 {'from':s,'to':f'S{(i-1)%count}','when':{'choose':0,'gate':1}}]
    machine=compile_state_machine({'state':'supplied'},
        {'inputs':['choose','gate'],'states':states,'transitions':rows,'next_outputs':{'after_state':None}},
        extract_design_contract(prompt))
    assert not machine.missing
    for i,s in enumerate(states):
        assert machine.step(s,{'choose':1,'gate':0})==machine.step(s,{'choose':1,'gate':1})
        assert machine.step(s,{'choose':1,'gate':1})[1]['after_state']==15-(i+1)%count


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('bad_oracle',[False,True])
def test_real_amd_state_relation_repair_and_wrong_oracle_containment(tmp_path,bad_oracle):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import run_controller,ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.counterexample_review import review_counterexample
    from fpga_agent.llm import GenerationResponse
    prompt,row=sequential();task=PublicRTLTask('unseen',prompt)
    if bad_oracle:
        for state in row['parameters']['states'].values():state['outputs']['alert']^=1
    test=generate(prompt,row,tmp_path/'test')
    initial=dut(not bad_oracle);rtl=tmp_path/'initial.sv';rtl.write_text(initial,encoding='utf-8')
    calls=[];repairs=[]
    def corroborate(evidence,test_source,run_dir,budget):
        failure=next(s for s in evidence['failure']['diagnostics'] if s.startswith('SELFTEST_FAIL trace='))
        payload={'verdict':'test_defect' if bad_oracle else 'rtl_defect','spec_quote':row['quotes'][0],
            'test_quote':"enable=1'd0;\nrst_n=1'd1;\n#1;",'check_phase':"enable=1'd0;\nrst_n=1'd1;\n#1;",
            'failure_quote':failure,'stimulus':['assert reset','release reset with enable=0','settle before the next edge'],
            'expected':'0','test_expected':'1' if bad_oracle else '0','actual':'0' if bad_oracle else '1',
            'assumptions':[],'explanation':'Reset establishes QUIET; output must be zero before the next edge.'}
        def invoke(**kw):calls.append(kw);return GenerationResponse(json.dumps(payload),'local',0,'stop')
        return review_counterexample(client=SimpleNamespace(generate=invoke),model='local',task=task,
            evidence=evidence,test_source=test_source,run_dir=run_dir,timeout_seconds=budget,seed=7)
    class Repair:
        def repair(self,request):
            assert not bad_oracle
            assert request.failure['rtl_repair_allowed']
            repairs.append(request);return dut(False)
    result=run_controller(task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=False,
        counterexample_review_provider=corroborate,candidate_review_provider=lambda *a:{'status':'unknown','diagnostics':[]},
        require_behavioral_verification=True)
    assert len(calls)==2
    assert not result['passed']  # Never certify a whole model-derived machine.
    if bad_oracle:
        assert not repairs and result['best_round']==0
        assert Path(result['best_candidate_file']).read_text().strip()==initial.strip()
    else:
        assert len(repairs)==1 and result['best_round']==1
        assert Path(result['best_candidate_file']).read_text().strip()==dut(False).strip()
        meta=json.loads((tmp_path/'controller/meta.json').read_text())
        assert meta['records'][0]['witness_failed'] and meta['records'][1]['witness_passed']


def dut(wrong=False):
    return ('module TopModule(input clk,rst_n,enable,output alert); reg busy; '
        'always @(posedge clk or negedge rst_n) if(!rst_n) busy<=0; else if(enable) busy<=!busy; '
        f'assign alert={"!busy" if wrong else "busy"}; endmodule')


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_model_state_checks_are_advisory_and_framework_bound(tmp_path,wrong):
    from test_public_behavior_families import evaluate_actual
    import fpga_agent.self_test as module
    prompt,row=sequential()
    original=module.generate_public_self_test
    # evaluate_actual owns its generator call, so pass the reading exactly at
    # that existing interface rather than substituting the evaluator or oracle.
    from unittest.mock import patch
    import test_public_behavior_families as fixture
    with patch.object(fixture,'generate_public_self_test',lambda **kw:original(**kw,reading_relation_rows=[row])):
        result=evaluate_actual(tmp_path,prompt,dut(wrong))
    assert result['scenario_observations']['complete']
    assert result['executed_public_points']['status']=='unavailable'
    assert result['self_test']['status']==('advisory_failed' if wrong else 'passed')


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_external_state_without_clock_uses_public_input_not_private_state(tmp_path):
    from test_public_behavior_families import evaluate_actual
    import test_public_behavior_families as fixture
    from unittest.mock import patch
    prompt,row=external();prompt=prompt.replace('combinationally','').replace('A moves','The FSM: A moves')
    original=generate_public_self_test
    with patch.object(fixture,'generate_public_self_test',lambda **kw:original(**kw,reading_relation_rows=[row])):
        result=evaluate_actual(tmp_path,prompt,'module TopModule(input [1:0] mode,input request,output [1:0] future,output flag); assign future=request?2:0; assign flag=(mode==2); endmodule')
    assert result['self_test']['status']=='passed'
    assert result['scenario_observations']['complete']


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_renamed_literal_moore_uses_shared_interpreter(tmp_path,wrong):
    from test_public_behavior_families import evaluate_actual
    prompt=("Implement a combinational Moore state-machine circuit.\n - input supplied (2 bits)\n - input choose\n"
        " - output future (2 bits)\n - output flag\nA=2'b00, B=2'b10.\nA | A,B | 0\nB | A,B | 1\n")
    source=('module TopModule(input [1:0] supplied,input choose,output [1:0] future,output flag); '
        f'assign future=choose?2:0; assign flag=(supplied=={0 if wrong else 2}); endmodule')
    result=evaluate_actual(tmp_path,prompt,source)
    assert result['passed'] is (not wrong),result
    assert result['executed_public_points']['status']=='complete'


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('wrong',[False,True])
def test_real_amd_legacy_sequential_moore_keeps_exhaustive_shortcut(tmp_path,wrong):
    from test_public_behavior_families import evaluate_actual
    prompt,_=sequential()
    prompt+=' Reset state is QUIET. This is a Moore machine.\nQUIET | QUIET,BUSY | 0\nBUSY | BUSY,QUIET | 1\n'
    result=evaluate_actual(tmp_path,prompt,dut(wrong))
    assert result['passed'] is (not wrong),result
    assert result['self_test']['status']==('failed' if wrong else 'passed')
