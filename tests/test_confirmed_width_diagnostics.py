"""Diagnostic wiring, not an oracle for intentional width conversions."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from fpga_agent.evaluation import confirmed_width_diagnostics, evaluate_public_candidate
from fpga_agent.models import StageResult
from fpga_agent.verilog_eval import PublicRTLTask
from test_synthesis_scheduling import TOOLS


@pytest.mark.parametrize('native,amd',[('IndexOOB','10-3705'),('VectorLiteralOverflow','10-8497')])
def test_same_source_native_and_amd_confirmation_required(tmp_path,native,amd):
    candidate=tmp_path/'candidate.sv'
    static=SimpleNamespace(frontend={'diagnostics':[{'code':f'DiagCode({native})'}]})
    stage=StageResult('elaborate',status='passed',diagnostics=[f'WARNING: [VRFC {amd}] hazard [{candidate}:8]'])
    verification=SimpleNamespace(stages={'elaborate':stage})
    assert confirmed_width_diagnostics(static,verification,candidate)
    assert not confirmed_width_diagnostics(static,verification,tmp_path/'testbench.sv')
    stage.status='timeout'
    assert not confirmed_width_diagnostics(static,verification,candidate)


def test_other_warnings_and_unconfirmed_native_warnings_remain_advisory(tmp_path):
    static=SimpleNamespace(frontend={'diagnostics':[{'code':'DiagCode(WidthTruncate)'}]})
    verification=SimpleNamespace(stages={'compile':StageResult('compile',status='passed',diagnostics=['WARNING: width conversion'])})
    assert not confirmed_width_diagnostics(static,verification,tmp_path/'candidate.sv')


def test_confirmed_warning_is_delivered_to_existing_repair_protocol(tmp_path,monkeypatch):
    from fpga_agent import vivado
    source="module TopModule(input [7:0] select,output valid); assign valid=select < 8'd256; endmodule"
    rtl=tmp_path/'input.sv';rtl.write_text(source)
    def stage(name,command,directory,timeout,*args,**kwargs):
        messages=([f"WARNING: [VRFC 10-8497] literal truncated [{directory/'candidate.sv'}:1]"] if name=='compile' else [])
        return StageResult(name,status='passed',return_code=0,diagnostics=messages)
    monkeypatch.setattr(vivado,'_stage_result',stage)
    result=evaluate_public_candidate(task=PublicRTLTask('unseen','module TopModule(input [7:0] select,output valid);\nAssert valid when select is below 256.'),
        candidate_file=rtl,run_dir=tmp_path/'evaluation',tools=TOOLS,defer_synthesis=True,lint_enabled=False)
    assert not result['passed']
    assert result['failure']['rtl_repair_allowed']
    assert result['failure']['category']=='elaboration_error'
    assert result['stop_reason']=='confirmed_dut_width_diagnostic'


def test_resolved_diagnostics_win_only_with_comparable_tools_and_retained_points():
    from dataclasses import replace
    from fpga_agent.candidate import CandidateRecord,prefer_candidate
    old=CandidateRecord(0,'initial','old','a',3,3,None,None,None,False,'unverified',None,1,
        verification_key='suite',structural_key='tools',structural_rank=3,
        width_diagnostic_complete=True,confirmed_dut_hazards=1)
    new=replace(old,round_index=1,sha256='b',confirmed_dut_hazards=0)
    assert prefer_candidate(new,old)[0]
    assert not prefer_candidate(replace(new,width_diagnostic_complete=False),old)[0]
    assert not prefer_candidate(replace(new,structural_key='other_tools'),old)[0]
    assert not prefer_candidate(new,replace(old,witness_passed=('sim:known',)))[0]


def test_common_structure_resolves_hazard_across_changed_functional_suites():
    from dataclasses import replace
    from fpga_agent.candidate import CandidateRecord, prefer_candidate
    old=CandidateRecord(0,'initial','old','a',3,3,None,None,None,False,'unverified',None,1,
        verification_key='old_suite',structural_key='same_tools',structural_rank=3,
        width_diagnostic_complete=True,confirmed_dut_hazards=1,
        witness_passed=('sim:hold',),witness_failed=('sim:boundary',))
    new=replace(old,round_index=1,sha256='b',verification_key='new_suite',confirmed_dut_hazards=0)
    assert prefer_candidate(new,old)==(True,'same_tools_confirmed_width_hazards_resolved_no_known_regression')
    assert not prefer_candidate(replace(new,witness_passed=()),old)[0]
    assert not prefer_candidate(replace(new,witness_failed=()),old)[0]
    assert not prefer_candidate(replace(new,witness_failed=('sim:boundary','sim:new_failure')),old)[0]
    assert not prefer_candidate(replace(new,width_diagnostic_complete=False),old)[0]
    assert not prefer_candidate(replace(new,structural_key='other_tools'),old)[0]
    assert not prefer_candidate(replace(new,confirmed_dut_hazards=1),old)[0]
    assert not prefer_candidate(replace(new,structural_rank=2),old)[0]


def test_structural_stage_progress_cannot_drop_retained_points():
    from dataclasses import replace
    from fpga_agent.candidate import CandidateRecord, prefer_candidate
    old=CandidateRecord(0,'initial','old','a',1,1,None,None,None,False,'failed',None,1,
        verification_key='a',structural_key='tools',structural_rank=1,witness_passed=('sim:known',))
    new=replace(old,round_index=1,verification_key='b',structural_rank=3,witness_passed=())
    assert prefer_candidate(new,old)==(False,'structural_progress_does_not_retain_known_functional_evidence')
    assert prefer_candidate(replace(new,witness_passed=old.witness_passed),old)[0]
