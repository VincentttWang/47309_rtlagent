"""Default policy keeps deterministic checks but never infers a model oracle."""
import json
from types import SimpleNamespace

import pytest

from fpga_agent.generation import GenerationConfig
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.verilog_eval import PublicRTLTask
from test_scenario_driver import PROMPT
from test_public_matrix_bindings import canonical_prompt


@pytest.mark.parametrize('scenario_mode',[False,True])
@pytest.mark.parametrize('recovery',[False,True])
def test_default_disables_both_model_test_paths_including_recovery(tmp_path,scenario_mode,recovery):
    assert not GenerationConfig('local',self_test_enabled=True).model_self_test_enabled
    result=generate_public_self_test(task=PublicRTLTask('unseen',PROMPT),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('Disabled model self-test called inference')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=180,seed=0,
        scenario_mode=scenario_mode,previous_source='old test' if recovery else None,
        recovery_feedback='please repair test' if recovery else None)
    assert not result.accepted and not result.repair_eligible and not result.retryable
    assert result.source=='deterministic_only' and result.testbench_file is None
    metadata=json.loads((tmp_path/'result.json').read_text())
    assert metadata['model_called'] is False
    assert metadata['rtl_repair_authorized'] is False
    assert not (tmp_path/'request.json').exists()


def test_default_keeps_authoritative_deterministic_checks(tmp_path):
    result=generate_public_self_test(task=PublicRTLTask('unseen',canonical_prompt()),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('Deterministic test called inference')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=0,seed=0)
    assert result.accepted and result.repair_eligible
    assert result.source=='deterministic_public_contract'
    inventory=json.loads((tmp_path/'coverage_inventory.json').read_text())
    assert inventory['model_generation_enabled'] is False
    assert inventory['selected_checks']==['complete_public_karnaugh_map']


def test_agent_initial_and_recovery_propagate_default_policy(tmp_path,monkeypatch):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.knowledge import VivadoKnowledgeBase
    from fpga_agent.llm import GenerationResponse
    source='module TopModule(input signal,output result); assign result=signal; endmodule'
    best=tmp_path/'best.sv';best.write_text(source)
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return GenerationResponse(source,'local',0,'stop')
    def controller(**kwargs):
        for i in range(2):
            assert kwargs['test_recovery_provider'](tmp_path/f'recovery_{i}',120) is None
        return dict(passed=False,termination_reason='behavior_unverified',
                    best_candidate_file=str(best),behavioral_verification='unverified')
    monkeypatch.setattr(module,'run_controller',controller)
    result=module.run_agent(task=PublicRTLTask('unseen',
        'Implement TopModule.\n - input signal\n - output result\nResult follows signal.'),
        run_dir=tmp_path/'run',tools=None,client=SimpleNamespace(generate=generate),
        generation_config=GenerationConfig('local',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=900),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==1  # Initial RTL only, no generated oracle in recovery.
    assert result['public_self_test']['source']=='deterministic_only'
    assert not result['passed'] and result['behavioral_verification']=='unverified'
    for i in range(2):
        metadata=json.loads((tmp_path/f'recovery_{i}'/'result.json').read_text())
        assert metadata['model_called'] is False
