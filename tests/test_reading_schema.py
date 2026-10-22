"""Grammar acceptance != interpretation correctness; test both boundaries."""
import copy
import json
from types import SimpleNamespace

import pytest

jsonschema=pytest.importorskip('jsonschema',reason='install tests/requirements.txt for development schema checks')

from fpga_agent.reading_schema import reading_response_format,vector_alternatives,integer
from fpga_agent.read_router import routing_prompt,route_public_reading
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.reasoning import decide_initial_reasoning
from fpga_agent.public_relations import validate_relation
from test_vector_relation_entry import fixture


def payload(prompt,contract,row=None,status=None):
    ports=[p.name for p in contract.ports if p.direction=='output']
    return dict(route='direct',behavior='sequential' if contract.clock_ports else 'combinational',
        outputs=[dict(name=name,timing='stored' if contract.clock_ports else 'current_inputs',quote=prompt,explanation='Public behavior') for name in ports],
        uncertainties=[],reason='Public interpretation',requirements=[],interface_conflicts=[],
        relation_assessment=dict(status=status or ('extracted' if row else 'uncertain'),quotes=[prompt],reason='Interpretation, not proof'),
        behavior_relations=[row] if row else [])


def event_row(row,contract):
    row=copy.deepcopy(row)
    if 'clock' in row['signals']:
        event=dict(clock_edge=contract.clock_edge)
        if 'reset' in row['signals']:event.update(reset_style=contract.reset_style,reset_polarity=contract.reset_polarity)
        row['parameters']['event']=event
    if 'reset_value' in row['parameters']:
        row['parameters']['reset_value']=dict(encoding='whole_value',value=row['parameters']['reset_value'])
    return row


@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
@pytest.mark.parametrize('width,rename,ascending',[(4,'',False),(8,'_new',True),(12,'_bus',False)])
def test_complete_public_bindings_and_unknown_exit_are_representable(kind,width,rename,ascending):
    prompt,c,row=fixture(kind,width,rename,ascending);row=event_row(row,c)
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(payload(prompt,c,row),schema)
    jsonschema.validate(payload(prompt,c,status='uncertain'),schema)
    jsonschema.validate(payload(prompt,c,status='not_representable'),schema)
    validate_relation(row,prompt,c)


@pytest.mark.parametrize('mutate',[
    lambda r:r['signals'].pop('clock'),
    lambda r:r['signals'].update(data='private_signal'),
    lambda r:r['signals'].update(selector=r['signals']['data']),
    lambda r:r.update(kind='invented_kind'),
    lambda r:r['parameters'].update(load_active=None),
    lambda r:r['parameters'].update(load_active='data'),
    lambda r:r['parameters'].pop('event'),
    lambda r:r['parameters']['modes'][0].update(distance='0|1'),
])
def test_grammar_rejects_original_protocol_failures(mutate):
    prompt,c,row=fixture();row=event_row(row,c);mutate(row)
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate(payload(prompt,c,row),schema)


def test_typed_capture_can_still_be_semantically_wrong_and_has_no_authority():
    prompt,c,row=fixture('sticky_event');row=event_row(row,c)
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    row['parameters']['from']='0|1'
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate(payload(prompt,c,row),schema)
    row['parameters'].update({'from':1,'to':0})
    # A grammar cannot prove the direction from prose. Do NOT call this a
    # semantic check or promote this relation to literal-oracle authority.
    jsonschema.validate(payload(prompt,c,row),schema)
    accepted=validate_relation(row,prompt,c).to_dict()
    assert not accepted['repair_authorized'] and accepted['semantic_correctness']=='not_proven'


def test_existing_fsm_representation_is_not_removed():
    prompt=('module TopModule(input clk,reset,request,output flag);\n'
        'Use two states on the positive edge of clk. Reset is active high synchronous.')
    c=extract_design_contract(prompt)
    row=dict(kind='state_machine',signals=dict(clock='clk',reset='reset'),parameters={},quotes=[prompt])
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    jsonschema.validate(payload(prompt,c,row),schema)


def test_schema_remains_valid_with_missing_public_interface():
    c=extract_design_contract('Implement the design.')
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    jsonschema.Draft202012Validator.check_schema(schema)


def test_decoder_bounds_are_omitted_not_clamped():
    assert integer(0, 512) == dict(type='integer', minimum=0, maximum=512)
    assert integer(0, (1 << 53)-1)['maximum'] == (1 << 53)-1
    assert integer(0, 1 << 53) == dict(type='integer', minimum=0)
    assert integer(-(1 << 100), 5) == dict(type='integer', maximum=5)


@pytest.mark.parametrize('width', [53, 54, 63, 64, 100, 512])
def test_wide_reset_values_keep_full_range_and_exact_runtime_validation(width):
    prompt,c,row=fixture('galois_feedback',width=width)
    row=event_row(row,c)
    schema=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    def check_bounds(node):
        if isinstance(node,dict):
            for key,value in node.items():
                if key in ('minimum','maximum'):assert abs(value) <= (1 << 53)-1
                check_bounds(value)
        elif isinstance(node,list):
            for value in node:check_bounds(value)
    check_bounds(schema)
    # Full-width constants must remain representable, not silently clipped.
    row['parameters']['reset_value']=dict(encoding='whole_value',value=(1 << width)-1)
    jsonschema.validate(payload(prompt,c,row),schema)
    validate_relation(row,prompt,c)
    for invalid in [-1, 1 << width, True, '0']:
        row['parameters']['reset_value']=dict(encoding='whole_value',value=invalid)
        with pytest.raises(ValueError):validate_relation(row,prompt,c)


def test_no_duplicate_public_role_assignment_is_in_grammar():
    _,c,_=fixture()
    choices=vector_alternatives(c)
    assert choices
    for choice in choices:
        bindings=choice['properties']['signals']['properties']
        names=[v['enum'][0] for v in bindings.values()]
        assert len(names)==len(set(names))==len(c.ports)


def test_backend_rejection_is_reported_without_extra_request_or_unconstrained_retry(tmp_path,monkeypatch):
    monkeypatch.delenv('READING_OUTPUT_FORMAT',raising=False)
    prompt,c,_=fixture();calls=[]
    def reject(**kwargs):
        calls.append(kwargs)
        raise RuntimeError('HTTP 400 json_schema not supported')
    decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2)
    route_public_reading(prompt=prompt,contract=c,decision=decision,card_supported=False,
        client=SimpleNamespace(generate=reject),config=SimpleNamespace(model='local',reading_max_tokens=4096,seed=0),
        run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==1 and calls[0]['response_format']['type']=='json_schema'
    result=json.loads((tmp_path/'reading.json').read_text())
    assert result['status'] not in {'selected','passed'}
    assert result['reading_output_format']=='json_schema'
    assert 'not supported' in result['error']
