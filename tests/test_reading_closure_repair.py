import copy
import json
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.public_numeric_evidence import binary_tables, priority_examples, priority_witness_expected
from fpga_agent.public_relations import validate_relation
from fpga_agent.read_router import route_public_reading, routing_prompt
from fpga_agent.reading_schema import reading_response_format,public_evidence_catalog,expand_evidence_references
from fpga_agent.reasoning import decide_initial_reasoning
from test_reading_schema import payload, event_row
from test_vector_relation_entry import fixture


def test_source_quote_catalogue_is_per_request_and_preserves_exact_text():
    prompt,c,_=fixture()
    s=reading_response_format(c,routing_prompt(c),public_prompt=prompt)['json_schema']['schema']
    choices=s['properties']['outputs']['items']['properties']['quote']['enum']
    catalog=public_evidence_catalog(prompt)
    assert choices and all(catalog[q] in prompt for q in choices)
    assert expand_evidence_references({'quote':choices[0]},catalog)=={'quote':catalog[choices[0]]}
    assert expand_evidence_references({'quote':'@public:unknown'},catalog)=={'quote':'@public:unknown'}
    other='module TopModule(input a, output b);\nA new public sentence.'
    d=extract_design_contract(other)
    t=reading_response_format(d,routing_prompt(d),public_prompt=other)['json_schema']['schema']
    assert all(public_evidence_catalog(other)[q] in other for q in t['properties']['outputs']['items']['properties']['quote']['enum'])
    legacy=reading_response_format(c,routing_prompt(c))['json_schema']['schema']
    assert 'enum' not in legacy['properties']['outputs']['items']['properties']['quote']


@pytest.mark.parametrize('bad_core',[False,True])
def test_patch_timeout_keeps_core_or_independently_valid_relation(tmp_path,bad_core):
    prompt,c,row=fixture('sticky_event');row=event_row(row,c)
    value=payload(prompt,c,row)
    if bad_core:value['outputs'][0]['quote']='not source evidence'
    else:value['behavior_relations']=[]  # Claimed extraction without a relation.
    calls=[]
    def generate(**kw):
        calls.append(kw)
        if len(calls)>1:raise TimeoutError('patch timeout')
        return GenerationResponse(json.dumps(value),'local',.1,'stop')
    _,route,_=route_public_reading(prompt=prompt,contract=c,
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==(2 if bad_core else 1)
    if bad_core:
        patch_props=calls[1]['response_format']['json_schema']['schema']['properties']
        assert 'route' not in patch_props and 'requirements' not in patch_props
        assert route=='script'
        saved=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
        assert len(saved['relations'])==1 and not saved['repair_authorized']
    else:
        assert route=='direct'
        saved=json.loads((tmp_path/'reading.json').read_text())
        assert saved['relation_recovery_skipped'].startswith('no relation payload')


def table_prompt(values):
    return 'First | Second | Third | Result\n'+''.join(
        f'{i>>2&1} | {i>>1&1} | {i&1} | {values[i]}\n' for i in reversed(range(8)))


def test_complete_table_constrains_model_relation_without_rule_name():
    prompt,c,row=fixture('cell_update')
    values=[(i>>2&1)^(i&1) for i in range(8)]
    prompt+='\n'+table_prompt(values)
    row['parameters']['table']=values;row['quotes']=[prompt.split('\n')[1]]
    assert binary_tables(prompt)[0]['table']==values
    validate_relation(row,prompt,c)
    row['parameters']['table']=[(i>>2&1)^(i>>1&1)^(i&1) for i in range(8)]
    with pytest.raises(ValueError,match='contradicts complete public binary table'):
        validate_relation(row,prompt,c)
    assert not binary_tables(table_prompt(values).replace('0 | 0 | 0 | 0','0 | 0 | 1 | 0'))


def test_discriminating_example_constrains_direction_not_empty_case():
    prompt="""module TopModule(input [7:0] request,output [2:0] index);
Build a priority encoder. For example an input 8'b10010000 would output 3'd4.
"""
    assert priority_examples(prompt)[0]['compatible_numeric_priority_directions']==['lowest']
    packet=dict(output='index',history=[dict(phase='settled',inputs={'request':144})])
    assert priority_witness_expected(prompt,packet)==4
    packet['history'][-1]['inputs']['request']=15
    assert priority_witness_expected(prompt,packet) is None  # no extrapolation
    packet['history'][-1]['inputs']['request']=0
    assert priority_witness_expected(prompt,packet) is None
    changed=prompt.replace("3'd4","3'd7")
    packet['history'][-1]['inputs']['request']=144
    assert priority_witness_expected(changed,packet)==7
    assert priority_witness_expected(changed.replace('[7:0]','[3:0]'),packet) is None
    assert priority_witness_expected(prompt+"Input 8'b10010000 would output 3'd7.",packet) is None


def test_stream_deadline_can_salvage_parseable_core_without_faking_completion():
    from fpga_agent.read_router import _reading_generate
    from fpga_agent.llm import GenerationTimeoutError
    value=dict(route='direct',behavior='combinational',outputs=[],uncertainties=[],reason='provisional')
    partial=GenerationResponse(json.dumps(value),'local',60,'timeout')
    def generate(**kwargs):
        assert kwargs['stream'] is True
        raise GenerationTimeoutError('deadline',partial)
    result=_reading_generate(SimpleNamespace(generate=generate),model='local')
    assert result.finish_reason=='timeout' and result.text==partial.text
    partial=GenerationResponse('{"route":','local',60,'timeout')
    with pytest.raises(GenerationTimeoutError):
        _reading_generate(SimpleNamespace(generate=generate),model='local')
