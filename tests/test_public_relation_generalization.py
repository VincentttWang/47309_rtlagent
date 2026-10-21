import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse, GenerationTimeoutError
from fpga_agent.public_binary_matrix import explicit_binary_matrix
from fpga_agent.sampled_relations import sampled_assignments, audit_sampled_relations
from fpga_agent.self_test import _karnaugh_map_testbench, generate_public_self_test
from fpga_agent.verilog_eval import PublicRTLTask


def matrix_prompt(names=('p','r','s'),columns=('1','0'),rows=('11','00','10','01')):
    prompt='Implement TopModule.\n'+''.join(' - input '+n+'\n' for n in names)+' - output answer\n'
    prompt+='Implement this explicitly labelled binary matrix.\n       '+names[0]+'\n'
    prompt+=names[1]+names[2]+'   '+' '.join(columns)+'\n'
    for row in rows:
        cells=[str((int(row,2)^int(c,2)).bit_count()%2) for c in columns]
        prompt+=row+' | '+' | '.join(cells)+' |\n'
    return prompt


@pytest.mark.parametrize('names',[('p','r','s'),('alpha','beta','gamma')])
@pytest.mark.parametrize('columns',[('1','0'),('0','1')])
def test_matrix_uses_literal_axes_not_port_names_or_gray_assumptions(names,columns):
    prompt=matrix_prompt(names,columns)
    parsed=explicit_binary_matrix(extract_design_contract(prompt),prompt)
    assert parsed is not None and len(parsed[2])==8
    assert parsed[2]=={i:i.bit_count()%2 for i in range(8)}
    source=_karnaugh_map_testbench(extract_design_contract(prompt),prompt)
    assert '{'+', '.join(names)+'}' in source
    assert "3'd7: expected = 1'b1" in source
    assert 'module TopModule' not in source  # never emits the DUT solution


@pytest.mark.parametrize('defect',['missing_row','duplicate_column','wrong_label','extra_cell'])
def test_invalid_binary_matrix_abstains(defect):
    p=matrix_prompt()
    if defect=='missing_row':p='\n'.join(p.splitlines()[:-1])
    elif defect=='duplicate_column':p=p.replace('rs   1 0','rs   1 1')
    elif defect=='wrong_label':p=p.replace('rs   1 0','unknown   1 0')
    else:p=p.replace('11 | 1 | 0 |','11 | 1 | 0 | 1 |')
    assert explicit_binary_matrix(extract_design_contract(p),p) is None


def test_four_variable_scalar_matrix_checks_all_cells_with_arbitrary_order():
    p=('Implement TopModule.\n - input u\n - input v\n - input w\n - input z\n - output answer\n'
       'Explicit binary function:\n uv\n wz 10 00 11 01\n'
       '01 | 0 | 1 | 1 | 0 |\n11 | 1 | 0 | 0 | 1 |\n'
       '00 | 0 | 0 | 0 | 0 |\n10 | 1 | 1 | 1 | 1 |\n')
    inputs,output,values=explicit_binary_matrix(extract_design_contract(p),p)
    assert len(values)==16 and values[0b0001]==1 and values[0b1001]==0
    assert output.name=='answer'


def test_matrix_self_test_never_calls_model_or_reads_reference(tmp_path):
    def forbidden(**kw):pytest.fail('Literal public matrix needs no model-written test oracle')
    r=generate_public_self_test(task=PublicRTLTask('unseen',matrix_prompt()),client=SimpleNamespace(generate=forbidden),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=60,seed=0)
    assert r.accepted and r.repair_eligible


STATE_PROMPT=('Implement TopModule.\n - input clk\n - input move\n - input enable\n - input serial\n'
              ' - output word (5 bits)\nOn the positive edge, move updates the word from serial data. '
              'When move is zero and enable is one retain the old word. No reset is specified.')


def state_source(expression='{serial, state[3:0]}'):
    return ('module TopModule(input logic clk,move,enable,serial,output logic [4:0] word); '
        'logic [4:0] state; assign word=state; always_ff @(posedge clk) begin '
        'if(move) begin state <= '+expression+'; end '
        'else if(enable) begin state <= state; end end endmodule')


def relation(expression='{word[3:0], serial}'):
    return dict(output='word',when={'move':1,'enable':0},expression=expression,
        spec_quote='move updates the word from serial data.',
        whole_operation_check='A symbolic five-sample stream must agree with the per-step equation; no initial value is assumed.',
        end_to_end=dict(steps=[dict(move=1,enable=0,serial=x) for x in [1,0,1,1,0]],expression="5'b10110"))


@pytest.mark.parametrize('case',['conflict','correct','disagreement','bad_quote','internal_symbol','incomplete','wrong_frame'])
def test_sampled_updates_are_independent_guarded_and_fallible(tmp_path,case):
    first=relation();second=copy.deepcopy(first)
    source=state_source('{state[3:0], serial}' if case=='correct' else '{serial, state[3:0]}')
    if case=='disagreement':second['expression']='{serial, word[4:1]}'
    if case=='bad_quote':second['spec_quote']='Invented load requirement.'
    if case=='internal_symbol':second['expression']='{state[3:0], serial}'
    if case=='wrong_frame':second['end_to_end']['expression']="5'b01101"
    answers=iter([first,second]);calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps({'relations':[next(answers)]}),'local',0,
                                  'length' if case=='incomplete' else 'stop')
    result=audit_sampled_relations(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen',STATE_PROMPT),source=source,run_dir=tmp_path,timeout_seconds=60,seed=0)
    assert (result['status']=='grounded_model_conflict')==(case=='conflict')
    assert all('logic [4:0] state' not in c['messages'][1]['content'] for c in calls)
    if len(calls)==2:assert calls[0]['messages']==calls[1]['messages']
    if case=='conflict':
        witness=result['evidence'][0]
        assert witness['inputs']['move']==1 and witness['inputs']['enable']==0
        assert witness['actual']!=witness['required']
        assert 'not an executed test' in result['diagnostics'][0]


def test_unsupported_sampled_code_is_not_silently_interpreted():
    contract=extract_design_contract(STATE_PROMPT)
    assert sampled_assignments(state_source(),contract)
    assert not sampled_assignments(state_source().replace('if(move)','if(move && enable)'),contract)
    assert not sampled_assignments(state_source().replace('state <= state;','state <= state; word <= 0;'),contract)


def test_complete_clean_rtl_review_does_not_stack_another_model_review(tmp_path,monkeypatch):
    import fpga_agent.candidate_review as review
    prompt='Implement TopModule(input a, output z). The output z equals input a.'
    source='module TopModule(input a,output z); assign z=a; endmodule';calls=[]
    def generate(**kw):
        calls.append(kw);return GenerationResponse('{"accepted":true,"issues":[]}','local',0,'stop')
    monkeypatch.setattr(review,'audit_output_relations',lambda **kw:pytest.fail('Do not stack a clean verdict'))
    result=review.review_candidate(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen',prompt),source=source,plan={'old_answer':'not supplied'},
        run_dir=tmp_path,timeout_seconds=90,seed=0)
    assert result['status']=='no_conflict_reported' and len(calls)==1
    assert 'old_answer' not in json.dumps(calls[0]['messages'])


def test_unusable_rtl_review_retains_one_relation_recovery(tmp_path,monkeypatch):
    import fpga_agent.candidate_review as review
    calls=[];recoveries=[]
    def generate(**kw):calls.append(kw);return GenerationResponse('bad JSON','local',0,'stop')
    def recover(**kw):recoveries.append(kw);return {'status':'unknown','diagnostics':[]}
    monkeypatch.setattr(review,'audit_output_relations',recover)
    result=review.review_candidate(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen','Implement TopModule(input a,output z).'),
        source='module TopModule(input a,output z); assign z=a; endmodule',plan=None,
        run_dir=tmp_path,timeout_seconds=90,seed=0)
    assert result['status']=='unknown' and len(calls)==len(recoveries)==1


@pytest.mark.parametrize('confirmed',[True,False])
def test_actual_conflict_still_requires_confirmation_without_another_review_cascade(tmp_path,monkeypatch,confirmed):
    import fpga_agent.candidate_review as review
    calls=[];confirmations=[]
    def generate(**kw):calls.append(kw);return GenerationResponse('{}','local',0,'stop')
    monkeypatch.setattr(review,'validate_candidate_verdict',lambda *a:{'status':'grounded_model_conflict',
        'diagnostics':['model claim'],'evidence':[]})
    def confirm(**kw):
        confirmations.append(kw)
        return {'status':'grounded_model_conflict' if confirmed else 'unknown',
                'diagnostics':['corroborated claim'] if confirmed else [],'independent_confirmation':True}
    monkeypatch.setattr(review,'confirm_public_conflicts',confirm)
    monkeypatch.setattr(review,'audit_output_relations',lambda **kw:pytest.fail('No cascade after confirmation'))
    result=review.review_candidate(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen','Implement TopModule(input a,output z).'),
        source='module TopModule(input a,output z); assign z=a; endmodule',plan=None,
        run_dir=tmp_path,timeout_seconds=90,seed=0)
    assert len(calls)==len(confirmations)==1
    assert bool(result['diagnostics'])==confirmed


@pytest.mark.parametrize('source',[
    'module TopModule(input clk,a,output reg z); always @(posedge clk) z<=a; wire hidden; assign hidden=a; endmodule',
    'module TopModule(input a,output z); wire hidden; assign hidden=a; endmodule',
    'module TopModule(input clk,a,output z); reg q; always @(posedge clk) q<=a; assign z=q; endmodule'])
def test_continuous_relation_recovery_never_treats_internal_or_stored_alias_as_comb_output(tmp_path,source):
    from fpga_agent.candidate_review import audit_output_relations
    def forbidden(**kw):pytest.fail('Unsupported relation scope must not call model')
    result=audit_output_relations(client=SimpleNamespace(generate=forbidden),model='local',
        task=PublicRTLTask('unseen','Implement TopModule(input clk,a,output z).'),source=source,
        run_dir=tmp_path,timeout_seconds=30,seed=0)
    assert result['status']=='unknown' and not result['diagnostics']


def test_tiny_test_recovery_budget_does_not_make_futile_calls(tmp_path):
    calls=[]
    def generate(**kw):calls.append(kw);pytest.fail('No useful generation/review budget')
    r=generate_public_self_test(task=PublicRTLTask('unseen',STATE_PROMPT),client=SimpleNamespace(generate=generate),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=5,seed=0,allow_model_generation=True)
    assert not r.accepted and not calls and 'insufficient' in r.reason


def test_rtl_generation_reserves_validation_and_drops_unfinished_thought(tmp_path):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    rtl='module TopModule(input signal,output result); assign result=signal; endmodule'
    best=tmp_path/'best.sv';best.write_text(rtl);tb=tmp_path/'tb.sv';tb.write_text('fixture')
    calls=[]
    def generate(**kw):
        calls.append(kw)
        if len(calls)==1:raise GenerationTimeoutError('fixture',GenerationResponse('', 'gpt-oss-20b',0,'timeout',reasoning='UNTRUSTED_PARTIAL_MAPPING'))
        return GenerationResponse(rtl,'gpt-oss-20b',0,'stop')
    with patch('fpga_agent.agent.generate_public_self_test',return_value=SimpleNamespace(accepted=True,
               testbench_file=str(tb),repair_eligible=False,to_dict=lambda:{'accepted':True})), \
         patch('fpga_agent.agent.run_controller',return_value=dict(passed=True,termination_reason='passed',
               best_candidate_file=str(best),behavioral_verification='public_self_test_passed')):
        r=run_agent(task=PublicRTLTask('unseen','Implement TopModule.\n - input signal\n - output result\nResult follows signal.'),
            run_dir=tmp_path/'run',tools=None,client=SimpleNamespace(generate=generate,timeout_seconds=355),
            generation_config=GenerationConfig('gpt-oss-20b',self_test_enabled=True),
            controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==2 and r['final_rtl_file']
    assert calls[0]['timeout_seconds']<=180 and calls[1]['timeout_seconds']<300
    assert 'UNTRUSTED_PARTIAL_MAPPING' not in calls[1]['messages'][1]['content']
