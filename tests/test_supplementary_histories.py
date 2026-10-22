"""Additive public histories: existing tests, candidate comparison and bad-oracle isolation."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.candidate import CandidateLedger
from fpga_agent.candidate_review import review_candidate
from fpga_agent.controller import ControllerConfig, run_controller
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.llm import GenerationResponse
from fpga_agent.test_scenarios import (normalize_scenarios, render_scenarios, freeze_scenario_witness,
    validate_scenarios, MAX_STEP_CYCLES, MAX_HISTORY_EDGES)
from fpga_agent.verilog_eval import PublicRTLTask
from test_synthesis_scheduling import TOOLS


def fixture(tmp_path, names=('data','word'), width=3):
    data,word=names
    quote=(f'On each rising edge of clk reset clears {word} to zero. Otherwise when advance is one, '
           f'shift {word} toward its most significant bit and load {data} into bit zero; otherwise hold.')
    prompt=f'module TopModule(input clk,reset,advance,{data},output reg [{width-1}:0] {word}); '+quote
    task=PublicRTLTask('synthetic_history',prompt);contract=extract_design_contract(prompt)
    def emit(directory,steps):
        directory.mkdir()
        value,_=normalize_scenarios(dict(schema_version=1,supported=True,traces=[dict(steps=steps)]),contract)
        (directory/'scenarios.json').write_text(json.dumps(value))
        tb=directory/'self_test.sv';tb.write_text(render_scenarios(value,contract))
        return tb,value
    setup=dict(inputs={'reset':1,'advance':0,data:0},phase='edge',cycles=1,
        expect={word:0},spec_quote=quote)
    primary,_=emit(tmp_path/'primary',[setup])
    history=[dict(setup,expect={}),
        dict(inputs={'reset':0,'advance':1,data:1},phase='edge',cycles=1,expect={}),
        dict(inputs={data:0},phase='edge',cycles=width-1,expect={word:1<<(width-1)},spec_quote=quote),
        dict(inputs={'advance':0,data:1},phase='edge',cycles=2,expect={word:1<<(width-1)},spec_quote=quote)]
    supplement,value=emit(tmp_path/'proposed',history)
    head=f'module TopModule(input clk,reset,advance,{data},output reg [{width-1}:0] {word}); '
    good=(head+f'always @(posedge clk) if(reset) {word}<=0; else if(advance) '
          f'{word}<={{{word}[{width-2}:0],{data}}}; endmodule\n')
    bad=good.replace(f'{{{word}[{width-2}:0],{data}}}',f'{{{data},{word}[{width-1}:1]}}')
    return task,primary,supplement,value,bad,good,word


def fake_evaluator(primary,word,*,invalid_oracle=False):
    calls=[]
    def evaluate(**kw):
        source=kw['candidate_file'].read_text();directory=kw['run_dir'];directory.mkdir(parents=True,exist_ok=True)
        (directory/'candidate.sv').write_text(source)
        tb=kw['self_testbench_file'];supplementary=tb.resolve()!=primary.resolve()
        broken=(f'{{data,{word}[' in source or invalid_oracle) if supplementary else False
        test_hash=hashlib.sha256(tb.read_bytes()).hexdigest()
        source_hash=hashlib.sha256(kw['candidate_file'].read_bytes()).hexdigest()
        calls.append((source_hash,test_hash,supplementary))
        result=dict(feedback_scope='public_agent',repair_eligible=True,passed=True,stop_reason='all_passed',
            static_check={'passed':True,'issues':[]},candidate_sha256=source_hash,
            structural_key='same_structural_config',verification_key=test_hash,requires_candidate_review=True,
            self_test={'status':'advisory_failed' if broken else 'passed','testbench_file':str(tb)},
            behavioral_verification='public_self_test_failed' if broken else
                ('advisory_checks_passed' if supplementary else 'public_self_test_passed'),
            validation_scope='failed_public_checks' if broken else 'checked_cases_only',
            whole_spec_coverage='not_proven',failure=None,
            verification={'stages':{s:{'status':'passed'} for s in ('compile','elaborate')}})
        if supplementary:
            result['scenario_observations']=dict(status='observed',test_sha256=test_hash,
                points={f'0:2:{word}':not broken,f'0:3:{word}':not broken})
            if broken:
                result['advisory_counterexample']=dict(candidate_sha256=source_hash,test_sha256=test_hash,
                    failure=dict(stage='simulate',category='functional_mismatch',
                        diagnostics=[f'SELFTEST_FAIL trace=0 step=2 output={word} expected=4 actual=1']))
        return result
    return evaluate,calls


@pytest.mark.parametrize('review_status',['rtl_defect','test_defect','unknown'])
def test_existing_primary_is_preserved_and_only_confirmed_supplement_drives_repair(tmp_path,review_status):
    task,primary,tb,value,bad,good,word=fixture(tmp_path)
    original_primary=primary.read_bytes();rtl=tmp_path/'dut.sv';rtl.write_text(bad)
    evaluator,calls=fake_evaluator(primary,word)
    repairs=[];confirmations=[]
    def propose(source,*args):
        return dict(status='executable_witness_pending' if source==bad else 'no_conflict_reported',
            diagnostics=[],**({'proposed_testbench_file':str(tb)} if source==bad else {}))
    def corroborate(evidence,*args):
        confirmations.append(evidence)
        quote=evidence['failure']['diagnostics'][0]
        return dict(status=review_status,diagnostics=['Public history adjudication'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    def repair(request):
        repairs.append(request);return good
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=150),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=repair),
        self_testbench_file=primary,self_test_repair_eligible=True,require_behavioral_verification=True,
        candidate_review_provider=propose,counterexample_review_provider=corroborate)
    assert primary.read_bytes()==original_primary and len(confirmations)==1
    assert json.loads((tmp_path/'controller/rounds/round_00/retained_review_witness/scenarios.json').read_text())==value
    if review_status=='rtl_defect':
        assert len(repairs)==1 and result['best_round']==1,result
        assert Path(result['best_candidate_file']).read_text()==good
        assert len(calls)==4 and sum(supp for _,_,supp in calls)==2
        metadata=json.loads((tmp_path/'controller/meta.json').read_text())
        assert metadata['records'][0]['witness_failed'] and metadata['records'][1]['witness_passed']
        assert result['passed']  # primary + resolved point, never whole-spec proof
    else:
        assert not repairs and result['best_round']==0
        assert Path(result['best_candidate_file']).read_text()==bad
        metadata=json.loads((tmp_path/'controller/meta.json').read_text())
        assert not metadata['records'][0]['witness_failed']


def test_correct_rtl_is_not_rewritten_by_wrong_additional_oracle(tmp_path):
    task,primary,tb,_,_,good,word=fixture(tmp_path)
    rtl=tmp_path/'dut.sv';rtl.write_text(good)
    evaluator,calls=fake_evaluator(primary,word,invalid_oracle=True)
    def never_repair(request):pytest.fail('A disputed extra oracle is not an RTL defect')
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(total_timeout_seconds=150),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=never_repair),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda *args:dict(status='executable_witness_pending',diagnostics=[],proposed_testbench_file=str(tb)),
        counterexample_review_provider=lambda *args:dict(status='test_defect',diagnostics=['Wrong expectation']))
    assert result['best_round']==0 and Path(result['best_candidate_file']).read_text()==good


def test_history_review_does_not_stack_formula_or_relation_recovery(tmp_path):
    task,_,_,scenarios,bad,_,_=fixture(tmp_path)
    calls=[]
    def generate(**kw):
        calls.append(kw)
        # A temporal objection need not fabricate a single-assignment equation.
        return GenerationResponse(json.dumps(dict(accepted=False,issues=[],scenarios=scenarios)),'local',0,'stop')
    result=review_candidate(client=SimpleNamespace(generate=generate),model='local',task=task,source=bad,
        plan=None,run_dir=tmp_path/'review',timeout_seconds=30,seed=0,allow_scenario_execution=True,
        existing_checks={'reason':'public reset only','whole_spec_coverage':'not_proven'})
    assert len(calls)==1 and result['status']=='executable_witness_pending'
    assert not result['diagnostics'] and 'public reset only' in calls[0]['messages'][1]['content']
    assert json.loads((tmp_path/'review/scenarios.json').read_text())==scenarios


@pytest.mark.parametrize('width,names',[(3,('data','word')),(5,('serial','history'))])
def test_frozen_history_preserves_every_drive_edge_and_assertion(tmp_path,width,names):
    task,_,tb,value,_,_,_=fixture(tmp_path,names,width)
    frozen=freeze_scenario_witness(tb,task,tmp_path/'frozen')
    assert frozen and frozen.read_bytes()==tb.read_bytes()
    assert json.loads((frozen.parent/'scenarios.json').read_text())==value
    tb.write_text(tb.read_text()+'// later change')
    assert freeze_scenario_witness(tb,task,tmp_path/'rejected') is None
    assert frozen.read_bytes()!=tb.read_bytes()


def test_unbound_proposed_code_is_not_executed(tmp_path):
    task,primary,_,_,bad,_,word=fixture(tmp_path)
    unbound=tmp_path/'arbitrary.sv';unbound.write_text('module fpga_agent_selftest; endmodule')
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluator,calls=fake_evaluator(primary,word)
    run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(total_timeout_seconds=150),evaluator=evaluator,knowledge_base=VivadoKnowledgeBase([]),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda *args:dict(status='executable_witness_pending',diagnostics=[],proposed_testbench_file=str(unbound)))
    assert len(calls)==1 and not calls[0][2]


def test_known_history_failure_is_replayed_without_repeated_model_adjudication(tmp_path):
    task,primary,tb,_,bad,good,word=fixture(tmp_path)
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluator,calls=fake_evaluator(primary,word)
    bad_again=bad.replace('word<={data,word[2:1]}','word<=({data,word[2:1]} ^ 3\'d0)')
    repairs=iter([bad_again,good]);confirmations=[]
    def confirm(evidence,*args):
        confirmations.append(evidence);quote=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Public witness confirmed'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=3,total_timeout_seconds=240),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:next(repairs)),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda source,*args:dict(status='no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==bad else {})),counterexample_review_provider=confirm)
    assert len(confirmations)==1 and len(calls)==6,result
    assert result['best_round']==2 and Path(result['best_candidate_file']).read_text()==good


def test_unexecuted_repair_history_cannot_erase_retained_failure(tmp_path,monkeypatch):
    import fpga_agent.controller as controller
    task,primary,tb,_,bad,good,word=fixture(tmp_path)
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluate,calls=fake_evaluator(primary,word)
    now=[0.0]
    monkeypatch.setattr(controller,'time',SimpleNamespace(monotonic=lambda:now[0]))
    def evaluator(**kw):
        value=evaluate(**kw)
        if kw['candidate_file'].read_text()==good and kw['self_testbench_file']==primary:
            now[0]=130  # 20 seconds remain: no supplementary execution admitted
        return value
    def confirm(evidence,*args):
        quote=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Public witness confirmed'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=150),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:good),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda *args:dict(status='executable_witness_pending',diagnostics=[],proposed_testbench_file=str(tb)),
        counterexample_review_provider=confirm)
    assert not result['passed'] and result['best_round']==0,result
    assert len(calls)==3  # original primary+extra, repaired primary only
    last=json.loads((tmp_path/'controller/rounds/round_01/evaluation.json').read_text())
    assert last['supplementary_verification']['status']=='not_run'
    assert last['failure']['rtl_repair_allowed'] is False


def test_refresh_keeps_other_suite_evidence(tmp_path):
    source=tmp_path/'dut.sv';source.write_text('module TopModule; endmodule')
    ledger=CandidateLedger(tmp_path/'ledger')
    record=ledger.record(round_index=0,origin='fixture',candidate_file=source,evaluation=dict(
        passed=False,static_check={'passed':True},failure={},verification={},
        public_witness_replay={'passed':['sim:primary:old'],'failed':['sim:extra:point']}))
    ledger.refresh_executed_witnesses(record.round_index,{'passed':['sim:extra:point'],'failed':[]})
    assert set(ledger.records[0].witness_passed)=={'sim:primary:old','sim:extra:point'}
    assert not ledger.records[0].witness_failed


def test_late_history_is_also_replayed_on_incumbent_once(tmp_path):
    task,primary,tb,_,bad,good,word=fixture(tmp_path)
    mid=bad.replace('word<={data,word[2:1]}','word<=({data,word[2:1]} ^ 3\'d0)')
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluator,calls=fake_evaluator(primary,word)
    repairs=iter([mid,good])
    def propose(source,*args):
        if source==bad:
            return dict(status='grounded_model_conflict',diagnostics=['Earlier independently grounded public objection'])
        return dict(status='no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==mid else {}))
    def confirm(evidence,*args):
        quote=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['History confirmed'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=3,total_timeout_seconds=240),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:next(repairs)),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=propose,counterexample_review_provider=confirm)
    assert result['best_round']==2 and len(calls)==6,result
    meta=json.loads((tmp_path/'controller/meta.json').read_text())
    assert meta['records'][0]['witness_failed']  # backfilled after its original evaluation
    assert meta['records'][2]['witness_passed']
    extra=tmp_path/'controller/rounds/round_01/incumbent_supplementary_replay'
    assert (extra/'candidate.sv').is_file()


def test_later_confirmed_point_compares_both_candidates_without_first_failure_masking(tmp_path):
    task,primary,tb,_,bad,good,word=fixture(tmp_path)
    mid=good.replace('else if(advance)','else')  # fixes direction, still fails hold
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluate,_=fake_evaluator(primary,word)
    repairs=iter([mid,good]);confirmations=[]
    def evaluator(**kw):
        result=evaluate(**kw)
        if kw['candidate_file'].read_text()==mid and kw['self_testbench_file']!=primary:
            result['self_test']['status']='advisory_failed'
            result['scenario_observations']['points']={f'0:2:{word}':True,f'0:3:{word}':False}
            result['advisory_counterexample']=dict(candidate_sha256=result['candidate_sha256'],
                test_sha256=result['scenario_observations']['test_sha256'],failure=dict(stage='simulate',
                    category='functional_mismatch',diagnostics=[
                        f'SELFTEST_FAIL trace=0 step=3 output={word} expected=4 actual=3']))
        return result
    def confirm(evidence,*args):
        confirmations.append(evidence);quote=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Independent public history point'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=3,total_timeout_seconds=240),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:next(repairs)),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda source,*args:dict(status='no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==bad else {})),counterexample_review_provider=confirm)
    assert len(confirmations)==2 and result['best_round']==2,result
    metadata=json.loads((tmp_path/'controller/meta.json').read_text())
    assert len(metadata['records'][0]['witness_failed'])==2
    assert metadata['records'][1]['comparison_reason']=='confirmed_public_witness_progress'
    assert len(metadata['records'][1]['witness_passed'])==1 and len(metadata['records'][1]['witness_failed'])==1


def test_primary_test_recovery_keeps_cached_supplementary_evidence(tmp_path):
    task,primary,tb,_,bad,good,word=fixture(tmp_path)
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);evaluate,calls=fake_evaluator(primary,word)
    recoveries=[]
    def evaluator(**kw):
        result=evaluate(**kw)
        if kw['self_testbench_file']==primary and not kw['self_test_repair_eligible']:
            result['behavioral_verification']='advisory_checks_passed'
            if kw['candidate_file'].read_text()==good:
                result['behavioral_verification']='unverified'
                result['self_test']['status']='invalid_discarded'
        return result
    def confirm(evidence,*args):
        quote=evidence['failure']['diagnostics'][0]
        return dict(status='rtl_defect',diagnostics=['Fixed public history'],
            reviews=[{'failure_quote':quote},{'failure_quote':quote}])
    def recover(*args):recoveries.append(args);return primary,True
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=TOOLS,
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=240),evaluator=evaluator,
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:good),
        self_testbench_file=primary,self_test_repair_eligible=False,require_behavioral_verification=True,
        candidate_review_provider=lambda source,*args:dict(status='no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==bad else {})),
        counterexample_review_provider=confirm,test_recovery_provider=recover)
    assert result['best_round']==1 and result['passed'],result
    assert len(recoveries)==1 and len(calls)==5  # restore the extra result without reexecution
    final=json.loads((tmp_path/'controller/rounds/round_01/evaluation.json').read_text())
    assert final['supplementary_verification']['scenario_observations']['points'][f'0:2:{word}'] is True


def counter_fixture(tmp_path,period=1000):
    width=period.bit_length()
    quote=(f'On each rising edge of clk reset clears count to zero. Otherwise enable advances count '
           f'from zero through {period-1} and then back to zero; otherwise hold.')
    prompt=f'module TopModule(input clk,reset,enable,output reg [{width-1}:0] count); '+quote
    task=PublicRTLTask('synthetic_counter_history',prompt);contract=extract_design_contract(prompt)
    setup=dict(inputs={'reset':1,'enable':0},phase='edge',cycles=1,expect={'count':0},spec_quote=quote)
    def emit(directory,steps):
        directory.mkdir()
        value,_=normalize_scenarios(dict(schema_version=1,supported=True,traces=[dict(steps=steps)]),contract)
        assert not validate_scenarios(value,contract,prompt)
        (directory/'scenarios.json').write_text(json.dumps(value))
        tb=directory/'self_test.sv';tb.write_text(render_scenarios(value,contract))
        return tb,value
    primary,_=emit(tmp_path/'primary',[setup])
    history=[dict(setup,expect={}),
        dict(inputs={'reset':0,'enable':1},phase='edge',cycles=period-1,expect={'count':period-1},spec_quote=quote),
        dict(inputs={},phase='edge',cycles=1,expect={'count':0},spec_quote=quote),
        dict(inputs={'enable':0},phase='edge',cycles=2,expect={'count':0},spec_quote=quote)]
    extra,value=emit(tmp_path/'extra',history)
    good=(f'module TopModule(input clk,reset,enable,output reg [{width-1}:0] count); '
          f'always @(posedge clk) if(reset) count<=0; else if(enable) count<=(count=={period-1})?0:count+1\'b1; endmodule\n')
    bad=good.replace(f'count=={period-1}',f'count=={period}')
    return task,primary,extra,value,bad,good,width,quote


@pytest.mark.parametrize('period',[17,1000])
def test_long_setup_is_compressed_and_has_separate_boundary_observation(tmp_path,period):
    task,_,tb,value,_,_,_,_=counter_fixture(tmp_path,period)
    assert len(value['traces'][0]['steps'])==4
    assert value['traces'][0]['steps'][1]['cycles']==period-1
    assert f'<{period-1};' in tb.read_text() and len(tb.read_text())<5000
    assert value['traces'][0]['steps'][2]['expect']=={'count':0}
    contract=extract_design_contract(task.prompt)
    value['traces'][0]['steps'][1]['cycles']=MAX_STEP_CYCLES+1
    assert validate_scenarios(value,contract,task.prompt)
    value['traces'][0]['steps']=[dict(value['traces'][0]['steps'][0],cycles=MAX_STEP_CYCLES)]*5
    assert MAX_HISTORY_EDGES < 5*MAX_STEP_CYCLES
    assert 'too many sampling edges' in validate_scenarios(value,contract,task.prompt)


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_long_counter_boundary_history(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.counterexample_review import review_counterexample
    task,primary,tb,_,bad,good,width,quote=counter_fixture(tmp_path)
    rtl=tmp_path/'dut.sv';rtl.write_text(bad)
    def confirm(evidence,test_source,run_dir,budget):
        diagnostic=next(d for d in evidence['failure']['diagnostics'] if 'SELFTEST_FAIL trace=' in d)
        check=f"if (count !== {width}'d0) begin"
        answer=dict(verdict='rtl_defect',spec_quote=quote,test_quote=check,failure_quote=diagnostic,
            stimulus='Public reset, 999 enabled edges, then one wrap edge.',check_phase=check,
            expected='0',test_expected='0',actual='1000',assumptions=[],explanation='The public wrap boundary is exceeded.')
        return review_counterexample(client=SimpleNamespace(generate=lambda **kw:GenerationResponse(json.dumps(answer),'local',0,'stop')),
            model='local',task=task,evidence=evidence,test_source=test_source,run_dir=run_dir,timeout_seconds=budget)
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',tools=resolve_vivado_tools(),
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=240,synthesize_on_delivery=False),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=SimpleNamespace(repair=lambda request:good),
        self_testbench_file=primary,self_test_repair_eligible=True,
        candidate_review_provider=lambda source,*args:dict(status='no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==bad else {})),counterexample_review_provider=confirm)
    assert result['best_round']==1 and Path(result['best_candidate_file']).read_text()==good,result
    assert result['passed']
    first=json.loads((tmp_path/'controller/rounds/round_00/evaluation.json').read_text())
    observations=first['supplementary_verification']['scenario_observations']['points']
    assert observations['0:2:count'] is False and observations['0:3:count'] is False
    metadata=json.loads((tmp_path/'controller/meta.json').read_text())
    assert len(metadata['records'][0]['witness_failed'])==1  # only the independently confirmed point


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('width,names',[(3,('data','word')),(5,('serial','history'))])
def test_real_amd_existing_reset_test_plus_complete_transfer_history(tmp_path,width,names):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.counterexample_review import review_counterexample
    task,primary,tb,_,bad,good,word=fixture(tmp_path,names,width)
    rtl=tmp_path/'dut.sv';rtl.write_text(bad);repairs=[]
    quote=task.prompt.split('; ',1)[1]
    def propose(source,*args):
        return dict(status='executable_witness_pending' if source==bad else 'no_conflict_reported',diagnostics=[],
            **({'proposed_testbench_file':str(tb)} if source==bad else {}))
    def confirm(evidence,test_source,run_dir,budget):
        diagnostic=next(d for d in evidence['failure']['diagnostics'] if 'SELFTEST_FAIL trace=' in d)
        test_quote=f"if ({word} !== {width}'d{1<<(width-1)}) begin"
        answer=dict(verdict='rtl_defect',spec_quote=quote,test_quote=test_quote,
            failure_quote=diagnostic,stimulus='Public reset, then load a one followed by zero bits.',
            check_phase=test_quote,expected=str(1<<(width-1)),test_expected=str(1<<(width-1)),
            actual='1',assumptions=[],explanation='The complete public input history shifts toward the MSB, not toward the LSB.')
        client=SimpleNamespace(generate=lambda **kw:GenerationResponse(json.dumps(answer),'local',0,'stop'))
        return review_counterexample(client=client,model='local',task=task,evidence=evidence,
            test_source=test_source,run_dir=run_dir,timeout_seconds=budget)
    def repair(request):repairs.append(request);return good
    result=run_controller(allow_advisory_repair=True,task=task,initial_candidate_file=rtl,run_dir=tmp_path/'controller',
        tools=resolve_vivado_tools(),config=ControllerConfig(max_rounds=2,total_timeout_seconds=240,
            synthesize_on_delivery=False),knowledge_base=VivadoKnowledgeBase([]),
        repair_provider=SimpleNamespace(repair=repair),self_testbench_file=primary,
        self_test_repair_eligible=True,require_behavioral_verification=True,
        candidate_review_provider=propose,counterexample_review_provider=confirm)
    assert len(repairs)==1 and result['best_round']==1,result
    assert Path(result['best_candidate_file']).read_text()==good
    first=json.loads((tmp_path/'controller/rounds/round_00/evaluation.json').read_text())
    assert first['self_test']['status']=='passed'
    assert first['supplementary_verification']['self_test']['status']=='advisory_failed'
    metadata=json.loads((tmp_path/'controller/meta.json').read_text())
    assert metadata['records'][0]['witness_failed'] and metadata['records'][1]['witness_passed']
    assert result['passed'] and first['whole_spec_coverage']=='not_proven'
