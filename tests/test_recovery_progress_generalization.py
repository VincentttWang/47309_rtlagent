"""Behavior-neutral regressions: no benchmark IDs, answers or private assets."""
import copy
import json
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

from fpga_agent.candidate import CandidateLedger
from fpga_agent.candidate_review import (retain_public_witnesses, replay_public_witnesses,
    validate_candidate_verdict, review_candidate)
from fpga_agent.controller import _failure_signature
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.semantic_ir import validate_semantic_ir
from fpga_agent.compact_plan import recover_behavior_checklist
from fpga_agent.test_scenarios import generate_scenarios
from fpga_agent.verilog_eval import PublicRTLTask


def fixture(names=('alpha', 'beta', 'answer'), width=1):
    a, b, y = names
    suffix = f' ({width} bits)' if width > 1 else ''
    prompt = (f'Implement TopModule.\n - input {a}{suffix}\n - input {b}{suffix}\n - output {y}{suffix}\n'
              f'The output {y} equals {a} bitwise AND the complement of {b}.')
    decl = f'[{width-1}:0] ' if width > 1 else ''
    bad = f'module TopModule(input {decl}{a}, {b}, output {decl}{y}); assign {y} = {a} & {b}; endmodule'
    good = bad.replace(f'{a} & {b}', f'{a} & ~{b}')
    values = {a: (1 << width) - 1, b: (1 << width) - 1}
    issue = dict(destination=y, expression=f'{a} & {b}', required_expression=f'{a} & ~{b}',
        rtl_quote=f'assign {y} = {a} & {b};', spec_quote=prompt.splitlines()[-1], values=values,
        actual=(1 << width) - 1, required=0, explanation='Explicit complement applies to the second input.')
    task = PublicRTLTask('unseen', prompt)
    review = validate_candidate_verdict(json.dumps(dict(accepted=False, issues=[issue])), bad, prompt)
    review['independent_confirmation'] = True
    return task, bad, good, review


def evaluation(replay):
    return dict(passed=False, static_check={'passed': True}, verification_key='same-public-suite',
        structural_key='same-tools-interface', stop_reason='behavior_unverified',
        verification={'stages': {'compile': {'status': 'passed'}, 'elaborate': {'status': 'passed'}}},
        public_witness_replay=replay)


@pytest.mark.parametrize('names', [('alpha', 'beta', 'answer'), ('left_bus', 'inhibit', 'out_bus')])
@pytest.mark.parametrize('width', [1, 4, 11])
def test_confirmed_public_points_select_actual_progress_without_newer_wins(tmp_path, names, width):
    task, bad, good, review = fixture(names, width)
    assert review['status'] == 'grounded_model_conflict', review
    bank = []
    retain_public_witnesses(review, bad, task, bank)
    assert len(bank) == 1
    old = replay_public_witnesses(bad, task, bank)
    new = replay_public_witnesses(good, task, bank)
    assert old['failed'] == new['passed'] == [bank[0]['id']]
    ledger = CandidateLedger(tmp_path / 'ledger'); path = tmp_path / 'candidate.sv'
    for index, (source, result) in enumerate([(bad, old), (good, new), (good + '\n// newer', new), (bad, old)]):
        path.write_text(source)
        ledger.record(round_index=index, origin='fixture', candidate_file=path, evaluation=evaluation(result))
    assert ledger.best_round == 1
    assert ledger.records[1].comparison_reason == 'confirmed_public_witness_progress'
    assert ledger.records[-1].comparison_reason == 'confirmed_public_witness_regression'
    assert not ledger.records[1].passed  # Bounded points never manufacture a full pass.


@pytest.mark.parametrize('defect', ['unconfirmed', 'wrong_actual', 'wrong_quote', 'stale_expression'])
def test_untrusted_or_stale_model_claims_do_not_enter_witness_bank(defect):
    task, bad, good, review = fixture()
    if defect == 'unconfirmed': review['independent_confirmation'] = False
    if defect == 'wrong_actual': review['evidence'][0]['actual'] = 0
    if defect == 'wrong_quote': review['evidence'][0]['spec_quote'] = 'not a public clause'
    if defect == 'stale_expression': bad = good
    bank = []; retain_public_witnesses(review, bad, task, bank)
    assert bank == []


@pytest.mark.parametrize('form',['decimal','hex','sized'])
def test_equivalent_numeric_witness_encodings_have_identical_identity_and_replay(form):
    task,bad,good,review=fixture();bank=[];retain_public_witnesses(review,bad,task,bank)
    equivalent=copy.deepcopy(review)
    convert=(str if form=='decimal' else hex if form=='hex' else lambda value:f"1'b{value}")
    evidence=equivalent['evidence'][0]
    for key in ('actual','required'):evidence[key]=convert(evidence[key])
    evidence['values']={name:convert(value) for name,value in evidence['values'].items()}
    retain_public_witnesses(equivalent,bad,task,bank)
    assert len(bank)==1 and replay_public_witnesses(good,task,bank)['passed']==[bank[0]['id']]


def test_conflicting_public_model_expectations_are_unknown_not_replaced():
    task,bad,good,review=fixture();bank=[];retain_public_witnesses(review,bad,task,bank)
    issue=copy.deepcopy(review['evidence'][0])
    issue.update(expression='alpha & ~beta',rtl_quote='assign answer = alpha & ~beta;',
                 required_expression='alpha & beta',actual=0,required=1)
    other=validate_candidate_verdict(json.dumps(dict(accepted=False,issues=[issue])),good,task.prompt)
    other['independent_confirmation']=True
    retain_public_witnesses(other,good,task,bank)
    assert len(bank)==2 and all(w.get('disputed') for w in bank)
    for source in (bad,good):
        replay=replay_public_witnesses(source,task,bank)
        assert len(replay['unknown'])==2 and not replay['passed'] and not replay['failed']


def test_unsupported_replay_and_unknown_never_count_as_improvement(tmp_path):
    task, bad, good, review = fixture(); bank = []
    retain_public_witnesses(review, bad, task, bank)
    unknown = good.replace('assign answer', 'always_comb answer')
    replay = replay_public_witnesses(unknown, task, bank)
    assert replay['unknown'] and not replay['passed']
    ledger = CandidateLedger(tmp_path / 'ledger'); p = tmp_path / 'dut.sv'
    p.write_text(bad); ledger.record(round_index=0, origin='old', candidate_file=p,
                                    evaluation=evaluation(replay_public_witnesses(bad, task, bank)))
    p.write_text(unknown); ledger.record(round_index=1, origin='new', candidate_file=p, evaluation=evaluation(replay))
    assert ledger.best_round == 0


def test_cached_unknown_sampled_audit_still_gets_normal_review_without_repeating_audit(tmp_path, monkeypatch):
    task, _, good, _ = fixture(); calls = []
    monkeypatch.setattr('fpga_agent.candidate_review.audit_sampled_relations',
                        lambda **kw: pytest.fail('Already attempted sampled audit must not run again'))
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse('{"accepted":true,"issues":[]}', 'local', 0, 'stop')
    result = review_candidate(client=SimpleNamespace(generate=generate), model='local', task=task,
        source=good, plan=None, run_dir=tmp_path, timeout_seconds=60, seed=0,
        sampled_review={'status': 'unknown', 'diagnostics': []})
    assert len(calls) == 1 and result['status'] == 'no_conflict_reported'


@pytest.mark.parametrize('name', ['stored', 'renamed'])
def test_nested_declaration_scope_checks_statements_not_existence_of_begin(name):
    prompt='Implement TopModule.\n - input clk\n - input reset\n - output result\n'
    prefix='module TopModule(input clk,reset,output reg result); always @(posedge clk) begin if(reset) begin '
    suffix=' end else result<=1; end endmodule'
    bad=prefix+f'result<=0; integer {name}; {name}=0;'+suffix
    good=prefix+f'integer {name}; {name}=0; result<=0;'+suffix
    assert 'declaration_after_statement' in {i.code for i in check_candidate(bad,prompt,'TopModule').issues}
    assert 'declaration_after_statement' not in {i.code for i in check_candidate(good,prompt,'TopModule').issues}


def test_compiler_root_identity_ignores_cascade_and_relocated_files():
    first=dict(category='compile_error',diagnostics=["ERROR: syntax near 'temp' [/tmp/a.sv:12]", 'ERROR: undeclared temp'])
    second=dict(category='compile_error',diagnostics=["ERROR: syntax near 'temp' [/tmp/b.sv:20]", 'ERROR: extra end', 'ERROR: undeclared temp'])
    assert _failure_signature(first,[]) == _failure_signature(second,[])
    second['diagnostics'][0]="ERROR: unknown module [/tmp/b.sv:20]"
    assert _failure_signature(first,[]) != _failure_signature(second,[])


@pytest.mark.parametrize('signal,polarity,condition',[('clear','active_high',"clear==1'b1"),('reset_n','active_low','!reset_n')])
def test_reset_shape_recovery_copies_existing_effect_never_invents_zero(signal,polarity,condition):
    from fpga_agent.compact_plan import _normalize_unspecified_metadata
    prompt=f'Implement TopModule.\n - input clk\n - input {signal}\n - output result\n'
    contract=replace(extract_design_contract(prompt),reset_ports=(signal,),reset_polarity=polarity,reset_style='synchronous')
    card=dict(clock_reset={'reset':signal},rules=[dict(condition=condition,effect="result_next=7'd19")])
    changes=_normalize_unspecified_metadata(card,contract)
    assert changes and card['clock_reset']['reset']['effect']=="result_next=7'd19"
    assert card['clock_reset']['reset']['polarity']==polarity
    broken=dict(clock_reset={'reset':signal},rules=None)
    assert not _normalize_unspecified_metadata(broken,contract)
    assert broken['clock_reset']['reset']==signal


@pytest.mark.parametrize('renamed', [False, True])
def test_state_encoded_history_is_reviewable_not_mechanically_rejected(renamed):
    from test_evidence_and_ir_recovery import contracts, ir
    d,s=contracts();s=replace(s,requires_history=True)
    value=ir()
    if renamed:
        value['states']=[dict(id='phase_a',meaning='retain one choice'),dict(id='phase_b',meaning='retain other choice')]
        value['transitions'][0]['to']='phase_b'
        for output in value['outputs']:output['asserted_in']=['phase_b']
    result=validate_semantic_ir(json.dumps(value),d,s)
    assert result.accepted and any(i.code=='semantic_ir_history_review_required' for i in result.issues)
    value['transitions'][0]['to']='invented_destination'
    assert not validate_semantic_ir(json.dumps(value),d,s).accepted


@pytest.mark.parametrize('accepted', [False, True])
def test_fresh_checklist_after_rejection_requires_its_own_review(tmp_path,monkeypatch,accepted):
    from test_planning_and_witness_representation import CHECKLIST, review, PROMPT
    calls=[]; reviews=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(CHECKLIST,'local',0,'stop')
    def inspect(**kw):reviews.append(kw);return review(accepted=accepted)
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan',inspect)
    task=PublicRTLTask('arbitrary',PROMPT)
    plan, meta = recover_behavior_checklist(task=task, semantic_contract=extract_semantic_contract(
        PROMPT,extract_design_contract(PROMPT)), client=SimpleNamespace(generate=generate),
        config=GenerationConfig('local'), run_dir=tmp_path, timeout_seconds=60)
    assert bool(plan) is accepted
    assert reviews[0]['plan']==CHECKLIST and calls[0]['messages'][1]['content'].endswith(PROMPT)
    assert meta['rejected_plan_supplied'] is False


def test_scenario_rebuild_is_blind_and_interface_owned(tmp_path):
    from test_scenario_recovery_evidence import PROMPT, CONTRACT, scenarios
    bad=scenarios();bad['traces'][0]['steps'][0]['inputs']['not_a_port']=1
    good=scenarios();good['traces'][0]['steps'][0]['expect']['received']=17
    replies=iter([bad,good,{'answers':[dict(trace=0,step=0,output='received',value=17,
        spec_quote=PROMPT.splitlines()[-1])]}]);calls=[]
    def generate(**kw):calls.append(kw);return GenerationResponse(json.dumps(next(replies)),'local',0,'stop')
    result=generate_scenarios(task=PublicRTLTask('arbitrary',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,max_tokens=2048,
        timeout_seconds=90,seed=0)
    assert result['accepted'] and not result['repair_eligible']
    assert 'framework_owned_clocks' in calls[0]['messages'][1]['content']
    assert 'CURRENT SCENARIO REPRESENTATION' not in calls[1]['messages'][1]['content']
    assert 'received": 18' not in calls[1]['messages'][1]['content']


def test_planning_reserves_alternate_representation_inside_original_deadline(tmp_path,monkeypatch):
    import fpga_agent.compact_plan as module
    from test_planning_and_witness_representation import CHECKLIST,review,PROMPT,card
    clock=[0.0];calls=[]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    def generate(**kw):
        calls.append(kw);clock[0]+=kw['timeout_seconds']
        text=CHECKLIST if 'Independently derive a concise behavioral checklist' in kw['messages'][0]['content'] else json.dumps(card())
        return GenerationResponse(text,'gpt-oss-20b',0,'stop')
    def inspect(**kw):clock[0]+=kw['timeout_seconds'];return review(accepted=True)
    monkeypatch.setattr(module,'review_semantic_plan',inspect)
    contract=extract_design_contract(PROMPT)
    plan,meta,failure=module.build_compact_plan(task=PublicRTLTask('arbitrary',PROMPT),contract=contract,
        semantic_contract=extract_semantic_contract(PROMPT,contract),public_context=PROMPT,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('gpt-oss-20b',self_test_enabled=True),
        run_dir=tmp_path,timeout_seconds=240,planning_effort='low')
    assert plan is None and failure == 'compact_planning_failed' and len(calls)==2
    assert sum(c['timeout_seconds'] for c in calls[:2])<=180
    assert clock[0]<=180  # Reserve is returned to RTL, not another plan/review.


def test_controller_delivers_repaired_public_relation_but_never_claims_full_pass(tmp_path):
    from fpga_agent.controller import ControllerConfig, run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from test_synthesis_scheduling import TOOLS
    task,bad,good,review=fixture();initial=tmp_path/'initial.sv';initial.write_text(bad)
    def evaluate(**kw):
        kw['run_dir'].mkdir(parents=True,exist_ok=True)
        (kw['run_dir']/'candidate.sv').write_bytes(kw['candidate_file'].read_bytes())
        return dict(evaluation({}),feedback_scope='public_agent',repair_eligible=True,
                    behavioral_verification='unverified')
    def inspect(source,plan,evidence_dir,budget):
        return review if 'alpha & beta' in source else dict(status='no_conflict_reported',diagnostics=[])
    result=run_controller(task=task,initial_candidate_file=initial,run_dir=tmp_path/'controller',
        tools=TOOLS,config=ControllerConfig(total_timeout_seconds=120,max_rounds=2),
        knowledge_base=VivadoKnowledgeBase([]),evaluator=evaluate,
        repair_provider=SimpleNamespace(repair=lambda request:good),candidate_review_provider=inspect)
    assert result['best_round']==1 and not result['passed']
    assert 'alpha & ~beta' in __import__('pathlib').Path(result['best_candidate_file']).read_text()
    assert result['attempts'][1]['candidate_comparison']=='confirmed_public_witness_progress'


@pytest.mark.parametrize('accepted',[False,True])
def test_state_card_semantic_failure_recovers_only_after_fresh_review(tmp_path,monkeypatch,accepted):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.self_test import SelfTestGenerationResult
    from test_planning_and_witness_representation import CHECKLIST
    prompt=('Implement TopModule.\n - input clk\n - input command\n - output result\n'
        'A finite state machine uses the positive clock edge; result indicates the active state.')
    source='module TopModule(input clk,command,output result); assign result=command; endmodule'
    best=tmp_path/'best.sv';best.write_text(source);seen=[]
    old={'status':'semantic_card_rejected','initial':{'validation':{'issues':[{'code':'semantic_ir_reset_polarity'}]}}}
    monkeypatch.setattr(module,'_uses_compact_semantic_card',lambda **kw:True)
    monkeypatch.setattr(module,'_build_compact_semantic_card',lambda **kw:(None,{'bad_old_ir':True},old,'semantic_card_rejected'))
    def recover(**kw):
        seen.append(kw)
        return (CHECKLIST if accepted else None),dict(status='accepted' if accepted else 'semantic_rejected',
            plan_accepted=accepted,confirmed_semantic_conflict=not accepted,rejected_plan_supplied=False)
    monkeypatch.setattr('fpga_agent.compact_plan.recover_behavior_checklist',recover)
    monkeypatch.setattr(module,'generate_public_self_test',lambda **kw:SelfTestGenerationResult(False,'unavailable',None))
    controller_calls=[]
    def controller(**kw):
        controller_calls.append(kw)
        return dict(passed=False,termination_reason='behavior_unverified',best_candidate_file=str(best),behavioral_verification='unverified')
    monkeypatch.setattr(module,'run_controller',controller)
    result=module.run_agent(task=PublicRTLTask('unseen',prompt),run_dir=tmp_path/'run',tools=None,
        client=SimpleNamespace(generate=lambda **kw:GenerationResponse(source,'local',0,'stop')),
        generation_config=GenerationConfig('local',read_routing='script',reasoning_mode='always',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=900),knowledge_base=VivadoKnowledgeBase([]))
    assert not seen and controller_calls
    assert controller_calls[0]['semantic_ir'] is None
    assert controller_calls[0]['require_behavioral_verification'] and not result['passed']


@pytest.mark.parametrize('extra_driver',[
    'assign answer[0]=alpha;', 'assign {answer}=alpha;', 'buf(answer,alpha);', 'wire phantom=alpha;'])
def test_replay_never_ignores_unsupported_driver_or_declaration_syntax(extra_driver):
    task,bad,good,review=fixture();bank=[];retain_public_witnesses(review,bad,task,bank)
    source=good.replace('endmodule',extra_driver+' endmodule')
    result=replay_public_witnesses(source,task,bank)
    assert result['unknown'] and not result['passed']


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit local Vivado integration check')
@pytest.mark.parametrize('extra_pipeline',[False,True])
def test_real_vivado_register_commit_then_combinational_visibility(tmp_path,extra_pipeline):
    from fpga_agent.test_scenarios import normalize_scenarios,validate_scenarios,render_scenarios
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.vivado import verify_rtl
    prompt=('Implement TopModule.\n - input clk\n - input clear\n - input load\n - input sample (7 bits)\n'
        ' - output result (7 bits)\n - output present\n'
        'On each positive edge clear synchronously sets stored data to 19 and present to 0. '
        'Otherwise present equals the sampled load. When load is high, capture sample. '
        'The combinational result shows stored data immediately after the edge. '
        'All sequential logic is triggered on the positive edge of the clock.')
    contract=extract_design_contract(prompt)
    assert contract.clock_edge=='posedge'
    source=("module TopModule(input clk,clear,load,input [6:0] sample,output [6:0] result,output reg present); "
        "reg [6:0] stored; always @(posedge clk) if(clear) begin stored<=7'd19; present<=0; end "
        "else begin present<=load; if(load) stored<=sample; end assign result=stored; endmodule")
    if extra_pipeline:
        source=source.replace('assign result=stored;',"reg [6:0] delayed; always @(posedge clk) if(clear) delayed<=7'd19; else delayed<=stored; assign result=delayed;")
    value=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='commit',steps=[
        dict(inputs=dict(clear=1,load=0,sample=0),phase='edge',expect=dict(result=19,present=0),spec_quote=prompt),
        dict(inputs=dict(clear=0,load=1,sample=90),phase='edge',expect=dict(result=90,present=1),spec_quote=prompt)])])
    value,_=normalize_scenarios(value,contract)
    assert not validate_scenarios(value,contract,prompt)
    rtl=tmp_path/'dut.sv';tb=tmp_path/'tb.sv';rtl.write_text(source);tb.write_text(render_scenarios(value,contract))
    result=verify_rtl(tools=resolve_vivado_tools(),rtl_file=rtl,testbench_file=tb,support_files=[],
        design_top='TopModule',testbench_top='fpga_agent_selftest',run_dir=tmp_path/'vivado',task_id='unseen',
        pass_marker='SELFTEST_PASS',simulation_fail_patterns=(r'SELFTEST_FAIL',),run_synthesis=False,total_timeout=60)
    assert result.passed is not extra_pipeline,result.to_dict()
