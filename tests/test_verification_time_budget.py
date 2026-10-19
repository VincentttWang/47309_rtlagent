"""Budget simulations use a fake clock, not wall-clock sleeps or task answers."""
import json
from types import SimpleNamespace

import pytest

from fpga_agent.verification_budget import self_test_allowance, scenario_generation_allowance
from fpga_agent.llm import GenerationResponse, GenerationTimeoutError
from fpga_agent.verilog_eval import PublicRTLTask
from test_scenario_driver import scenario, PROMPT, CONTRACT


@pytest.mark.parametrize('remaining,expected',[(800,180),(300,120),(220,40),(180,0),(10,0)])
def test_allowance_preserves_execution_and_repair_reserve(remaining,expected):
    assert self_test_allowance(900,remaining,300)==expected
    assert self_test_allowance(900,remaining,60)<=60  # Explicit user cap still applies.


def test_generation_uses_absolute_downstream_reserve_not_repeated_percentage():
    assert scenario_generation_allowance(180,syntax=True,review_seconds=45)==90
    assert scenario_generation_allowance(90,syntax=True,review_seconds=30)==40
    for remainder in (14,25,50,79):
        assert scenario_generation_allowance(remainder,syntax=True,review_seconds=30)==0


def fixture(monkeypatch):
    import fpga_agent.test_scenarios as module
    clock=[0.0]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    answers={'answers':[dict(trace=0,step=i,output='value',value=row['expect']['value'],
        spec_quote=row['spec_quote']) for i,row in enumerate(scenario()['traces'][0]['steps'])]}
    return module,clock,answers


def test_slow_valid_generation_leaves_blind_review_and_syntax_time(tmp_path,monkeypatch):
    module,clock,answers=fixture(monkeypatch);calls=[]
    def generate(**kw):
        calls.append(kw)
        cost=75 if len(calls)==1 else 35
        assert cost<=kw['timeout_seconds']
        clock[0]+=cost
        return GenerationResponse(json.dumps(scenario() if len(calls)==1 else answers),'local',cost,'stop')
    def syntax(*args):clock[0]+=8;return {'status':'passed'}
    result=module.generate_scenarios(task=PublicRTLTask('renamed',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=180,seed=0,syntax_checker=syntax)
    assert result['accepted'] and not result['repair_eligible']
    assert [c['timeout_seconds'] for c in calls]==[90,45] and clock[0]<=180
    assert '"expect"' not in calls[1]['messages'][1]['content']
    assert [c['phase'] for c in result['model_calls']]==['generation','independent_expectations']


@pytest.mark.parametrize('phase',['generation','independent_expectations'])
def test_timeout_keeps_partial_content_usage_and_phase_without_promoting_it(tmp_path,monkeypatch,phase):
    module,clock,answers=fixture(monkeypatch);calls=[]
    def generate(**kw):
        calls.append(kw)
        current='generation' if len(calls)==1 else 'independent_expectations'
        if current==phase:
            clock[0]+=kw['timeout_seconds']
            raise GenerationTimeoutError('expired',GenerationResponse('{"partial":', 'local',
                kw['timeout_seconds'],'timeout',usage={'completion_tokens':900},reasoning='partial thought'))
        clock[0]+=5
        return GenerationResponse(json.dumps(scenario()),'local',5,'stop')
    result=module.generate_scenarios(task=PublicRTLTask('renamed',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=180,seed=0)
    assert not result['accepted'] and not result['repair_eligible']
    assert result['retryable'] is False
    assert result['failure_phase']==phase
    assert result['model_calls'][-1]['usage']['completion_tokens']==900
    assert (tmp_path/f'{phase}_01.response.txt').read_text()=='{"partial":'
    assert (tmp_path/f'{phase}_01.reasoning.txt').read_text()=='partial thought'
    assert len(calls)==(1 if phase=='generation' else 2)


def test_insufficient_budget_makes_no_model_call(tmp_path,monkeypatch):
    module,clock,_=fixture(monkeypatch)
    def generate(**kw):pytest.fail('No complete generation/review opportunity remains')
    result=module.generate_scenarios(task=PublicRTLTask('renamed',PROMPT),contract=CONTRACT,
        client=SimpleNamespace(generate=generate),model='local',run_dir=tmp_path,
        max_tokens=2048,timeout_seconds=65,seed=0,syntax_checker=lambda *args:None)
    assert not result['accepted'] and not result['model_calls']
    assert 'insufficient budget' in result['reason']


def test_shared_pool_does_not_retry_a_timeout_with_a_shorter_request(tmp_path,monkeypatch):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.self_test import SelfTestGenerationResult
    from fpga_agent.knowledge import VivadoKnowledgeBase
    clock=[0.0];allocations=[]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    rtl='module TopModule(input signal,output result); assign result=signal; endmodule'
    best=tmp_path/'best.sv';best.write_text(rtl)
    def generate_test(**kw):
        allocations.append(kw['timeout_seconds'])
        if kw['timeout_seconds']:
            clock[0]+=90
            return SelfTestGenerationResult(False,'scenario timeout',None,
                source='model_public_scenarios',retryable=False)
        return SelfTestGenerationResult(False,'insufficient budget',None)
    def controller(**kw):
        for i in range(2):kw['test_recovery_provider'](tmp_path/f'recover_{i}',180)
        return dict(passed=False,termination_reason='behavior_unverified',
            best_candidate_file=str(best),behavioral_verification='unverified')
    monkeypatch.setattr(module,'generate_public_self_test',generate_test)
    monkeypatch.setattr(module,'run_controller',controller)
    result=module.run_agent(task=PublicRTLTask('unseen','Implement TopModule.\n - input signal\n - output result\nResult follows signal.'),
        run_dir=tmp_path/'run',tools=None,client=SimpleNamespace(generate=lambda **kw:GenerationResponse(rtl,'local',0,'stop')),
        generation_config=GenerationConfig('local',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=900),knowledge_base=VivadoKnowledgeBase([]))
    assert allocations==[180,0,0] and result['final_rtl_file'] and not result['passed']


@pytest.mark.parametrize('total,client_limit,work,timeout',[
    (900,300,150,180), (200,300,0,110), (100,300,0,55), (900,60,0,60)])
def test_initial_rtl_budget_extends_first_call_only_with_validation_reserve(
        tmp_path,monkeypatch,total,client_limit,work,timeout):
    import fpga_agent.agent as module
    from fpga_agent.controller import ControllerConfig
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.self_test import SelfTestGenerationResult
    from fpga_agent.knowledge import VivadoKnowledgeBase
    clock=[0.0];calls=[];controller_calls=[]
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    rtl='module TopModule(input signal,output result); assign result=signal; endmodule'
    best=tmp_path/'best.sv';best.write_text(rtl)
    def generate(**kw):
        calls.append(kw)
        assert work<=kw['timeout_seconds']
        clock[0]+=work
        return GenerationResponse(rtl,'local',work,'stop')
    def controller(**kw):
        controller_calls.append(kw)
        return dict(passed=False,termination_reason='behavior_unverified',
            best_candidate_file=str(best),behavioral_verification='unverified')
    monkeypatch.setattr(module,'run_controller',controller)
    monkeypatch.setattr(module,'generate_public_self_test',lambda **kw:SelfTestGenerationResult(False,'fixture',None))
    result=module.run_agent(task=PublicRTLTask('unseen','Implement TopModule.\n - input signal\n - output result\nResult follows signal.'),
        run_dir=tmp_path/'run',tools=None,client=SimpleNamespace(generate=generate,timeout_seconds=client_limit),
        generation_config=GenerationConfig('local',read_routing='script',reasoning_mode='adaptive',self_test_enabled=True),
        controller_config=ControllerConfig(total_timeout_seconds=total),knowledge_base=VivadoKnowledgeBase([]))
    assert len(calls)==1 and calls[0]['timeout_seconds']==pytest.approx(timeout)
    assert calls[0]['max_tokens']==4096  # No simultaneous token-budget change.
    assert timeout<=total*.55 and controller_calls[0]['config'].total_timeout_seconds==total-work
    reasoning=result['initial_generation']['reasoning']
    assert reasoning['fallback'] is None and reasoning['code_generation_timeout_seconds']==pytest.approx(timeout)
