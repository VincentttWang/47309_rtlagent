"""Public transport/closure tests, not proof of a live model's understanding."""
import copy
import json
from types import SimpleNamespace
import jsonschema
import pytest

from fpga_agent.verification_budget import RecoveryBudget
from fpga_agent.relation_recovery import execution_errors,repair_execution_relations
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.llm import GenerationResponse
from fpga_agent.test_scenarios import review_scenario_format,bind_scenario_evidence
from test_vector_relation_entry import fixture


def test_shared_recovery_budget_reserves_delivery_and_never_retries_a_kind(monkeypatch):
    from fpga_agent import verification_budget as module
    clock=[0.0];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    b=RecoveryBudget(900,lambda:900)
    def operation(seconds):
        assert seconds==45;clock[0]+=45;return 'done'
    assert b.call('reading_fields',45,operation)=='done'
    assert b.used==45 and b.available('reading_fields',45)==0
    b.used=179
    with pytest.raises(TimeoutError):b.call('relation_execution',60,operation)
    b=RecoveryBudget(900,lambda:185)
    assert b.available('relation_execution',60)==5  # 180 seconds retained


@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
def test_executable_family_preflight_has_no_candidate_or_model(kind):
    prompt,_,row=fixture(kind)
    assert not execution_errors([row],PublicRTLTask('new',prompt))


def test_relation_recovery_keeps_valid_siblings_and_abstains_on_unresolved_mapping(tmp_path):
    prompt='module TopModule(input [3:0] bus,output answer);\nMap the public input to the answer.'
    task=PublicRTLTask('new',prompt)
    good=dict(kind='combinational',signals={},parameters={'expressions':{'answer':'bus[0]'}},quotes=[prompt.split('\n')[1]])
    bad=copy.deepcopy(good);bad['parameters']['expressions']['answer']='bus[4]'
    errors=execution_errors([good,bad],task)
    assert [e['index'] for e in errors]==[1]
    def generate(**kw):
        message=kw['messages'][1]['content']
        assert 'ACTUAL RTL' not in message and 'candidate_sha256' not in message
        return GenerationResponse(json.dumps(dict(relation_assessment=dict(status='uncertain',quotes=[],reason='unknown map'),
            behavior_relations=[])),'local',0,'stop')
    rows=repair_execution_relations(rows=[good,bad],errors=errors,task=task,client=SimpleNamespace(generate=generate),
        model='local',directory=tmp_path,budget=RecoveryBudget(900,lambda:900))
    assert rows==[good]
    assert json.loads((tmp_path/'result.json').read_text())['repair_authorized'] is False


def test_executable_relation_patch_is_still_advisory(tmp_path):
    prompt='module TopModule(input [3:0] bus,output answer);\nSelect bit zero.'
    task=PublicRTLTask('new',prompt)
    good=dict(kind='combinational',signals={},parameters={'expressions':{'answer':'bus[0]'}},quotes=['Select bit zero.'])
    bad=copy.deepcopy(good);bad['parameters']['expressions']['answer']='bus[4]'
    client=SimpleNamespace(generate=lambda **kw:GenerationResponse(json.dumps(dict(
        relation_assessment=dict(status='extracted',quotes=['Select bit zero.'],reason='bit relation'),
        behavior_relations=[good])),'local',0,'stop'))
    rows=repair_execution_relations(rows=[bad],errors=execution_errors([bad],task),task=task,client=client,
        model='local',directory=tmp_path,budget=RecoveryBudget(900,lambda:900))
    assert rows and rows[0]['source']=='model_reading_unconfirmed'
    assert not execution_errors(rows,task)


def test_empty_claim_gets_one_local_patch_without_regenerating_routing(tmp_path):
    from fpga_agent.read_router import route_public_reading
    from fpga_agent.reasoning import decide_initial_reasoning
    from fpga_agent.generation import GenerationConfig
    from test_reading_schema import payload
    prompt,contract,row=fixture('sticky_event',suffix='_renamed')
    first=payload(prompt,contract,row);first['behavior_relations']=[]
    calls=[]
    def generate(**kw):
        calls.append(kw)
        answer=first if len(calls)==1 else dict(relation_assessment=first['relation_assessment'],behavior_relations=[row])
        return GenerationResponse(json.dumps(answer),'local',0,'stop')
    route_public_reading(prompt=prompt,contract=contract,decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),
        card_supported=False,client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),
        run_dir=tmp_path,timeout_seconds=60,recovery_budget=RecoveryBudget(900,lambda:900))
    assert len(calls)==2
    assert calls[1]['timeout_seconds']<=45
    assert 'Complete routing fields first' not in calls[1]['messages'][0]['content']
    assert 'repair only the requested fields' in calls[1]['messages'][0]['content']
    assert 'PUBLIC INTERFACE FACTS' in calls[1]['messages'][1]['content']
    assert json.loads((tmp_path/'reading_behavior_relations.json').read_text())['relations']
    patch=calls[1]['response_format']['json_schema']['schema']['properties']
    assert set(patch)=={'relation_assessment','behavior_relations'}


def test_review_driver_schema_owns_ports_phases_and_complete_input_assignments():
    prompt,contract,_=fixture('enabled_slices',suffix='_changed')
    fmt,catalog=review_scenario_format(contract,prompt);schema=fmt['json_schema']['schema']
    drive={p.name:0 for p in contract.ports if p.direction=='input' and p.name not in contract.clock_ports}
    step=dict(inputs=drive,phase='edge',cycles=1,expect={},spec_quote='')
    payload=dict(accepted=False,issues=[],scenarios=dict(schema_version=1,supported=True,limitations=[],
        traces=[dict(name='history',steps=[step])]))
    jsonschema.validate(payload,schema)
    for field,value in [('phase','posedge'),('cycles',0),('inputs',{}),('expect',{'private_signal':0})]:
        wrong=copy.deepcopy(payload);wrong['scenarios']['traces'][0]['steps'][0][field]=value
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(wrong,schema)
    before=copy.deepcopy(payload['scenarios']);key=next(iter(catalog))
    before['traces'][0]['steps'][0]['spec_quote']=key
    after=bind_scenario_evidence(before,catalog)
    assert after['traces'][0]['steps'][0]['inputs']==drive
    assert after['traces'][0]['steps'][0]['expect']=={}
    assert after['traces'][0]['steps'][0]['spec_quote']==catalog[key]


@pytest.mark.parametrize('width,suffix,expression',[(4,'_a','+ 3'),(8,'_b','^ 5'),(12,'_c','- 1')])
def test_loaded_value_transform_is_an_expression_not_an_increment_special_case(width,suffix,expression):
    from fpga_agent.public_relations import validate_relation
    from fpga_agent.vector_relations import vector_scenarios
    prompt,contract,row=fixture('vector_modes',width,suffix)
    name=row['signals']['data'];out=row['signals']['output'];load=row['signals']['load']
    row['parameters']['load_expression']=name+expression
    relation=validate_relation(row,prompt,contract)
    history=vector_scenarios(relation,contract)
    for trace in history['traces']:
        for step in trace['steps']:
            if step['inputs'][load]:
                value=step['inputs'][name]
                expected=(value+3 if expression=='+ 3' else value^5 if expression=='^ 5' else value-1)&((1<<width)-1)
                assert step['expect'][out]==expected
    assert not execution_errors([row],PublicRTLTask('new',prompt))


@pytest.mark.parametrize('expression',['private_state + 1','$random','result + 1','payload; other=0'])
def test_loaded_value_transform_cannot_read_dut_state_or_execute_code(expression):
    from fpga_agent.public_relations import validate_relation
    prompt,contract,row=fixture('vector_modes')
    row['parameters']['load_expression']=expression
    with pytest.raises(ValueError):validate_relation(row,prompt,contract)


@pytest.mark.parametrize('kind',['vector_modes','cell_update'])
def test_reader_must_state_loading_expression_even_for_plain_data(kind):
    from fpga_agent.reading_schema import _parameters
    from fpga_agent.public_relations import reading_relations
    prompt,contract,row=fixture(kind)
    schema=_parameters(kind,row['signals'],contract)
    parameters=dict(row['parameters'],event={'clock_edge':'posedge'})
    jsonschema.validate(parameters,schema)
    del parameters['load_expression']
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(parameters,schema)
    incomplete=copy.deepcopy(row);del incomplete['parameters']['load_expression']
    packet=reading_relations({'behavior_relations':[incomplete]},prompt,contract)
    assert not packet['relations'] and 'no default data formula' in packet['rejected'][0]


@pytest.mark.parametrize('abstain',[False,True])
def test_truncated_relationship_member_recovers_without_overruling_abstention(tmp_path,abstain):
    from fpga_agent.read_router import route_public_reading
    from fpga_agent.reasoning import decide_initial_reasoning
    from fpga_agent.generation import GenerationConfig
    from test_reading_schema import payload
    prompt,contract,row=fixture('sticky_event')
    core=payload(prompt,contract)
    core.pop('behavior_relations');core.pop('relation_assessment')
    if abstain:
        core['relation_assessment']=dict(status='uncertain',quotes=[prompt],reason='event meaning unresolved')
        text=json.dumps(core)[:-1]+',"behavior_relations":[{"kind":"sticky_'
    else:
        text=json.dumps(core)[:-1]+',"relation_assessment":{"status":"extr'
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        if len(calls)==1:return GenerationResponse(text,'local',0,'timeout')
        response=dict(relation_assessment=dict(status='extracted',quotes=[prompt],reason='complete public relation'),
                      behavior_relations=[row])
        return GenerationResponse(json.dumps(response),'local',0,'stop')
    route_public_reading(prompt=prompt,contract=contract,decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),
        card_supported=False,client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),
        run_dir=tmp_path,timeout_seconds=60,recovery_budget=RecoveryBudget(900,lambda:900))
    assert len(calls)==(1 if abstain else 2)
    packet=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
    assert bool(packet['relations']) is (not abstain)
    if not abstain:assert calls[1]['timeout_seconds']<=45
