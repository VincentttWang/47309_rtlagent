import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from fpga_agent.behavior_coverage import canonical_public_quote, coverage_from_reading
from fpga_agent.compact_plan import format_only_failure, build_compact_plan
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import DeadlineClient, GenerationResponse, GenerationTimeoutError, OpenAICompatibleClient
from fpga_agent.official_entry import preserve_diagnostics
from fpga_agent.read_router import route_public_reading, validate_reading
from fpga_agent.reasoning import decide_initial_reasoning, select_planning_effort, planning_time_budget
from fpga_agent.semantic_contract import extract_semantic_contract
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.trace import trace_to
from fpga_agent.verilog_eval import PublicRTLTask


PROMPT = 'Implement TopModule.\n - input source\n - output result\nThe output follows\nthe input.'


@pytest.mark.parametrize('depth',[1,4,32,256])
def test_ordinary_shift_depth_does_not_force_high_planning(depth):
    prompt = ('Implement TopModule.\n - input clk\n - input data\n - input enable\n'
        ' - input load\n - input replacement\n - output result\n'
        f'A shift register has {depth} stages. Load selects replacement, enable permits shifting, '
        'otherwise retain state. All sequential logic uses the positive edge.')
    contract=extract_design_contract(prompt)
    decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2)
    effort=select_planning_effort(decision,configured_effort='high',
        semantic_contract=extract_semantic_contract(prompt,contract))
    assert effort.selected=='low'
    assert 'multi-mode shift datapath' not in decision.reasons
    assert decision.enabled  # bounded planning retained, not baseline substitution


@pytest.mark.parametrize('behavior',[
    'A barrel shift register supports left and right shift with variable shift amount.',
    'An arithmetic shift register supports left and right operation.',
    'A protocol state machine receives packets and retains history until a frame completes.',
])
def test_complex_shift_or_protocol_keeps_deep_planning(behavior):
    prompt=('Implement TopModule.\n - input clk\n - input data\n - input enable\n'
        ' - input load\n - output result\nAll sequential logic uses the positive edge. '+behavior)
    contract=extract_design_contract(prompt)
    decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2)
    effort=select_planning_effort(decision,configured_effort='high',
        semantic_contract=extract_semantic_contract(prompt,contract))
    assert effort.selected=='high' and decision.enabled


def reading():
    return dict(route='direct', behavior='combinational',
                outputs=[dict(name='result', timing='current_inputs', quote='The output follows the input.',
                              explanation='Only current inputs matter')], uncertainties=[], reason='single current-input relation')


@pytest.mark.parametrize('gap', [' ', '\n', '\r\n', '\t', ' \n\t ', '\u00a0'])
def test_quote_matches_only_whitespace_changes(gap):
    text = 'The output follows' + gap + 'the input.'
    assert canonical_public_quote('The output follows the input.', text) == text
    assert validate_reading(reading(), PROMPT, extract_design_contract(PROMPT)) == []


@pytest.mark.parametrize('quote', ['the output follows the input.', 'The output follows the input!',
                                  'The output does not follow the input.', 'The output follows another input.', '', None])
def test_quote_does_not_accept_semantic_or_punctuation_changes(quote):
    assert canonical_public_quote(quote, PROMPT) is None


def test_coverage_preserves_original_public_text():
    value = reading()
    value['requirements'] = [dict(kind='output_relation', outputs=['result'], timing='combinational',
                                  quote='The output follows the input.')]
    r = coverage_from_reading(value, PROMPT, {'result'})
    assert r['requirements'][0]['quote'] == 'The output follows\nthe input.'


def test_layout_difference_keeps_direct_route_without_another_call(tmp_path):
    calls = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(reading()), 'gpt-oss-20b', .1, 'stop')
    decision = decide_initial_reasoning(PROMPT, mode='adaptive', threshold=2)
    updated, route, _ = route_public_reading(prompt=PROMPT, contract=extract_design_contract(PROMPT),
        decision=decision, card_supported=False, client=SimpleNamespace(generate=generate),
        config=GenerationConfig('gpt-oss-20b'), run_dir=tmp_path, timeout_seconds=60)
    assert not updated.enabled and route == 'direct'
    assert len(calls) == 1 and calls[0]['timeout_seconds'] == 60
    saved = json.loads((tmp_path/'reading.json').read_text())
    assert saved['reading']['outputs'][0]['quote'] in PROMPT


def test_invalid_evidence_is_repaired_in_reading_stage(tmp_path):
    calls = []
    wrong = reading(); wrong['outputs'][0]['quote'] = 'not public text'
    values = iter([wrong, reading()])
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(next(values)), 'gpt-oss-20b', .1, 'stop')
    updated, route, _ = route_public_reading(prompt=PROMPT, contract=extract_design_contract(PROMPT),
        decision=decide_initial_reasoning(PROMPT, mode='adaptive', threshold=2), card_supported=False,
        client=SimpleNamespace(generate=generate), config=GenerationConfig('gpt-oss-20b'),
        run_dir=tmp_path, timeout_seconds=60)
    assert route == 'direct' and not updated.enabled and len(calls) == 2
    assert calls[1]['timeout_seconds'] <= 60
    assert 'READING FORMAT/EVIDENCE ERRORS' in calls[1]['messages'][1]['content']
    assert len(json.loads((tmp_path/'reading.json').read_text())['attempts']) == 2


def test_no_output_interface_is_not_silently_repaired(tmp_path):
    prompt = PROMPT.replace('- output result', '- input result')
    calls = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(reading()), 'gpt-oss-20b', .1, 'stop')
    _, route, _ = route_public_reading(prompt=prompt, contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt, mode='adaptive', threshold=2), card_supported=False,
        client=SimpleNamespace(generate=generate), config=GenerationConfig('gpt-oss-20b'),
        run_dir=tmp_path, timeout_seconds=60)
    assert route == 'script' and len(calls) == 1
    assert json.loads((tmp_path/'reading.json').read_text())['failure_kind'] == 'public_interface_unverified'


@pytest.mark.parametrize('width', [3, 17, 100, 257])
def test_fixed_permutation_does_not_become_hard_by_width(width):
    prompt = f'Implement TopModule.\n - input payload ({width} bits)\n - output reordered ({width} bits)\nReverse the bit ordering of the input.'
    decision = decide_initial_reasoning(prompt, mode='adaptive', threshold=2)
    assert not decision.enabled


@pytest.mark.parametrize('bound', [7, 10, 1000])
def test_counter_state_is_not_auxiliary_architecture_complexity(bound):
    prompt = f'Implement TopModule.\n - input clk\n - input reset\n - output value (12 bits)\nA counter counts 0 through {bound-1}. On positive edge of the clock increment; synchronous active high reset sets value to 0.'
    contract = extract_design_contract(prompt)
    decision = decide_initial_reasoning(prompt, mode='adaptive', threshold=2)
    semantic = extract_semantic_contract(prompt, contract)
    assert select_planning_effort(decision, configured_effort='high', semantic_contract=semantic).selected == 'low'


def test_protocol_can_still_use_high_effort():
    prompt = 'Implement TopModule with clk and reset for a serial receiver protocol. Receive eight data bits, check a stop bit, signal done for one cycle and remember partial data between phases.'
    c=extract_design_contract(prompt); d=decide_initial_reasoning(prompt, mode='adaptive', threshold=2)
    assert select_planning_effort(d, configured_effort='high', semantic_contract=extract_semantic_contract(prompt,c)).selected == 'high'


def test_planning_budget_leaves_execution_reserve():
    assert planning_time_budget(355, 295, 355) == 153
    assert planning_time_budget(60, 20, 60) == 0
    assert planning_time_budget(355, 295, 30) == 30
    assert planning_time_budget(895, 835, 900) == 240
    assert planning_time_budget(895, 250, 900) == 70
    assert planning_time_budget(895, 835, 100) == 100
    assert planning_time_budget(895, 179, 900) == 0


def test_stage_deadline_bounds_nested_calls_and_refuses_expired_calls(monkeypatch):
    calls=[]
    c=DeadlineClient(SimpleNamespace(generate=lambda **kw: calls.append(kw)), deadline=100)
    monkeypatch.setattr('fpga_agent.llm.time.monotonic', lambda: 70)
    c.generate(model='gpt-oss-20b', timeout_seconds=300)
    assert calls[0]['timeout_seconds'] == 30
    monkeypatch.setattr('fpga_agent.llm.time.monotonic', lambda: 101)
    with pytest.raises(GenerationTimeoutError): c.generate(model='gpt-oss-20b')
    assert len(calls) == 1


def test_first_planning_call_cap_and_recovery_share_one_deadline(monkeypatch):
    calls = []
    now = [0.0]
    monkeypatch.setattr('fpga_agent.llm.time.monotonic', lambda: now[0])
    def generate(**kw):
        calls.append(kw)
        now[0] += kw['timeout_seconds']
        if len(calls) == 1:
            raise ConnectionError('fixture initial transport failure')
    c = DeadlineClient(SimpleNamespace(generate=generate), deadline=240,
                       first_call_timeout_seconds=90)
    with pytest.raises(ConnectionError):
        c.generate(model='fixture', timeout_seconds=900)
    c.generate(model='fixture', timeout_seconds=100)
    c.generate(model='fixture', timeout_seconds=900)
    assert [r['timeout_seconds'] for r in calls] == [90, 100, 50]
    with pytest.raises(GenerationTimeoutError):
        c.generate(model='fixture', timeout_seconds=900)
    assert len(calls) == 3


def test_short_planning_deadline_and_requested_initial_limit_win(monkeypatch):
    monkeypatch.setattr('fpga_agent.llm.time.monotonic', lambda: 0)
    calls = []
    c = DeadlineClient(SimpleNamespace(generate=lambda **kw: calls.append(kw)), deadline=25,
                       first_call_timeout_seconds=90)
    c.generate(model='fixture', timeout_seconds=10)
    assert calls[0]['timeout_seconds'] == 10


@pytest.mark.parametrize('issue,status,expected', [
    ('compact_plan_truncated: incomplete', 'schema_rejected', True),
    ('compact_plan_invalid_json: incomplete', 'schema_rejected', True),
    ('compact_plan_contract_mismatch: reset', 'schema_rejected', False),
    ('compact_plan_interface_mismatch: ports', 'schema_rejected', False),
    ('wrong output behavior', 'semantic_rejected', False),
])
def test_fresh_solve_is_not_a_bypass_for_known_conflicts(issue,status,expected):
    assert format_only_failure({'attempts':[{'issues':[issue], 'status':status}]}) is expected
    assert not format_only_failure(None)


def test_usage_only_final_stream_chunk_is_not_dropped(tmp_path,monkeypatch):
    events=[{'choices':[{'delta':{'reasoning':'thinking'},'finish_reason':None}]},
            {'choices':[{'delta':{},'finish_reason':'length'}]},
            {'choices':[], 'usage':{'completion_tokens':4096,'prompt_tokens':500,
                                    'completion_tokens_details':{'reasoning_tokens':4096}}}]
    stream=io.BytesIO((''.join('data: '+json.dumps(e)+'\n\n' for e in events)+'data: [DONE]\n\n').encode())
    requests=[]
    def open_(req,**kw): requests.append(json.loads(req.data)); return stream
    monkeypatch.setattr('urllib.request.urlopen',open_)
    with trace_to(tmp_path/'trace.jsonl'):
        response=OpenAICompatibleClient(base_url='http://127.0.0.1:8000/v1').generate(
            model='gpt-oss-20b', messages=[],temperature=0,top_p=1,max_tokens=4096,stream=True)
    assert response.usage['completion_tokens']==4096 and response.text=='' and response.reasoning=='thinking'
    assert response.usage['reasoning_tokens']==4096
    assert requests[0]['stream_options']=={'include_usage':True}
    trace=[json.loads(l) for l in (tmp_path/'trace.jsonl').read_text().splitlines()]
    assert trace[-1]['response_state']=='reasoning_only_truncated' and trace[-1]['reasoning_characters']==8


def test_diagnostics_survive_without_copying_tool_workdirs(tmp_path):
    scratch=tmp_path/'scratch'; out=tmp_path/'out'
    for name in ['initial_generation/compact_plan_01.reasoning.txt', 'initial_generation/planning.json',
                 'public_self_test/result.json', 'controller/rounds/round_00/evaluation.json',
                 'controller/xsim.dir/huge.txt', 'unrelated/solution.sv']:
        p=scratch/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('fixture')
    preserve_diagnostics(scratch,out)
    manifest=json.loads((out/'diagnostics/manifest.json').read_text())
    assert len(manifest['files'])==4
    assert (out/'diagnostics/initial_generation/compact_plan_01.reasoning.txt').read_text()=='fixture'
    assert not (out/'diagnostics/controller/xsim.dir').exists()


@pytest.mark.parametrize('model',['gpt-oss-20b','qwen3-14b-awq','ds-r1-0528-qwen3-8b','local'])
def test_model_generated_test_oracle_is_reviewed_for_every_backend(tmp_path,model):
    prompt='Implement TopModule.\n - input active\n - input blocked\n - output alert\nAn alert is enabled only when active is high and blocked is low.'
    wrong='''module fpga_agent_selftest;
logic active, blocked; wire alert;
TopModule dut(.active(active),.blocked(blocked),.alert(alert));
initial begin active=0; blocked=0; #1;
if(alert!==1) begin $display("SELFTEST_FAIL expected=1"); $finish; end
$display("SELFTEST_PASS"); $finish; end
endmodule'''
    correct=wrong.replace('alert!==1','alert!==0').replace('expected=1','expected=0')
    defect={'accepted':False,'issues':[dict(kind='oracle_error',
        spec_quote='An alert is enabled only when active is high and blocked is low.',
        test_quote='if(alert!==1)', explanation='The expected alert is incorrect for active=0.',
        witness=dict(inputs='active=0, blocked=0',expected='0',test_expected='1'))]}
    answers=iter([wrong,json.dumps(defect),correct,json.dumps({'accepted':True,'issues':[]})])
    calls=[]
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(next(answers),model,.1,'stop')
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),client=SimpleNamespace(generate=generate),
        model=model,run_dir=tmp_path,max_tokens=4096,timeout_seconds=120,seed=0)
    assert result.accepted and len(calls)==4
    assert 'alert!==0' in Path(result.testbench_file).read_text()
    assert 'test defect' in result.attempts[0]['reason']
    assert all('module TopModule' not in c['messages'][1]['content'] for c in calls)


def test_gpt_truncated_planning_retries_low_without_reusing_thought(tmp_path):
    prompt='Implement TopModule.\n - input source\n - output result\nThe output follows the input.'
    c=extract_design_contract(prompt)
    card=dict(schema_version=1,design_type='combinational',
              ports=[dict(name=p.name,direction=p.direction,width=p.width) for p in c.ports],
              clock_reset=dict(clock=None,edge=None,reset=None),registers=[],states=[],rules=[],
              outputs=[dict(name='result',width=1,expression='source',timing='combinational',latency_cycles=0)],
              boundary_checks=['source=0 and source=1'],unresolved=[])
    responses=iter([GenerationResponse('', 'gpt-oss-20b', 1, 'length',reasoning='UNFINISHED_THOUGHT'),
                    GenerationResponse(json.dumps(card),'gpt-oss-20b',1,'stop')])
    calls=[]
    def generate(**kw): calls.append(kw); return next(responses)
    review=SimpleNamespace(accepted=True,output_valid=True,issues=[],to_dict=lambda:{'accepted':True})
    with patch('fpga_agent.compact_plan.review_semantic_plan',return_value=review):
        plan,meta,failure=build_compact_plan(task=PublicRTLTask('unseen',prompt),contract=c,
            semantic_contract=extract_semantic_contract(prompt,c),public_context=prompt,
            client=SimpleNamespace(generate=generate),config=GenerationConfig('gpt-oss-20b'),
            run_dir=tmp_path,timeout_seconds=200,planning_effort='high')
    assert plan and failure is None
    assert [x['reasoning_effort'] for x in calls]==['high','low']
    assert calls[0]['timeout_seconds']<=120
    assert 'UNFINISHED_THOUGHT' not in calls[1]['messages'][1]['content']
    assert meta['attempts'][0]['reasoning_characters']>0


@pytest.mark.parametrize('conflict',[False,True])
def test_actual_agent_fresh_spec_recovery_only_for_format_failure(tmp_path,conflict):
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    prompt='Implement TopModule.\n - input clk\n - input reset\n - output value (5 bits)\nA counter increments on positive edge of the clock, wrapping at 23. Synchronous active high reset sets value to 0.'
    rtl='module TopModule(input clk,reset,output reg [4:0] value); always @(posedge clk) if(reset) value<=0; else if(value==23) value<=0; else value<=value+1; endmodule'
    best=tmp_path/'best.sv'; best.write_text(rtl)
    tb=tmp_path/'test.sv'; tb.write_text('fixture')
    calls=[]
    def generate(**kw): calls.append(kw); return GenerationResponse(rtl,'gpt-oss-20b',0,'stop')
    issue='compact_plan_contract_mismatch: reset' if conflict else 'compact_plan_truncated: unfinished'
    metadata={'status':'compact_plan_rejected','attempts':[{'status':'schema_rejected','issues':[issue]}]}
    self_test=SimpleNamespace(accepted=True,testbench_file=str(tb),repair_eligible=False,to_dict=lambda:{'accepted':True})
    with patch('fpga_agent.agent.build_compact_plan',return_value=(None,metadata,'compact_planning_failed')), \
         patch('fpga_agent.agent.generate_public_self_test',return_value=self_test), \
         patch('fpga_agent.agent.run_controller',return_value=dict(passed=True,termination_reason='passed',
               best_candidate_file=str(best),behavioral_verification='public_self_test_passed')) as controller:
        r=run_agent(task=PublicRTLTask('unseen',prompt),run_dir=tmp_path/'run',tools=None,
            client=SimpleNamespace(generate=generate),generation_config=GenerationConfig('gpt-oss-20b',read_routing='script',
                reasoning_mode='adaptive',planning_effort='high',self_test_enabled=True),
            controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    if conflict:
        assert len(calls)==1 and not controller.called and r['termination_reason']=='compact_planning_failed'
        assert 'No previous plan is supplied' in calls[0]['messages'][0]['content']
    else:
        assert r['passed'] and len(calls)==2  # alternate checklist was unusable, then fresh RTL
        assert controller.call_args.kwargs['require_behavioral_verification']
        assert controller.call_args.kwargs['accepted_plan'] is None
        assert r['initial_generation']['reasoning']['planning']['plan_accepted'] is False


def test_actual_agent_gives_reading_sixty_seconds_not_five_percent(tmp_path):
    from dataclasses import replace
    from fpga_agent.agent import run_agent
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    rtl='module TopModule(input source, output result); assign result=source; endmodule'
    best=tmp_path/'best.sv'; best.write_text(rtl)
    calls=[]
    def route(**kw):
        calls.append(kw)
        return replace(kw['decision'],enabled=False),'direct',''
    with patch('fpga_agent.agent.route_public_reading',side_effect=route), \
         patch('fpga_agent.agent.run_controller',return_value=dict(passed=True,termination_reason='passed',best_candidate_file=str(best))):
        run_agent(task=PublicRTLTask('unseen',PROMPT),run_dir=tmp_path/'run',tools=None,
            client=SimpleNamespace(generate=lambda **kw:GenerationResponse(rtl,'gpt-oss-20b',0,'stop')),
            generation_config=GenerationConfig('gpt-oss-20b',self_test_enabled=False,read_routing='hybrid',reasoning_mode='adaptive'),
            controller_config=ControllerConfig(total_timeout_seconds=355),knowledge_base=VivadoKnowledgeBase([]))
    assert calls[0]['timeout_seconds']==60


def test_invalid_json_is_repaired_within_the_same_reading_budget(tmp_path):
    answers=iter(['{"route":',json.dumps(reading())])
    calls=[]
    def generate(**kw): calls.append(kw); return GenerationResponse(next(answers),'gpt-oss-20b',.1,'stop')
    _,route,_=route_public_reading(prompt=PROMPT,contract=extract_design_contract(PROMPT),
        decision=decide_initial_reasoning(PROMPT,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('gpt-oss-20b'),
        run_dir=tmp_path,timeout_seconds=60)
    assert route=='direct' and len(calls)==2 and calls[1]['timeout_seconds']<=60
