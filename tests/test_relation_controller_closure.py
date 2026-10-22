"""Controller-level mixed-authority regression using an explicit fake simulator.

This verifies evidence routing, NOT AMD execution or real model semantics.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.controller import run_controller, ControllerConfig
from fpga_agent.evaluation import evaluate_public_candidate
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.models import StageResult
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.verilog_eval import PublicRTLTask
from test_arithmetic_and_partial_graph import adder_prompt
from test_synthesis_scheduling import TOOLS


def fixture(tmp_path, monkeypatch, *, wrong_sum=False, wrong_flag=False):
    from fpga_agent import vivado
    prompt=adder_prompt(3)+'\nThe flag must always be 1.'
    task=PublicRTLTask('unseen',prompt)
    result=generate_public_self_test(task=task,client=SimpleNamespace(),model='local',
        run_dir=tmp_path/'tests',max_tokens=4096,timeout_seconds=0,seed=0)
    path=Path(result.testbench_file)
    events=[]
    good="module TopModule(input [2:0] a,b,output [2:0] s,output overflow); assign s=a+b; assign overflow=1'b1; endmodule"
    bad=good.replace('a+b','a^b') if wrong_sum else good
    if wrong_flag: bad=bad.replace("overflow=1'b1","overflow=1'b0")
    candidate=tmp_path/'initial.sv';candidate.write_text(bad)
    def simulate(name,command,directory,timeout,*args,**kwargs):
        events.append(name)
        if name!='simulate':
            return StageResult(name,status='passed',return_code=0,elapsed_seconds=.01)
        packet=json.loads((path.parent/'relation_suite.json').read_text())
        source=(directory/'candidate.sv').read_text()
        lines=[];failed=False
        for component in packet['components']:
            index=component['id']
            for assertion in component['assertions']:
                stimulus=assertion['input_history'][-1]['inputs']
                expected=assertion['expected_value']
                if assertion['output']=='s':
                    actual=(stimulus['a']^stimulus['b']) if 'a^b' in source else (stimulus['a']+stimulus['b'])&7
                else: actual=int("overflow=1'b1" in source)
                passed=actual==expected;failed|=not passed
                trace,step,output=assertion['scenario_point']
                lines += [f'RELATION_LOG {index} RELATION_ASSERT {assertion["id"]} {int(passed)} {expected:x} {actual:x}',
                          f'RELATION_LOG {index} SCENARIO_POINT {trace} {step} {output} {int(passed)}']
                if not passed:
                    lines.append(f'RELATION_LOG {index} SELFTEST_FAIL trace={trace} step={step} output={output} expected={expected} actual={actual:x}')
            lines += [f'RELATION_LOG {index} RELATION_DONE {index}']
        log=directory/'simulate.log';log.write_text('\n'.join(lines)+'\n')
        return StageResult(name,status='failed' if failed else 'passed',return_code=0,elapsed_seconds=.01,
            log_file=str(log),diagnostics=[l for l in lines if 'SELFTEST_FAIL' in l])
    monkeypatch.setattr(vivado,'_stage_result',simulate)
    return task,result,candidate,good,events


def test_only_advisory_failure_preserves_sum_and_never_rewrites(tmp_path,monkeypatch):
    task,test,candidate,good,events=fixture(tmp_path,monkeypatch)
    calls=[]
    def review(evidence,source,directory,timeout):
        calls.append(evidence)
        assert all('output=overflow ' in d for d in evidence['failure']['diagnostics'])
        return dict(status='test_defect',diagnostics=['Current flag is explicitly always one.'])
    class Repair:
        def repair(self,request): pytest.fail('a wrong default flag oracle cannot rewrite the DUT')
    result=run_controller(task=task,initial_candidate_file=candidate,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=90),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=test.repair_eligible,
        counterexample_review_provider=review,repair_provider=Repair(),require_behavioral_verification=True)
    assert len(calls)==1 and events==['compile','elaborate','simulate']
    assert not result['passed'] and Path(result['best_candidate_file']).read_text().strip()==good
    evaluation=json.loads((tmp_path/'controller/rounds/round_00/evaluation.json').read_text())
    assert evaluation['executed_public_points']['passed'] and not evaluation['executed_public_points']['failed']
    assert evaluation['structural_evidence_reused_from_relation_bundle']


def test_trusted_sum_failure_repairs_sum_without_blessing_flag(tmp_path,monkeypatch):
    task,test,candidate,good,events=fixture(tmp_path,monkeypatch,wrong_sum=True)
    requests=[]
    class Repair:
        def repair(self,request):
            requests.append(request)
            assert request.public_test_source is None
            assert request.public_regression_points
            assert all(row['output']=='s' for row in request.failure['relation_obligations'])
            return good
    result=run_controller(task=task,initial_candidate_file=candidate,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=90),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=test.repair_eligible,
        repair_provider=Repair(),require_behavioral_verification=True)
    assert len(requests)==1 and Path(result['best_candidate_file']).read_text().strip()==good
    assert not result['passed']  # the separate default flag oracle is still disputed
    assert events.count('simulate')==2
    first=json.loads((tmp_path/'controller/rounds/round_00/evaluation.json').read_text())
    second=json.loads((tmp_path/'controller/rounds/round_01/evaluation.json').read_text())
    assert first['verification_key']==second['verification_key']


def test_confirmed_flag_witness_is_replayed_after_fix(tmp_path,monkeypatch):
    # The explicit current flag is always one. Use a current-reading relation,
    # so an actually zero flag has an executed advisory counterexample.
    task,_,candidate,good,events=fixture(tmp_path,monkeypatch,wrong_flag=True)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'overflow':"1'b1"}},
             quotes=['The flag must always be 1.'])
    test=generate_public_self_test(task=task,client=SimpleNamespace(),model='local',
        run_dir=tmp_path/'tests',max_tokens=4096,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    # The fixture reloads the current source-bound sidecar for each simulation.
    def review(evidence,source,directory,timeout):
        failure=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Confirmed one at this exact executed point.'],
            reviews=[dict(failure_quote=failure),dict(failure_quote=failure)])
    class Repair:
        def repair(self,request): return good
    result=run_controller(task=task,initial_candidate_file=candidate,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=90),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=test.repair_eligible,
        repair_provider=Repair(),counterexample_review_provider=review,require_behavioral_verification=True)
    assert result['best_round']==1 and Path(result['best_candidate_file']).read_text().strip()==good
    assert result['passed']


def test_still_failing_confirmed_witness_continues_repair_without_another_review(tmp_path,monkeypatch):
    task,_,candidate,good,events=fixture(tmp_path,monkeypatch,wrong_flag=True)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'overflow':"1'b1"}},
             quotes=['The flag must always be 1.'])
    test=generate_public_self_test(task=task,client=SimpleNamespace(),model='local',
        run_dir=tmp_path/'tests',max_tokens=4096,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    reviews=[];repairs=[]
    def review(evidence,source,directory,timeout):
        reviews.append(evidence)
        failure=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Confirmed this exact observed point.'],
            reviews=[dict(failure_quote=failure),dict(failure_quote=failure)])
    class Repair:
        def repair(self,request):
            repairs.append(request)
            assert request.failure['rtl_repair_allowed']
            if len(repairs)==1:
                return candidate.read_text().replace('endmodule',"wire unused = 1'b0; endmodule")
            return good
    def reordered_evaluator(**kwargs):
        evaluated=evaluate_public_candidate(**kwargs)
        if kwargs['run_dir'].name=='round_01':
            failures=evaluated.get('advisory_relation_failures',[])
            assert len(failures)>1
            evaluated['advisory_relation_failures']=failures[1:]+failures[:1]
        return evaluated
    result=run_controller(task=task,initial_candidate_file=candidate,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=3,total_timeout_seconds=90),knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=test.repair_eligible,
        repair_provider=Repair(),counterexample_review_provider=review,require_behavioral_verification=True,
        evaluator=reordered_evaluator)
    assert len(reviews)==1  # A failed repair does not require a new model vote.
    assert len(repairs)==2 and result['passed'] and result['best_round']==2
    middle=json.loads((tmp_path/'controller/rounds/round_01/evaluation.json').read_text())
    assert middle['stop_reason']=='public_counterexample_conflict'
    assert middle['failure']['evidence_scope']=='retained_executed_public_witness'


def test_retained_failure_does_not_authorize_another_point_or_changed_test():
    from fpga_agent.verification_evidence import retained_failure_diagnostics
    bank={('original','0:1:flag')}
    line='SELFTEST_FAIL trace=0 step=1 output=flag expected=1 actual=0'
    other='SELFTEST_FAIL trace=0 step=2 output=flag expected=1 actual=0'
    evidence=dict(test_sha256='original',failure=dict(diagnostics=[other,line]))
    observed=dict(status='observed',test_sha256='original',points={'0:1:flag':False,'0:2:flag':False})
    assert retained_failure_diagnostics(evidence,bank,observed)==[line]
    assert not retained_failure_diagnostics(dict(evidence,test_sha256='changed'),bank,observed)
    assert not retained_failure_diagnostics(evidence,bank,dict(observed,status='unavailable'))
    observed['points']['0:1:flag']=True
    assert not retained_failure_diagnostics(evidence,bank,observed)
