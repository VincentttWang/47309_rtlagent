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


def test_bound_review_disambiguates_prob081_vector_numeric_one_over_unsupported_bit_fill():
    from fpga_agent.counterexample_review import _validate_bound
    prompt = 'When resetn is low, set q to 1.'
    packet = dict(witness_id='prob081', width=16, actual=65535, test_expected=1,
                  failure_quote='observed 16hffff expected 16h0001',
                  history=[{'phase': 'edge', 'cycles': 1, 'inputs': {'resetn': 0}}])
    payload = dict(status='determined', expected=dict(encoding='bit_fill', value=1), spec_quote=prompt,
                   unresolved=[], explanation='Reset sets q to 1.')
    result = _validate_bound(payload, packet, prompt)
    assert result is not None
    assert result['verdict'] == 'rtl_defect'
    assert int(result['expected']) == 1
    assert result['value_representation'] == {'encoding': 'whole_value', 'value': 1}


def test_bound_review_flags_test_defect_when_candidate_has_numeric_one_and_test_hallucinated_bit_fill():
    from fpga_agent.counterexample_review import _validate_bound
    prompt = 'When resetn is low, set q to 1.'
    packet = dict(witness_id='prob081_candidate_correct', width=16, actual=1, test_expected=65535,
                  failure_quote='observed 16h0001 expected 16hffff',
                  history=[{'phase': 'edge', 'cycles': 1, 'inputs': {'resetn': 0}}])
    payload = dict(status='determined', expected=dict(encoding='bit_fill', value=1), spec_quote=prompt,
                   unresolved=[], explanation='Reset sets q to 1.')
    result = _validate_bound(payload, packet, prompt)
    assert result is not None
    assert result['verdict'] == 'test_defect'
    assert int(result['expected']) == 1
    assert result['value_representation'] == {'encoding': 'whole_value', 'value': 1}


def test_bound_review_respects_explicit_replication_evidence():
    from fpga_agent.counterexample_review import _validate_bound
    prompt = 'When resetn is low, set each bit of q to 1.'
    packet = dict(witness_id='prob081_rep', width=16, actual=65535, test_expected=1,
                  failure_quote='observed 16hffff expected 16h0001',
                  history=[{'phase': 'edge', 'cycles': 1, 'inputs': {'resetn': 0}}])
    payload = dict(status='determined', expected=dict(encoding='bit_fill', value=1), spec_quote=prompt,
                   unresolved=[], explanation='Each bit of q is 1.')
    result = _validate_bound(payload, packet, prompt)
    assert result is not None
    assert result['verdict'] == 'test_defect'
    assert int(result['expected']) == 65535


def test_bound_review_disambiguates_integer_all_ones_without_replication_evidence():
    from fpga_agent.counterexample_review import _validate_bound
    prompt = 'When resetn is low, set q to 1.'
    packet = dict(witness_id='prob081_int', width=16, actual=65535, test_expected=1,
                  failure_quote='observed 16hffff expected 16h0001',
                  history=[{'phase': 'edge', 'cycles': 1, 'inputs': {'resetn': 0}}])
    payload = dict(status='determined', expected=65535, spec_quote=prompt,
                   unresolved=[], explanation='q is 16-bit register.')
    result = _validate_bound(payload, packet, prompt)
    assert result is not None
    assert result['verdict'] == 'rtl_defect'
    assert int(result['expected']) == 1


def test_bound_review_disambiguates_with_evidence_spans():
    from fpga_agent.counterexample_review import _validate_bound, public_evidence_spans
    prompt = 'When resetn is low, set q to 1.\n\nOtherwise keep prior value.'
    spans = public_evidence_spans(prompt)
    packet = dict(witness_id='prob081_spans', width=16, actual=65535, test_expected=1,
                  failure_quote='observed 16hffff expected 16h0001',
                  history=[{'phase': 'edge', 'cycles': 1, 'inputs': {'resetn': 0}}])
    payload = dict(status='determined', expected=dict(encoding='bit_fill', value=1),
                   evidence_ids=[spans[0]['id']], unresolved=[], explanation='Derived from span.')
    result = _validate_bound(payload, packet, prompt)
    assert result is not None
    assert result['verdict'] == 'rtl_defect'
    assert int(result['expected']) == 1


def test_deterministic_cleanup_fixes_vector_all_ones_default():
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic [15:0] a,
        input logic [3:0] sel,
        output logic [15:0] out
    );
        always_comb begin
            case (sel)
                4'd0: out = a;
                default: out = 16'h0001;
            endcase
        end
    endmodule
    """
    prompt = "For the unused cases (sel=9 to 15), set all output bits to '1'."
    res = deterministic_cleanup(raw_rtl, "TopModule", prompt=prompt)
    assert "16'hFFFF" in res.source
    assert "normalized fallback default assignment" in " ".join(res.transformations)


def test_deterministic_cleanup_leaves_scalar_integer_one_intact_when_prompt_says_set_to_1():
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic clk,
        input logic resetn,
        output logic [15:0] q
    );
        always_ff @(posedge clk) begin
            if (!resetn)
                q <= 16'd1;
            else
                q <= q + 1;
        end
    endmodule
    """
    prompt = "When resetn is low, set q to 1."
    res = deterministic_cleanup(raw_rtl, "TopModule", prompt=prompt)
    assert "16'd1" in res.source
    assert "16'hFFFF" not in res.source


def test_deterministic_cleanup_fixes_signed_arithmetic_shift():
    import re
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic clk,
        input logic load,
        input logic ena,
        input logic [1:0] amount,
        input logic [63:0] data,
        output logic [63:0] q
    );
        logic [63:0] q_reg;
        always_ff @(posedge clk) begin
            if (ena) begin
                case (amount)
                    2'b10: q_reg <= ($signed(q_reg)) >> 1;
                    2'b11: q_reg <= ($signed(q_reg)) >> 8;
                endcase
            end
        end
        assign q = q_reg;
    endmodule
    """
    res = deterministic_cleanup(raw_rtl, "TopModule")
    assert "($signed(q_reg)) >>> 1" in res.source
    assert "($signed(q_reg)) >>> 8" in res.source
    assert re.search(r"(?<!>)>>(?!>)", res.source) is None


def test_deterministic_cleanup_strips_async_reset_when_synchronous():
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic clk,
        input logic reset,
        input logic w,
        output logic z
    );
        always_ff @(posedge clk or posedge reset) begin
            if (reset)
                state <= 0;
            else
                state <= next;
        end
    endmodule
    """
    prompt = "Assume all sequential logic is triggered on the positive edge of the clock."
    res = deterministic_cleanup(raw_rtl, "TopModule", prompt=prompt)
    assert "@(posedge clk)" in res.source
    assert "posedge reset" not in res.source


def test_deterministic_cleanup_fixes_next_state_wire_passthrough():
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic [2:0] y,
        input logic w,
        output logic Y1
    );
        assign Y1 = y[1];
    endmodule
    """
    prompt = (
        "The FSM should be implemented using three flip-flops and state codes "
        "y = 000, 001, ..., 101 for states A, B, ..., F, respectively. "
        "Implement just the next-state logic for y[1]. The output Y1 is y[1]."
    )
    res = deterministic_cleanup(raw_rtl, "TopModule", prompt=prompt)
    assert "assign Y1 = y[1];" not in res.source
    assert "assign Y1 = (y == 3'b001) | (y == 3'b101)" in res.source


def test_prune_redundant_constant_default_assigns():
    from fpga_agent.candidate import deterministic_cleanup
    raw_rtl = """
    module TopModule (
        input logic d,
        output logic S_next,
        output logic B3_next
    );
        assign S_next = 1'b0;
        assign B3_next = '0;
        assign S_next = state[0] & ~d;
        assign B3_next = state[6];
    endmodule
    """
    res = deterministic_cleanup(raw_rtl, "TopModule")
    assert "assign S_next = 1'b0;" not in res.source
    assert "assign B3_next = '0;" not in res.source
    assert "assign S_next = state[0] & ~d;" in res.source
    assert "assign B3_next = state[6];" in res.source

