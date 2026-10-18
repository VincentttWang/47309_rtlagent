"""Generic candidate-local recovery and executed-witness representation tests."""
import copy
import json
from types import SimpleNamespace

import pytest

from fpga_agent.compact_plan import build_compact_plan, validate_compact_plan
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import GenerationResponse
from fpga_agent.semantic_contract import extract_semantic_contract, MODULE_SCOPE_GUIDANCE
from fpga_agent.semantic_review import SEMANTIC_REVIEW_SYSTEM_PROMPT
from fpga_agent.test_scenarios import normalize_scenarios, validate_scenarios
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.counterexample_review import _validate, review_counterexample
from test_counterexample_recovery import verdict, evidence, PROMPT as WITNESS_PROMPT, TEST
from test_planning_representation_recovery import card, PROMPT, CHECKLIST, review
from test_synthesis_scheduling import stages, files, TASK, TOOLS, GOOD, WRONG


def test_uncertainty_annotation_omission_is_not_a_behavior_change():
    value = card()
    value['boundary_checks'] = ['source=1 gives result=1 continuously.']
    del value['unresolved']
    parsed, errors = validate_compact_plan(json.dumps(value), extract_design_contract(PROMPT))
    assert not errors and parsed == value and 'unresolved' not in parsed
    value['unresolved'] = None
    assert validate_compact_plan(json.dumps(value), extract_design_contract(PROMPT))[1]
    del value['unresolved']
    value['outputs'] = []
    assert validate_compact_plan(json.dumps(value), extract_design_contract(PROMPT))[1]


@pytest.mark.parametrize('fresh_accepted', [True, False])
def test_rejected_candidate_does_not_poison_new_representation_review(tmp_path, monkeypatch, fresh_accepted):
    bad = card()
    bad['boundary_checks'] = ['source=1 gives result=0.']
    bad['outputs'][0]['expression'] = '~source'
    missing = card()  # a new proposal lacks a required scenario, not a valid plan
    replies = iter([json.dumps(bad), json.dumps(missing), json.dumps(missing), CHECKLIST])
    calls = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(next(replies), 'local', 0, 'stop')
    reviewed = []
    def inspect(**kw):
        reviewed.append(kw['plan'])
        return review(accepted=fresh_accepted if kw['plan'] == CHECKLIST else False)
    monkeypatch.setattr('fpga_agent.compact_plan.review_semantic_plan', inspect)
    contract = extract_design_contract(PROMPT)
    plan, metadata, failure = build_compact_plan(task=PublicRTLTask('unseen', PROMPT),
        contract=contract, semantic_contract=extract_semantic_contract(PROMPT, contract),
        public_context=PROMPT, client=SimpleNamespace(generate=generate),
        config=GenerationConfig('local', planning_max_tokens=2048), run_dir=tmp_path,
        timeout_seconds=240, planning_effort='low')
    assert len(calls) == 4 and len(reviewed) == 2
    assert '~source' not in calls[-1]['messages'][1]['content']
    assert metadata['attempts'][0]['status'] == 'semantic_rejected'
    assert bool(plan) == fresh_accepted
    assert (failure is None) == fresh_accepted
    assert metadata['checklist_recovery']['plan_accepted'] == fresh_accepted


def test_module_scope_guidance_applies_to_planning_and_review():
    assert MODULE_SCOPE_GUIDANCE in SEMANTIC_REVIEW_SYSTEM_PROMPT
    assert 'upstream' in MODULE_SCOPE_GUIDANCE and 'terminal hold' in MODULE_SCOPE_GUIDANCE


@pytest.mark.parametrize('history', ['drive a=1 before rising edge', ['drive a=1', 'advance rising edge']])
def test_witness_history_container_and_literal_spelling_are_not_semantics(tmp_path, history):
    first = verdict(); first['stimulus'] = history
    first['expected'] = "1'b1"; first['test_expected'] = '0x1'; first['actual'] = "1'd0"
    second = verdict()
    replies = iter([first, second]); calls = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(next(replies)), 'local', 0, 'stop')
    result = review_counterexample(client=SimpleNamespace(generate=generate), model='local',
        task=PublicRTLTask('renamed', WITNESS_PROMPT), evidence=evidence(), test_source=TEST,
        run_dir=tmp_path, timeout_seconds=60)
    assert result['status'] == 'rtl_defect' and len(calls) == 2
    assert calls[0]['messages'] == calls[1]['messages']
    assert first['stimulus'] == history  # raw model response is not mutated


@pytest.mark.parametrize('defect', ['empty_history', 'invented_actual', 'unknown_actual', 'assumption', 'wrong_expected'])
def test_representation_compatibility_does_not_relax_witness_evidence(defect):
    value = verdict()
    if defect == 'empty_history': value['stimulus'] = []
    if defect == 'invented_actual': value['actual'] = '2'
    if defect == 'unknown_actual': value['actual'] = 'x'
    if defect == 'assumption': value['assumptions'] = ['invent initial zero']
    if defect == 'wrong_expected': value['test_expected'] = value['expected'] = '2'
    assert _validate(value, WITNESS_PROMPT, TEST, evidence()['failure']['diagnostics']) is None


def test_setup_step_omission_asserts_nothing_and_does_not_invent_drives():
    contract = extract_design_contract(PROMPT)
    value = dict(schema_version=1, supported=True, traces=[dict(steps=[
        dict(inputs={'source': 0}), dict(inputs={'source': 1}, expect={'result': 1},
                                        spec_quote='The output follows the input.')])])
    normalized, _ = normalize_scenarios(value, contract)
    assert not validate_scenarios(normalized, contract, PROMPT)
    assert normalized['traces'][0]['steps'][0]['expect'] == {}
    assert 'expect' not in value['traces'][0]['steps'][0]
    value['traces'][0]['steps'][0]['inputs'] = {}
    normalized, _ = normalize_scenarios(value, contract)
    assert validate_scenarios(normalized, contract, PROMPT)


def test_executed_failure_with_list_history_reaches_repair_not_test_recovery(tmp_path, stages):
    from fpga_agent.controller import ControllerConfig, run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    rtl, tb = files(tmp_path, WRONG)
    tb.write_text('module fpga_agent_selftest; /* drive a=0; #1; check y==0; */ endmodule')
    response = dict(verdict='rtl_defect', spec_quote='Set y equal to a.',
        test_quote='drive a=0; #1; check y==0;', check_phase='#1; check y==0;',
        failure_quote='SELFTEST_FAIL expected=0 actual=1', stimulus=['drive a=0', 'wait #1'],
        expected="1'b0", test_expected='0x0', actual="1'd1", assumptions=[],
        explanation='The settled output conflicts with the public input/output relation.')
    calls = []; repairs = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(response), 'local', 0, 'stop')
    def corroborate(evidence, test_source, run_dir, timeout):
        return review_counterexample(client=SimpleNamespace(generate=generate), model='local',
            task=TASK, evidence=evidence, test_source=test_source, run_dir=run_dir,
            timeout_seconds=timeout)
    class Repair:
        def repair(self, request):
            repairs.append(request)
            return GOOD
    result = run_controller(task=TASK, initial_candidate_file=rtl, run_dir=tmp_path/'controller',
        tools=TOOLS, config=ControllerConfig(max_rounds=2, total_timeout_seconds=120),
        knowledge_base=VivadoKnowledgeBase([]), self_testbench_file=tb,
        self_test_repair_eligible=False, require_behavioral_verification=True,
        repair_provider=Repair(), counterexample_review_provider=corroborate,
        test_recovery_provider=lambda *a:pytest.fail('Corroborated DUT defect must route to RTL repair'))
    assert len(calls) == 2 and len(repairs) == 1 and not result['passed']
    assert result['termination_reason'] == 'behavior_unverified'
    assert repairs[0].failure['category'] == 'functional_mismatch'
    assert repairs[0].public_test_source is None  # do not trust the whole advisory test
