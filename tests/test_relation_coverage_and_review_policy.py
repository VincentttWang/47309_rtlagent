"""Coverage is observable evidence, not a family label or model certificate."""
import copy
import hashlib
import json
import urllib.error
from types import SimpleNamespace

import pytest

from fpga_agent.behavior_coverage import comparison_scope
from fpga_agent.counterexample_review import CounterexampleReviewBudget, review_counterexample
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.public_binary_matrix import explicit_binary_matrix
from fpga_agent.public_relations import reading_relations, validate_relation
from fpga_agent.read_router import route_public_reading
from fpga_agent.reasoning import decide_initial_reasoning
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.state_relations import compile_state_machine, state_machine_scenarios
from fpga_agent.verilog_eval import PublicRTLTask
from test_public_matrix_bindings import matrix
from test_state_relation_bridge import external
from test_synthesis_scheduling import stages, files, TASK, TOOLS, WRONG


@pytest.mark.parametrize('name', ['q', 'stored_value', 'result'])
@pytest.mark.parametrize('bounds', ['[3:0]', '[0:3]', '[7:4]'])
def test_output_comparisons_do_not_claim_other_ports_or_all_timing(name, bounds):
    prompt=f'module TopModule(input clk,input d,output {bounds} {name},output carry);'
    contract=extract_design_contract(prompt)
    scope=comparison_scope(f'if ({name} !== expected) $finish; '
        '// carry === expected\n $display("carry !== expected");',contract)
    expected=list(range(4,8)) if bounds=='[7:4]' else list(range(4))
    assert scope['output_comparisons'][name]['compared_bits']==expected
    assert scope['outputs_without_identified_comparison']==['carry']
    assert scope['whole_spec_coverage']=='not_proven'


def test_dynamic_bit_comparison_is_not_full_vector_coverage():
    contract=extract_design_contract('module TopModule(input a,output [7:0] q);')
    scope=comparison_scope('if(q[j] !== expected) $finish;',contract)
    assert scope['output_comparisons']['q']['compared_bits']==[]
    assert scope['output_comparisons']['q']['dynamic_selection']


@pytest.mark.parametrize('width',[2,3,4,6])
@pytest.mark.parametrize('swap',[False,True])
@pytest.mark.parametrize('ordinal',[False,True])
def test_matrix_cell_evidence_roundtrips_physical_inputs(width,swap,ordinal):
    prompt, expected=matrix(width,'payload','answer',list(range(width+2,2,-1))
        if not ordinal else list(reversed(range(width))),ordinal=ordinal,swap=swap,order=1)
    evidence={}
    result=explicit_binary_matrix(extract_design_contract(prompt),prompt,evidence=evidence)
    assert result[2]==expected
    assert len(evidence['cells'])==1<<width
    for cell in evidence['cells']:
        assert cell['inputs']=={'payload':cell['input_value']}
        assert cell['expected']==expected[cell['input_value']]
        assert cell['care']==(cell['expected'] is not None)
    assert evidence['public_indices_verified'] is not ordinal
    assert (evidence['mapping_obligation']=='none') is not ordinal


@pytest.mark.parametrize('action',['unknown','test_defect','rtl_defect'])
def test_nontransient_results_not_repeated_by_recovery(tmp_path,action):
    ledger=CounterexampleReviewBudget();calls=[]
    def provider(*args):
        calls.append(args)
        return dict(status=action,diagnostics=['evidence'],reason='disputed_interpretation')
    evidence=dict(candidate_sha256='dut',failure=dict(category='functional_mismatch',diagnostics=['fail']))
    for i in range(3):
        result=ledger.review(provider,evidence,'test','public',tmp_path/str(i),60)
    assert len(calls)==1 and result['retry_policy']['action']=='reuse_no_new_call'


def test_timeout_retry_shares_original_time_and_attempt_limits(tmp_path,monkeypatch):
    import fpga_agent.counterexample_review as module
    now=[0.0];calls=[]
    monkeypatch.setattr(module.time,'monotonic',lambda:now[0])
    def provider(*args):
        calls.append(args[-1]);now[0]+=30
        return dict(status='unknown',reason='GenerationTimeoutError',diagnostics=[])
    ledger=CounterexampleReviewBudget()
    e=dict(candidate_sha256='dut',failure=dict(category='functional_mismatch',diagnostics=['fail']))
    for i in range(4):ledger.review(provider,e,'test','public',tmp_path/str(i),60)
    assert calls==[60,30]
    assert ledger.entries[next(iter(ledger.entries))]['elapsed']==60


def test_transient_retry_can_succeed_without_replacing_reviewer_with_votes(tmp_path):
    ledger=CounterexampleReviewBudget();calls=[]
    def provider(*args):
        calls.append(args)
        return (dict(status='unknown',reason='ConnectionError') if len(calls)==1 else
                dict(status='rtl_defect',diagnostics=['independently corroborated executed point']))
    e=dict(candidate_sha256='dut',failure=dict(category='functional_mismatch',diagnostics=['fail']))
    ledger.review(provider,e,'test','public',tmp_path/'a',60)
    result=ledger.review(provider,e,'test','public',tmp_path/'b',60)
    assert len(calls)==2 and result['status']=='rtl_defect'
    ledger.review(provider,e,'test','public',tmp_path/'c',60)
    assert len(calls)==2


@pytest.mark.parametrize('changed',['candidate','test','prompt','diagnostic','mapping'])
def test_new_evidence_has_a_new_review_identity(tmp_path,changed):
    ledger=CounterexampleReviewBudget();calls=[]
    def provider(*args):calls.append(args);return dict(status='unknown',reason='not_grounded')
    e=dict(candidate_sha256='dut',failure=dict(category='functional_mismatch',diagnostics=['fail']))
    ledger.review(provider,e,'test','public',tmp_path/'a',60)
    e=copy.deepcopy(e);test='test';prompt='public'
    if changed=='candidate':e['candidate_sha256']='new'
    if changed=='test':test='new test'
    if changed=='prompt':prompt='new public'
    if changed=='diagnostic':e['failure']['diagnostics']=['another point']
    if changed=='mapping':e['public_mapping_context']={'mapping_basis':'new proposal'}
    ledger.review(provider,e,test,prompt,tmp_path/'b',60)
    assert len(calls)==2


@pytest.mark.parametrize('malformed',[False,True])
def test_same_reading_call_records_extraction_and_rejection_without_poisoning_route(tmp_path,malformed):
    prompt,row=external();calls=[]
    if malformed:row['quotes']=['not public']
    reading=dict(route='direct',behavior='combinational',uncertainties=[],reason='External state supplied.',
        outputs=[dict(name=n,timing='current_inputs',quote=prompt.splitlines()[-1],explanation='Public relation.')
                 for n in ('future','flag')],behavior_relations=[row],
        relation_assessment=dict(status='extracted',quotes=[prompt.splitlines()[-1]],reason='Public transitions.'))
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(reading),'local',0,'stop')
    route_public_reading(prompt=prompt,contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    assert len(calls)==(2 if malformed else 1)
    assert 'PROGRAM CHECK INVENTORY' in calls[0]['messages'][1]['content']
    report=json.loads((tmp_path/'reading_relation_entry.json').read_text())
    assert report['accepted_relations']==(0 if malformed else 1)
    assert bool(report['extraction_errors']) is malformed
    assert report['repair_authorized'] is False
    assert json.loads((tmp_path/'reading.json').read_text())['status']=='selected'


def test_partial_state_outputs_are_observations_not_fabricated_defaults(tmp_path):
    prompt,row=external();prompt=prompt.replace(' - output flag',' - output other\n - output flag')
    contract=extract_design_contract(prompt)
    m=compile_state_machine(row['signals'],row['parameters'],contract)
    scenarios=state_machine_scenarios(m,contract,row['quotes'])
    assert all('other' not in s['expect'] for t in scenarios['traces'] for s in t['steps'])
    assert 'Outputs without observations: other' in scenarios['limitations']
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No additional call')),
        model='local',run_dir=tmp_path,timeout_seconds=0,max_tokens=2048,seed=0,reading_relation_rows=[row])
    assert result.accepted and not result.repair_eligible


def test_relation_rejections_explain_missing_evidence_instead_of_generic_invalid():
    prompt,row=external();row.pop('quotes')
    packet=reading_relations({'behavior_relations':[row]},prompt,extract_design_contract(prompt))
    assert packet['relations']==[]
    assert 'public excerpts required' in packet['rejected'][0]


def test_only_interface_facts_are_filled_for_omitted_input_domains():
    prompt,row=external();row['parameters'].pop('inputs')
    relation=validate_relation(row,prompt,extract_design_contract(prompt))
    assert relation.parameters['inputs']==['request']
    assert relation.source=='model_reading_unconfirmed'
    row['parameters']['inputs']=[]
    assert reading_relations({'behavior_relations':[row]},prompt,extract_design_contract(prompt))['rejected']


def test_reused_mapping_metadata_cannot_carry_old_authority_into_parse_failure():
    prompt,_=matrix(4,'x','f',[3,2,1,0]);evidence={}
    assert explicit_binary_matrix(extract_design_contract(prompt),prompt,evidence=evidence)
    assert evidence['public_indices_verified']
    assert explicit_binary_matrix(extract_design_contract(prompt),'no table',evidence=evidence) is None
    assert 'public_indices_verified' not in evidence


@pytest.mark.parametrize('status,retryable',[(400,False),(401,False),(403,False),(408,True),
                                            (429,True),(500,True),(503,True)])
def test_wrapped_backend_failure_is_unknown_not_a_design_error(tmp_path,status,retryable):
    def generate(**kwargs):
        try:
            raise urllib.error.HTTPError('http://localhost/v1',status,'backend',{},None)
        except urllib.error.HTTPError as error:
            raise RuntimeError('Local model server returned HTTP error') from error
    source='module test; endmodule'
    evidence=dict(test_sha256=hashlib.sha256(source.encode()).hexdigest(),
                  failure=dict(category='functional_mismatch',diagnostics=['failure']))
    result=review_counterexample(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen','public specification'),evidence=evidence,
        test_source=source,run_dir=tmp_path,timeout_seconds=60)
    assert result['status']=='unknown' and result['retryable'] is retryable
    assert result['http_status']==status


def test_controller_recovery_does_not_reset_identical_witness_retry_allowance(tmp_path,stages):
    from pathlib import Path
    from fpga_agent.controller import ControllerConfig, run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    rtl,tb=files(tmp_path,WRONG);reviews=[];recoveries=[]
    def review(*args):
        reviews.append(args)
        return dict(status='unknown',reason='GenerationTimeoutError',diagnostics=[])
    def recover(directory,*args):
        recoveries.append(directory);directory.mkdir(parents=True,exist_ok=True)
        copied=directory/'self_test.sv';copied.write_bytes(tb.read_bytes())
        return copied,False
    result=run_controller(task=TASK,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(max_rounds=4,total_timeout_seconds=900),
        knowledge_base=VivadoKnowledgeBase([]),self_testbench_file=tb,
        self_test_repair_eligible=False,require_behavioral_verification=True,
        counterexample_review_provider=review,test_recovery_provider=recover)
    # Identical candidate/test cannot gain evidence by repeating EDA recovery.
    assert len(recoveries)==1 and len(reviews)==1
    assert not result['passed']
    assert Path(result['best_candidate_file']).read_text()==WRONG
    packets=[json.loads(p.read_text()) for p in (tmp_path/'controller').rglob('managed_result.json')]
    assert sum(p['retry_policy']['action']=='reuse_no_new_call' for p in packets)==0


@pytest.mark.parametrize('finish,retryable',[('timeout',True),('length',False)])
def test_incomplete_review_response_distinguishes_timeout_from_capacity(tmp_path,finish,retryable):
    source='module test; endmodule'
    evidence=dict(test_sha256=hashlib.sha256(source.encode()).hexdigest(),
                  failure=dict(category='functional_mismatch',diagnostics=['failure']))
    result=review_counterexample(client=SimpleNamespace(generate=lambda **kw:
        GenerationResponse('{','local',0,finish)),model='local',task=PublicRTLTask('unseen','public'),
        evidence=evidence,test_source=source,run_dir=tmp_path,timeout_seconds=60)
    assert result['status']=='unknown' and result['retryable'] is retryable
