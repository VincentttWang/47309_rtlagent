"""Current public behavior, not family familiarity, owns repair authority."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.oracle_authority import check_authority
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.verilog_eval import PublicRTLTask
from test_arithmetic_and_partial_graph import adder_prompt, graph_prompt


def generate(prompt, tmp_path):
    return generate_public_self_test(task=PublicRTLTask('unseen_variant', prompt),
        client=SimpleNamespace(generate=lambda **kw: pytest.fail('no new model call')),
        model='local', run_dir=tmp_path, max_tokens=4096, timeout_seconds=0, seed=0)


@pytest.mark.parametrize('width', [3, 8, 17])
@pytest.mark.parametrize('names', [('west', 'east', 'total', 'alarm'), ('u', 'v', 'z', 'flag_code')])
@pytest.mark.parametrize('changed', [False, True])
def test_family_recognition_cannot_authorize_a_default_output_formula(tmp_path, width, names, changed):
    prompt = adder_prompt(width, names)
    if changed:
        # Same family and same interface, different required flag behavior.
        prompt += f'{names[3]} is set to NOT ({names[0]}[{width-1}] XOR {names[1]}[{width-1}]).'
    result = generate(prompt, tmp_path)
    assert result.accepted
    from fpga_agent.relation_checks import load_bundle
    packet=load_bundle(Path(result.testbench_file),PublicRTLTask('unseen_variant',prompt))
    assert not any(a['output']==names[3] and a['repair_eligible'] for c in packet['components'] for a in c['assertions'])
    assert any(a['output']==names[2] and a['repair_eligible'] for c in packet['components'] for a in c['assertions'])
    assert result.confidence == 'per_assertion_authority'
    inventory = json.loads((tmp_path/'coverage_inventory.json').read_text())
    check = next(x for x in inventory['checks'] if x['check'] == 'signed_addition_boundaries')
    assert not check['repair_eligible'] and check['whole_spec_coverage'] == 'not_proven'


def test_conflicting_graph_is_not_an_authoritative_oracle(tmp_path):
    result = generate(graph_prompt(), tmp_path)
    assert result.accepted and not result.repair_eligible


def test_unknown_builder_and_missing_binding_fail_closed():
    assert not check_authority({'check': 'new_counter_family'})['repair_eligible']
    item = {'check': 'complete_public_karnaugh_map', 'binding_confirmed': False}
    item.update(check_authority(item))
    assert not check_authority(item)['repair_eligible']  # idempotent partition


def test_a_literal_component_cannot_bless_a_family_probe():
    checks = [('literal', 'literal_combinational_waveform'), ('inferred', 'signed_addition_boundaries')]
    policies = [check_authority(dict(check=name)) for _,name in checks]
    assert policies[0]['repair_eligible'] and not policies[1]['repair_eligible']


def test_complete_public_waveform_retains_bounded_authority(tmp_path):
    prompt = ('Implement TopModule.\n - input west\n - input east\n - output result\n'
              'Implement a combinational circuit from these simulation waveforms.\n'
              'time west east result\n0ns 0 0 0\n5ns 0 1 1\n10ns 1 0 1\n15ns 1 1 0\n')
    result = generate(prompt, tmp_path)
    assert result.accepted and result.repair_eligible
    assert result.confidence == 'per_assertion_authority'
    inventory = json.loads((tmp_path/'coverage_inventory.json').read_text())
    assert inventory['requirement_coverage'] == 'not_proven'


def test_advisory_failure_does_not_rewrite_rtl_without_witness_confirmation(tmp_path, monkeypatch):
    from fpga_agent import vivado
    from fpga_agent.controller import run_controller, ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.models import StageResult
    from test_synthesis_scheduling import TOOLS
    prompt = adder_prompt(3, ('left', 'right', 'sum', 'flag'))
    prompt += 'flag is always 1, regardless of arithmetic overflow.'
    generated = generate(prompt, tmp_path/'probe')
    source = ('module TopModule(input [2:0] left,right,output [2:0] sum,output flag);'
              "assign sum=left+right; assign flag=1'b1; endmodule")
    candidate = tmp_path/'candidate.sv'
    candidate.write_text(source)
    def stage(name, command, directory, timeout, *args, **kwargs):
        return StageResult(name, status='failed' if name=='simulate' else 'passed', return_code=0,
            diagnostics=['SELFTEST_FAIL signed_add expected_overflow=0 actual_overflow=1'] if name=='simulate' else [],
            elapsed_seconds=.01)
    monkeypatch.setattr(vivado, '_stage_result', stage)
    class NoUnauthorizedRepair:
        def repair(self, request):
            pytest.fail('family expectation must not authorize a DUT rewrite')
    result = run_controller(task=PublicRTLTask('unseen_variant', prompt), initial_candidate_file=candidate,
        run_dir=tmp_path/'controller', tools=TOOLS, config=ControllerConfig(total_timeout_seconds=30),
        knowledge_base=VivadoKnowledgeBase([]), repair_provider=NoUnauthorizedRepair(),
        self_testbench_file=Path(generated.testbench_file), self_test_repair_eligible=generated.repair_eligible,
        require_behavioral_verification=True)
    assert not result['passed']
    assert Path(result['best_candidate_file']).read_text().strip() == source.strip()


def test_arithmetic_probe_uses_bound_history_without_certifying_its_expectations(tmp_path):
    from fpga_agent.test_scenarios import validate_scenarios
    from fpga_agent.design_contract import extract_design_contract
    prompt = adder_prompt(8, ('left', 'right', 'sum', 'flag'))
    prompt += 'flag is always 1.'
    result = generate(prompt, tmp_path)
    from fpga_agent.relation_checks import load_bundle
    packet=load_bundle(Path(result.testbench_file),PublicRTLTask('unseen_variant',prompt))
    assert not any(a['output']=='flag' and a['repair_eligible'] for c in packet['components'] for a in c['assertions'])
    history = json.loads((tmp_path/'scenarios.json').read_text())
    assert not validate_scenarios(history, extract_design_contract(prompt), prompt)
    assert any(step['expect']['flag']==0 for trace in history['traces'] for step in trace['steps'])
    assert 'SCENARIO_POINT' in Path(result.testbench_file).read_text()
    assert history['limitations']
