"""Public-only regression tests for the failed exits, not stored task answers."""
import json
import os
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.spec_conflicts import interface_conflicts
from fpga_agent.rtl_frontend import analyze_interface
from fpga_agent.semantic_ir import validate_semantic_ir, semantic_ir_schema_prompt
from fpga_agent.candidate_review import review_candidate
from fpga_agent.llm import GenerationResponse
from fpga_agent.semantic_contract import extract_semantic_contract


@pytest.mark.parametrize('name,width', [('result', 1), ('captured', 5)])
def test_program_interface_status_survives_missing_optional_conflict_field(name, width):
    prompt=(f'Implement TopModule.\n - input clk\n - input data ({width} bits)\n'
            f' - input {name} ({width} bits)\nCapture data on the rising edge.')
    ports=extract_design_contract(prompt).ports
    # Shape of the observed failed reading: no optional conflict list. Prose is
    # deliberately different; the guard consumes ONLY the program status.
    metadata={'status':'invalid','failure_kind':'public_interface_unverified',
              'reading':{'outputs':[], 'uncertainties':['unresolved interface'], 'reason':'different wording'}}
    conflicts=interface_conflicts(metadata,prompt,ports)
    source=(f'module TopModule(input clk,input [{width-1}:0] data,output reg [{width-1}:0] {name}); '
            f'always @(posedge clk) {name}<=data; endmodule')
    result=check_candidate(source,prompt,'TopModule',public_interface_conflicts=conflicts)
    assert result.passed, result.to_dict()
    assert [row['port'] for row in result.specification_conflicts]==[name]
    assert all(not row['direction_change_authorized'] for row in result.specification_conflicts)
    # Transport failure or an ordinary established output contract must NOT
    # disable interface checking, nor does ambiguous direction waive width.
    metadata['failure_kind']='reading_call_or_protocol_failure'
    assert not interface_conflicts(metadata,prompt,ports)
    assert not check_candidate(source,prompt,'TopModule').passed
    established=prompt.replace(f'- input {name}',f'- output {name}')
    assert not interface_conflicts(dict(metadata,failure_kind='public_interface_unverified'),
        established,extract_design_contract(established).ports)
    wrong=source.replace(f'[{width-1}:0] {name}',f'[{width}:0] {name}')
    assert not check_candidate(wrong,prompt,'TopModule',public_interface_conflicts=conflicts).passed


def test_native_diagnostics_reach_static_feedback_without_authorizing_warning_repair():
    source='module TopModule(input [3:0] source,output result); assign result=source[4]; endmodule'
    prompt='Implement TopModule.\n - input source (4 bits)\n - output result\nImplement the public mapping.'
    native=analyze_interface(source)
    diagnostic=next(d for d in native['diagnostics'] if 'IndexOOB' in d['code'])
    assert diagnostic['line']==1 and diagnostic['column']>0 and 'element 4' in diagnostic['message']
    checked=check_candidate(source,prompt,'TopModule')
    issue=next(i for i in checked.issues if 'IndexOOB' in i.message)
    assert issue.code=='frontend_diagnostic' and issue.severity=='warning'
    assert 'AMD confirmation required' in issue.message
    assert checked.passed  # Legal X-valued SV is not itself a behavioral defect.
    broken=analyze_interface('module TopModule(input a, output y); assign y=missing; endmodule')
    assert broken['status']=='unsupported' and any(d['error'] and d['message'] for d in broken['diagnostics'])


def predicate_fixture():
    prompt=('Implement TopModule.\n - input clk\n - input trigger\n - output result\n'
        'A finite state machine samples trigger on the positive edge of clk. '
        'After more than 20 cycles in the active state, result is asserted.')
    d=extract_design_contract(prompt)
    s=extract_semantic_contract(prompt,d)
    ir=dict(version=1,states=[dict(id='IDLE',meaning='waiting'),dict(id='ACTIVE',meaning='active')],
        inputs=[dict(signal='clk',role='event',active_value=None),dict(signal='trigger',role='control',active_value=1)],
        priorities=[],reset=None,history=[],
        transitions=[dict(**{'from':'IDLE','to':'ACTIVE'},when=[dict(signal='trigger',value=1)],updates=[])],
        outputs=[dict(signal='result',kind='state_decode',latency_cycles=0,asserted_in=['ACTIVE'])])
    return prompt,d,s,ir


def test_one_typed_predicate_works_for_transition_output_and_internal_counter():
    prompt,d,s,ir=predicate_fixture()
    guard=dict(op='and',args=[{'state':'ACTIVE'},{'ref':'trigger'}])
    ir['outputs'][0].update(kind='transition',asserted_in=[],guard=guard)
    ir['transitions'][0].update(when=[],guard=guard)
    # Force unspecified output family for this synthetic protocol test; type
    # correctness is deliberately distinct from public semantic acceptance.
    from dataclasses import replace
    s=replace(s,output_model=None)
    result=validate_semantic_ir(json.dumps(ir),d,s,public_prompt=prompt)
    assert result.accepted, result.to_dict()
    assert result.to_dict()['semantic_correctness']=='not_proven'
    ir['symbols']=[dict(id='elapsed',width=5,meaning='cycles in active state',
        quote='After more than 20 cycles in the active state, result is asserted.')]
    ir['outputs'][0]['guard']=dict(op='gt',args=[{'ref':'elapsed'},{'const':20,'width':5}])
    result=validate_semantic_ir(json.dumps(ir),d,s,public_prompt=prompt)
    assert result.accepted, result.to_dict()
    ir['symbols'][0]['quote']='invented public requirement'
    assert not validate_semantic_ir(json.dumps(ir),d,s,public_prompt=prompt).accepted
    assert 'guard' in semantic_ir_schema_prompt()


@pytest.mark.parametrize('defect',['unknown_symbol','unknown_state','overflow','width','duplicate','unsupported'])
def test_typed_predicate_rejects_malformed_but_marks_unsupported_separately(defect):
    prompt,d,s,ir=predicate_fixture()
    guard=dict(op='eq',args=[{'ref':'trigger'},{'const':1,'width':1}])
    ir['outputs'][0].update(asserted_in=[],guard=guard)
    if defect=='unknown_symbol': guard['args'][0]['ref']='phantom'
    if defect=='unknown_state': guard['args'][0]={'state':'phantom'}
    if defect=='overflow': guard['args'][1]['const']=2
    if defect=='width': guard['args'][1]['width']=2
    if defect=='duplicate': ir['outputs'][0]['asserted_in']=['ACTIVE']
    if defect=='unsupported': guard['op']='evaluate_python'
    result=validate_semantic_ir(json.dumps(ir),d,s,public_prompt=prompt)
    assert result.accepted is (defect=='unsupported'), result.to_dict()
    assert result.to_dict()['representation_status']==('partial' if defect=='unsupported' else 'invalid')


def test_native_warning_is_visible_in_existing_review_call_and_history_does_not_require_formula(tmp_path):
    from fpga_agent.verilog_eval import PublicRTLTask
    prompt='Implement TopModule.\n - input source (4 bits)\n - output result\nWhen source is zero, result is zero.'
    source='module TopModule(input [3:0] source, output result); assign result=source[4]; endmodule'
    payload={'accepted':False,'issues':[], 'scenarios':dict(schema_version=1,supported=True,
        limitations=[],traces=[dict(name='zero',steps=[dict(inputs={'source':0},phase='settled',
        cycles=0,expect={'result':0},spec_quote='When source is zero, result is zero.')])])}
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return GenerationResponse(json.dumps(payload),'local',0,'stop')
    review=review_candidate(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen',prompt),source=source,plan=None,run_dir=tmp_path,
        timeout_seconds=60,seed=0,allow_scenario_execution=True)
    assert len(calls)==1
    assert 'IndexOOB' in calls[0]['messages'][1]['content']
    assert 'required_expression' not in calls[0]['messages'][0]['content']
    assert review['status']=='executable_witness_pending' and not review['diagnostics']
    assert review['proposed_testbench_file']


def test_unknown_executable_review_does_not_stack_another_formula_derivation(tmp_path):
    from fpga_agent.verilog_eval import PublicRTLTask
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return GenerationResponse(json.dumps({'accepted':False,'issues':[],
            'limitations':['No publicly established initial state']}),'local',0,'stop')
    review=review_candidate(client=SimpleNamespace(generate=generate),model='local',
        task=PublicRTLTask('unseen','module TopModule(input a,output y);'),
        source='module TopModule(input a,output y); assign y=a; endmodule',plan=None,
        run_dir=tmp_path,timeout_seconds=60,seed=0,allow_scenario_execution=True)
    assert len(calls)==1 and review['status']=='unknown' and not review['diagnostics']


def test_wording_hints_do_not_become_proven_functional_failures():
    prompt=('Implement TopModule.\n - input payload (4 bits)\n - input clk\n - input unused_pin\n'
        ' - output answer (4 bits)\nA state machine handles the bit reversal example.')
    source='module TopModule(input clk,unused_pin,input [3:0] payload,output [3:0] answer); assign answer=payload; endmodule'
    checked=check_candidate(source,prompt,'TopModule')
    hints=[i for i in checked.issues if i.code in {'unused_behavioral_input','semantic_identity_for_required_permutation'}]
    assert {i.code for i in hints}=={'unused_behavioral_input','semantic_identity_for_required_permutation'}
    assert all(i.severity=='warning' for i in hints) and checked.passed


@pytest.mark.parametrize('name,width',[('result',1),('captured',5)])
def test_unresolved_interface_skips_initial_and_recovery_test_calls_before_inference(tmp_path,monkeypatch,name,width):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.verilog_eval import PublicRTLTask
    prompt=(f'Implement TopModule.\n - input clk\n - input data ({width} bits)\n'
        f' - input {name} ({width} bits)\nCapture data on each rising edge.')
    source=(f'module TopModule(input clk,input [{width-1}:0] data,output reg [{width-1}:0] {name}); '
        f'always @(posedge clk) {name}<=data; endmodule')
    best=tmp_path/'best.sv';best.write_text(source);calls=[]
    def reading(**kw):
        (kw['run_dir']/'reading.json').write_text(json.dumps(dict(status='invalid',
            failure_kind='public_interface_unverified',reading={'outputs':[]})))
        return kw['decision'],'script',''
    def generate(**kw):
        calls.append(kw);return GenerationResponse(source,'local',0,'stop')
    def controller(**kw):
        assert kw['self_testbench_file'] is None and kw['public_interface_conflicts']
        assert kw['test_recovery_provider'](tmp_path/'recovery',180) is None
        return dict(passed=False,termination_reason='specification_conflict',
            best_candidate_file=str(best),behavioral_verification='unverified')
    monkeypatch.setattr(module,'route_public_reading',reading)
    monkeypatch.setattr(module,'generate_public_self_test',lambda **kw:pytest.fail('Unusable oracle must not be generated'))
    monkeypatch.setattr(module,'run_controller',controller)
    result=module.run_agent(task=PublicRTLTask('unseen',prompt),run_dir=tmp_path/'run',tools=None,
        client=SimpleNamespace(generate=generate,timeout_seconds=300),
        generation_config=GenerationConfig('local',read_routing='hybrid',reasoning_mode='adaptive',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=900),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==1 and result['final_rtl_file'] and not result['passed']
    metadata=json.loads((tmp_path/'run/public_self_test/result.json').read_text())
    assert not metadata['model_called'] and not metadata['rtl_repair_authorized']
    assert metadata['source']=='public_interface_guard'


@pytest.mark.parametrize('prompt',[
    'Implement TopModule.\n - input clk\n - input data\n - input captured\nCapture data on the positive edge of clk.',
    'module TopModule(input clk,clock,data,output reg captured); Sample on rising edges of clk and clock.',
    'module TopModule(input [WIDTH-1:0] data,output captured); Map input data to captured.',
])
def test_unsupported_scenario_interface_cannot_fall_through_to_legacy_generator(tmp_path,monkeypatch,prompt):
    import fpga_agent.self_test as module
    from fpga_agent.verilog_eval import PublicRTLTask
    monkeypatch.setattr(module,'_deterministic_public_tests',lambda task,**kwargs:([],[]))
    result=module.generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No legacy model fallback')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=180,seed=0,scenario_mode=True,allow_model_generation=True)
    assert not result.accepted and not result.retryable
    metadata=json.loads((tmp_path/'result.json').read_text())
    assert not metadata['model_called'] and not metadata['legacy_fallback_used']


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_unverified_interface_preserves_compilable_candidate(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    from fpga_agent.verilog_eval import PublicRTLTask
    prompt='Implement TopModule.\n - input clk\n - input data\n - input result\nCapture data on each rising edge.'
    source='module TopModule(input clk,data,output reg result); always @(posedge clk) result<=data; endmodule'
    rtl=tmp_path/'dut.sv'; rtl.write_text(source)
    conflicts=interface_conflicts({'failure_kind':'public_interface_unverified',
        'reading':{'outputs':[]}},prompt,extract_design_contract(prompt).ports)
    result=evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=resolve_vivado_tools(),defer_synthesis=True,
        lint_enabled=False,public_interface_conflicts=conflicts,total_timeout=90)
    assert result['verification']['stages']['compile']['status']=='passed'
    assert result['verification']['stages']['elaborate']['status']=='passed'
    assert not result['passed'] and result['stop_reason']=='specification_conflict'
    assert not result['failure']['rtl_repair_allowed'] and rtl.read_text()==source


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_native_warning_needs_executed_observation(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    from fpga_agent.verilog_eval import PublicRTLTask
    from fpga_agent.test_scenarios import normalize_scenarios, render_scenarios
    quote='When source is zero, result is zero.'
    prompt='module TopModule(input [3:0] source,output result); '+quote
    source='module TopModule(input [3:0] source,output result); assign result=source[4]; endmodule'
    rtl=tmp_path/'dut.sv'; rtl.write_text(source)
    contract=extract_design_contract(prompt)
    value,_=normalize_scenarios(dict(schema_version=1,supported=True,traces=[dict(steps=[dict(
        inputs={'source':0},phase='settled',cycles=0,expect={'result':0},spec_quote=quote)])]),contract)
    scenario_dir=tmp_path/'scenario'; scenario_dir.mkdir()
    (scenario_dir/'scenarios.json').write_text(json.dumps(value))
    tb=scenario_dir/'self_test.sv'; tb.write_text(render_scenarios(value,contract))
    result=evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=resolve_vivado_tools(),defer_synthesis=True,
        lint_enabled=False,self_testbench_file=tb,self_test_repair_eligible=False,total_timeout=90)
    assert result['self_test']['status']=='advisory_failed'
    assert result['advisory_counterexample']
    assert any('actual=x' in d.lower() for d in result['advisory_counterexample']['failure']['diagnostics'])
    # This evaluator's passed flag describes the isolated structural fallback;
    # only the controller can promote corroborated behavior to solve success.
    assert result['behavioral_verification']=='public_self_test_failed'
    assert not result['self_test']['repair_eligible']
    assert result['failure'] is None  # Advisory oracle did not authorize repair.
