"""Public graph output/transition checks are independent of each other."""
import copy
import json
import pytest

from fpga_agent.agent import _uses_compact_semantic_card
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_state_logic import audit_state_plan,public_state_context
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.semantic_ir import validate_semantic_ir
from fpga_agent.public_binary_matrix import public_mapping_packet
from fpga_agent.read_router import route_public_reading
from fpga_agent.reasoning import decide_initial_reasoning
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from types import SimpleNamespace
from test_public_matrix_bindings import matrix,PUBLIC_TABLE


def graph(names=('IDLE','WAIT','READY'),output='flag',control='request'):
    a,b,c=names
    prompt=(f'Implement TopModule.\n - input clk\n - input reset\n - input {control}\n - output {output}\n'
        'The state machine uses positive edge of clk.\n')
    edges={(a,0):b,(a,1):a,(b,0):c,(b,1):a,(c,0):c,(c,1):b}
    for (s,v),t in edges.items():prompt+=f'{s} ({int(s!=a)}) --{v}--> {t}\n'
    ir=dict(version=1,states=[dict(id=s,meaning='public state') for s in names],
        inputs=[dict(signal=n,role='event' if n in ('clk','reset') else 'data',active_value=None)
                for n in ('clk','reset',control)],history=[],priorities=[],
        outputs=[dict(signal=output,kind='state_decode',latency_cycles=0,asserted_in=[b,c])],
        reset=dict(signal='reset',active_value=1,asynchronous=False,state=a),
        transitions=[dict(**{'from':s,'to':t},when=[dict(signal=control,value=v)],updates=[])
                     for (s,v),t in edges.items()])
    return prompt,ir


@pytest.mark.parametrize('names',[('A','E','F'),('WAITING','BUSY','DONE')])
@pytest.mark.parametrize('output',['z','alert'])
def test_public_outputs_checked_even_when_all_transitions_are_correct(names,output):
    prompt,ir=graph(names,output);contract=extract_design_contract(prompt)
    assert not audit_state_plan(ir,contract,prompt)
    ir['outputs'][0]['asserted_in'].pop()
    issues=audit_state_plan(ir,contract,prompt)
    assert [i['code'] for i in issues]==['public_graph_output_conflict']
    quality=validate_semantic_ir('SEMANTIC_IR_JSON: '+json.dumps(ir),contract,
        extract_semantic_contract(prompt,contract),public_prompt=prompt)
    assert not quality.accepted and any(i.code=='public_graph_output_conflict' for i in quality.issues)


def test_transition_conflict_is_not_hidden_by_correct_outputs():
    prompt,ir=graph();contract=extract_design_contract(prompt)
    ir['transitions'][0]['to']='READY'
    assert [i['code'] for i in audit_state_plan(ir,contract,prompt)]==['public_graph_transition_conflict']


def test_unsupported_predicate_and_private_state_renaming_do_not_get_guessed():
    prompt,ir=graph();contract=extract_design_contract(prompt)
    ir['transitions'][0]['guard']={'ref':'request'};ir['transitions'][0]['to']='READY'
    assert not audit_state_plan(ir,contract,prompt)
    ir['states'][0]['id']='private_renamed'
    ir['outputs'][0]['asserted_in']=[]
    assert not audit_state_plan(ir,contract,prompt)


def test_external_state_card_is_not_a_stored_state_machine():
    assert not _uses_compact_semantic_card(semantic_enabled=True,
        semantic_profile='narrative_state_machine',has_explicit_fsm_table=False,has_public_clock=False)


@pytest.mark.parametrize('swap',[False,True])
def test_only_confirmed_coordinates_are_shared_with_generation(swap):
    prompt,_=matrix(4,'payload','answer',[6,5,4,3],swap=swap)
    packet=public_mapping_packet(extract_design_contract(prompt),prompt)
    assert packet['status']=='confirmed_literal' and packet['packed_order'][0]['index']==6
    assert 'cells' not in packet  # original public table is not replaced by answers
    packet=public_mapping_packet(extract_design_contract(PUBLIC_TABLE),PUBLIC_TABLE)
    assert packet['status']=='unconfirmed'
    assert not {'column_bits','row_bits','packed_order'}&set(packet)


@pytest.mark.parametrize('stored',[False,True])
def test_literal_module_scope_prevents_reader_prose_from_reframing_owned_storage(tmp_path,stored):
    from test_public_behavior_families import graph as external_graph
    prompt=external_graph();contract=extract_design_contract(prompt);calls=[]
    reading=dict(route='general_plan' if stored else 'direct',behavior='mixed' if stored else 'combinational',
        outputs=[dict(name=p.name,timing='stored' if stored else 'current_inputs',
            quote='Implement TopModule.',explanation='Invented register interpretation')
            for p in contract.ports if p.direction=='output'],uncertainties=[],reason='Invented register interpretation')
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(reading),'local',0,'stop')
    decision,route,context=route_public_reading(prompt=prompt,contract=contract,
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==1
    assert 'Invented register interpretation' not in context
    if stored:assert route=='script' and context==''
    else:assert 'public_scope_facts' in context
