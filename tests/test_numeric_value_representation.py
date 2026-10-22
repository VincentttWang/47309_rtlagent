"""Value units and transport, independent of task identifiers or prose grammar."""
import copy
import json

import pytest

from fpga_agent.public_relations import reading_relations
from fpga_agent.test_scenarios import decode_value_representation
from fpga_agent.read_router import parse_reading_payload
from test_vector_relation_entry import fixture


@pytest.mark.parametrize('width',[2,7,12,31,128])
@pytest.mark.parametrize('value',[0,1])
def test_integer_and_fill_do_not_share_a_numeric_unit(width,value):
    assert decode_value_representation(dict(encoding='whole_value',value=value),width)==value
    assert decode_value_representation(dict(encoding='bit_fill',value=value),width)==((1<<width)-1)*value


@pytest.mark.parametrize('bad',[
    {'encoding':'bit_fill','value':2},{'encoding':'whole_value','value':256},
    {'encoding':'whole_value','value':-1},{'encoding':'whole_value','value':True},
    {'encoding':'whole_value','value':'one'},{'encoding':'infer_from_width','value':8},
    {'encoding':'bit_fill','value':1,'default':True}, {'value':1}])
def test_no_inferred_scope_overflow_or_extra_fields(bad):
    assert decode_value_representation(bad,8) is None


@pytest.mark.parametrize('width,suffix,ascending',[(4,'',False),(8,'_renamed',True),(12,'_third',False)])
@pytest.mark.parametrize('encoding',['whole_value','bit_fill'])
def test_reader_value_scope_binds_to_actual_output_width(width,suffix,ascending,encoding):
    prompt,contract,row=fixture('sticky_event',width,suffix,ascending)
    row['parameters']['reset_value']=dict(encoding=encoding,value=1)
    original=copy.deepcopy(row)
    packet=reading_relations({'behavior_relations':[row]},prompt,contract)
    assert not packet['rejected'] and row==original
    expected=1 if encoding=='whole_value' else (1<<width)-1
    assert packet['relations'][0]['parameters']['reset_value']==expected
    assert packet['value_encodings'][0]['resolved_value']==expected
    assert packet['value_encodings'][0]['semantic_correctness']=='not_proven'
    assert not packet['repair_authorized']


def test_completed_relation_survives_a_truncated_later_summary():
    core=dict(route='direct',behavior='sequential',outputs=[],uncertainties=[],reason='public routing',
              relation_assessment={'status':'extracted'},behavior_relations=[{'kind':'unvalidated_proposal'}])
    text=json.dumps(core)[:-1]+',"requirements":[{"quote":"unfinished'
    value,notes=parse_reading_payload(text)
    assert value==core and notes
    # Malformed required core fields must not be replaced by invented values.
    with pytest.raises(ValueError):parse_reading_payload('{"route":"direct","outputs":[')


@pytest.mark.parametrize('encoding,expected',[('whole_value',1),('bit_fill',255)])
def test_bound_review_decodes_units_without_source_sentence_matching(encoding,expected):
    from fpga_agent.counterexample_review import _validate_bound
    prompt='The public rule in this independently supplied example defines the requested output.'
    packet=dict(witness_id='point',width=8,actual=0,test_expected=expected,
                failure_quote='executed failure',history=[{'phase':'edge','cycles':1,'inputs':{'arbitrary':1}}])
    payload=dict(status='determined',expected=dict(encoding=encoding,value=1),spec_quote=prompt,
                 unresolved=[],explanation='A model semantic proposal, not a deterministic text oracle.')
    result=_validate_bound(payload,packet,prompt)
    assert result['verdict']=='rtl_defect' and int(result['expected'])==expected
    assert result['value_representation']==payload['expected']
