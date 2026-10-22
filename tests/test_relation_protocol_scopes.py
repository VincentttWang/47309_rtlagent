"""Independent relation contracts must not leak fields into one another."""
import copy

import pytest

jsonschema=pytest.importorskip('jsonschema')
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_relations import validate_relation
from fpga_agent.read_router import relation_capabilities,relation_patch_prompt,routing_prompt
from fpga_agent.reading_schema import counter_alternatives
from fpga_agent.reading_schema import vector_alternatives
from fpga_agent.vector_relations import vector_scenarios


@pytest.mark.parametrize('width,suffix,enable',[(4,'',False),(12,'_other',True)])
def test_counter_decoder_and_executor_agree_without_vector_fields(width,suffix,enable):
    clk='beat'+suffix;reset='restart'+suffix;out='position'+suffix;ena='advance'+suffix
    prompt=f'module TopModule(input {clk},input {reset},'+(f'input {ena},' if enable else '')+f'output [{width-1}:0] {out});\n'
    prompt+=f'All sequential logic uses the negative edge of {clk}. {reset} is active-low synchronous reset.'
    c=extract_design_contract(prompt);schemas=counter_alternatives(c)
    assert len(schemas)==1
    row=dict(kind='counter',signals=dict(clock=clk,reset=reset,output=out),quotes=[prompt],
             parameters=dict(lower=3,upper=12,step=-1,reset_value=7))
    if enable:
        row['signals']['enable']=ena;row['parameters'].update(enable_value=0,reset_priority='reset')
    jsonschema.validate(row,schemas[0])
    assert validate_relation(row,prompt,c).parameters['step']==-1
    for field,value in [('event',{'clock_edge':'negedge'}),('reset_value',{'encoding':'whole_value','value':7}),('priority',['reset','update'])]:
        invalid=copy.deepcopy(row);invalid['parameters'][field]=value
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(invalid,schemas[0])
    assert relation_capabilities(c) in routing_prompt(c)
    patch=relation_patch_prompt(c,['relation_assessment','behavior_relations'])
    assert relation_capabilities(c) in patch
    assert 'Complete routing fields first' not in patch


def test_counter_schema_does_not_silently_ignore_extra_public_data():
    prompt='module TopModule(input clk,reset,input [3:0] incoming,output [7:0] result);\n'
    prompt+='All sequential logic uses the positive edge of clk. reset is active-high synchronous reset.'
    assert not counter_alternatives(extract_design_contract(prompt))


@pytest.mark.parametrize('width,active,suffix',[(5,0,'_a'),(13,1,'_b')])
def test_conditional_transformed_load_is_orthogonal_to_hold_mode(width,active,suffix):
    # Unit-level API/execution regression, NOT a claim about model extraction.
    clk='beat'+suffix;load='replace'+suffix;data='parcel'+suffix;out='stored'+suffix
    prompt=f'module TopModule(input {clk},input {load},input [{width-1}:0] {data},output [{width-1}:0] {out});\n'
    prompt+=f'All sequential logic uses the positive edge of {clk}. No reset is present.'
    c=extract_design_contract(prompt)
    row=dict(kind='vector_modes',signals=dict(clock=clk,load=load,data=data,output=out),quotes=[prompt],
        parameters=dict(event=dict(clock_edge='posedge'),priority=['load','update'],load_active=active,
            modes=[dict(code=0,operation='hold',distance=0)],load_expression=f'{data} ^ 5'))
    schemas=vector_alternatives(c,{'vector_modes'})
    assert any(not list(jsonschema.Draft7Validator(s).iter_errors(row)) for s in schemas)
    history=vector_scenarios(validate_relation(row,prompt,c),c)
    for trace in history['traces']:
        previous=None
        for step in trace['steps']:
            answer=step['expect'].get(out)
            if step['inputs'][load]==active:
                assert answer==(step['inputs'][data]^5)&((1<<width)-1)
            else:
                assert previous is not None and answer==previous
            previous=answer
