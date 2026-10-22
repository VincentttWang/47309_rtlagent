"""Source editing contracts and repair scheduling; no benchmark-specific RTL."""
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from fpga_agent.rtl_edits import apply_rtl_edit, executable_fingerprint, InvalidRepairEdit
from fpga_agent.repair import LLMRepairProvider, RepairModelConfig
from fpga_agent.controller import RepairRequest, ControllerConfig, run_controller
from fpga_agent.llm import GenerationResponse
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.official_entry import preserve_diagnostics
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.models import StageResult
from test_synthesis_scheduling import stages, TOOLS


BAD = 'module TopModule(input choose, first, second, output result);\nassign result = choose ? first;\nendmodule\n'
GOOD = BAD.replace('choose ? first;', 'choose ? first : second;')
PROMPT = ('Implement TopModule(input choose, first, second, output result). '
          'If choose is high, result equals first; otherwise result equals second.')


def edit(source=BAD):
    return dict(schema_version=1, base_sha256=hashlib.sha256(source.encode()).hexdigest(),
                edits=[dict(old='choose ? first;', new='choose ? first : second;')])


@pytest.mark.parametrize('names', [('first', 'second', 'result'), ('x0', 'x1', 'answer')])
def test_model_edits_change_only_exact_selected_source(names):
    source = BAD; expected = GOOD
    for old, new in zip(('first', 'second', 'result'), names):
        source = source.replace(old, new); expected = expected.replace(old, new)
    payload = dict(schema_version=1, base_sha256=hashlib.sha256(source.encode()).hexdigest(),
        edits=[dict(old=f'choose ? {names[0]};', new=f'choose ? {names[0]} : {names[1]};')])
    assert apply_rtl_edit(source, json.dumps(payload), protocol='anchored_edits') == expected


@pytest.mark.parametrize('defect', ['stale', 'nonunique', 'overlap', 'missing', 'unchanged', 'comments_only', 'bool_schema'])
def test_ambiguous_stale_and_noop_edits_are_not_candidates(defect):
    payload = edit()
    if defect == 'stale': payload['base_sha256'] = 'wrong'
    if defect == 'nonunique': payload['edits'][0]['old'] = 'first'
    if defect == 'overlap': payload['edits'].append(dict(old='? first;', new='? second;'))
    if defect == 'missing': payload['edits'][0]['old'] = 'invented statement'
    if defect == 'unchanged': payload['edits'][0]['new'] = payload['edits'][0]['old']
    if defect == 'comments_only': payload['edits'][0]['new'] = 'choose /* corrected */ ? first;'
    if defect == 'bool_schema': payload['schema_version'] = True
    with pytest.raises(InvalidRepairEdit):
        apply_rtl_edit(BAD, json.dumps(payload), protocol='anchored_edits')


@pytest.mark.parametrize('bounds', [(0, 2), (3, 2), (2, 9), (True, 2), (2, 2)])
def test_range_replacement_is_bound_to_exact_base_and_integer_lines(bounds):
    payload = dict(schema_version=1, base_sha256=hashlib.sha256(BAD.encode()).hexdigest(),
        replacement=dict(start_line=bounds[0], end_line=bounds[1], new=GOOD.splitlines(keepends=True)[1]))
    if bounds == (2, 2):
        assert apply_rtl_edit(BAD, json.dumps(payload), protocol='range_replacement') == GOOD
        payload['replacement']['old'] = 'stale range'
    with pytest.raises(InvalidRepairEdit):
        apply_rtl_edit(BAD, json.dumps(payload), protocol='range_replacement')


def test_token_comparison_preserves_strings_operators_and_escaped_names():
    assert executable_fingerprint(GOOD) == executable_fingerprint(GOOD.replace('assign result', '// note\nassign   result'))
    assert executable_fingerprint('a++b;') != executable_fingerprint('a + +b;')
    assert executable_fingerprint('$display("// a");') != executable_fingerprint('$display("// b");')
    assert executable_fingerprint(r'assign x=\name//a ;') != executable_fingerprint(r'assign x=\name//b ;')
    assert executable_fingerprint('`define VALUE 1\n') != executable_fingerprint('`define VALUE 2\n')
    assert executable_fingerprint(GOOD) != executable_fingerprint(GOOD + '// synthesis translate_off\n')


def request(**kw):
    return RepairRequest(task=PublicRTLTask('unseen', PROMPT), round_index=0, candidate=BAD,
        failure=dict(stage='compile', category='compile_error', rtl_repair_allowed=True,
                     diagnostics=["syntax error near ';' [candidate.sv:2]"]),
        static_issues=[], knowledge=[], **kw)


def test_compiler_edit_skips_old_replanning_loop_and_exports_evidence(tmp_path):
    calls = []
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(edit()), 'local', 1, 'stop')
    provider = LLMRepairProvider(client=SimpleNamespace(generate=generate, timeout_seconds=840),
        config=RepairModelConfig('local', reasoning_mode='always', planning_effort='high'),
        artifact_dir=tmp_path/'model_repairs')
    repaired = provider.repair(request(force_reasoning=True, remaining_seconds=100))
    assert repaired == GOOD and len(calls) == 1
    assert calls[0]['timeout_seconds'] <= 60
    assert calls[0]['response_format'] == {'type': 'json_object'}
    result = json.loads((tmp_path/'model_repairs/after_round_00/edit_result.json').read_text())
    assert result['applied'] and result['verification'] == 'not_run'
    output = tmp_path/'export'
    preserve_diagnostics(tmp_path, output)
    assert (output/'diagnostics/model_repairs/after_round_00/response_raw.txt').exists()
    assert (output/'diagnostics/model_repairs/after_round_00/candidate_after.sv').read_text() == GOOD


def test_duplicate_edit_recovery_uses_existing_retry_not_another_planning_pass(tmp_path):
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return GenerationResponse(GOOD, 'local', .1, 'stop')
    provider=LLMRepairProvider(client=SimpleNamespace(generate=generate, timeout_seconds=90),
        config=RepairModelConfig('local'), artifact_dir=tmp_path)
    repaired=provider.repair(request(retry_index=2, retry_reason='duplicate_candidate', remaining_seconds=50))
    assert repaired==GOOD and len(calls)==1
    assert calls[0]['response_format'] is None


def test_invalid_edit_is_logged_and_range_protocol_replaces_full_file_retry(tmp_path):
    calls = []
    replies = iter([edit(), dict(schema_version=1, base_sha256=hashlib.sha256(BAD.encode()).hexdigest(),
                                replacement=dict(start_line=2, end_line=2, new=GOOD.splitlines(keepends=True)[1]))])
    def generate(**kw):
        calls.append(kw); value = next(replies)
        if len(calls) == 1: value['edits'][0]['new'] = value['edits'][0]['old']
        return GenerationResponse(json.dumps(value), 'local', 0, 'stop')
    provider = LLMRepairProvider(client=SimpleNamespace(generate=generate), config=RepairModelConfig('local'), artifact_dir=tmp_path)
    with pytest.raises(InvalidRepairEdit): provider.repair(request())
    assert provider.repair(request(retry_index=1, retry_reason='invalid_edit')) == GOOD
    assert 'range replacement' in calls[1]['messages'][0]['content']
    assert json.loads((tmp_path/'after_round_00/edit_result.json').read_text())['applied'] is False


def test_repeated_compiler_failure_after_a_changed_candidate_starts_with_block_edit(tmp_path):
    calls = []
    payload = dict(schema_version=1, base_sha256=hashlib.sha256(BAD.encode()).hexdigest(),
                   replacement=dict(start_line=2, end_line=2, new=GOOD.splitlines(keepends=True)[1]))
    def generate(**kw):
        calls.append(kw)
        return GenerationResponse(json.dumps(payload), 'local', 0, 'stop')
    provider = LLMRepairProvider(client=SimpleNamespace(generate=generate), config=RepairModelConfig('local'), artifact_dir=tmp_path)
    assert provider.repair(request(failure_repetition=2, force_reasoning=True)) == GOOD
    assert len(calls) == 1
    assert json.loads((tmp_path/'after_round_00/edit_result.json').read_text())['protocol'] == 'range_replacement'


def test_invalid_edit_does_not_recompile_or_consume_a_controller_round(tmp_path, stages, monkeypatch):
    from fpga_agent import vivado
    stage_calls = []
    def stage(name, command, run_dir, timeout, *args, **kw):
        source = (run_dir/'candidate.sv').read_text() if (run_dir/'candidate.sv').exists() else ''
        failed = name == 'compile' and 'choose ? first;' in source
        stage_calls.append((name, source))
        return StageResult(name, status='failed' if failed else 'passed', return_code=1 if failed else 0,
            diagnostics=["syntax error near ';' [candidate.sv:2]"] if failed else [], elapsed_seconds=0.01)
    monkeypatch.setattr(vivado, '_stage_result', stage)
    rtl = tmp_path/'initial.sv'; rtl.write_text(BAD)
    calls = []
    def generate(**kw):
        calls.append(kw)
        value = edit() if len(calls) == 1 else dict(schema_version=1,
            base_sha256=hashlib.sha256(BAD.encode()).hexdigest(), replacement=dict(
                start_line=2, end_line=2, new=GOOD.splitlines(keepends=True)[1]))
        if len(calls) == 1: value['base_sha256'] = 'stale'
        return GenerationResponse(json.dumps(value), 'local', 0, 'stop')
    provider = LLMRepairProvider(client=SimpleNamespace(generate=generate), config=RepairModelConfig('local'),
                                 artifact_dir=tmp_path/'model_repairs')
    result = run_controller(task=PublicRTLTask('unseen', PROMPT), initial_candidate_file=rtl,
        run_dir=tmp_path/'controller', tools=TOOLS, config=ControllerConfig(max_rounds=2, total_timeout_seconds=120),
        knowledge_base=VivadoKnowledgeBase([]), repair_provider=provider)
    assert result['passed'] and result['rounds_completed'] == 2 and len(calls) == 2
    assert len([s for name, s in stage_calls if name == 'compile']) == 2
    assert result['attempts'][0]['invalid_edit_retries'][0]['retry_index'] == 0


def test_comment_only_retry_cannot_fake_compiler_progress(tmp_path, stages, monkeypatch):
    from fpga_agent import vivado
    calls = []
    def stage(name, command, run_dir, timeout, *args, **kw):
        calls.append(name)
        return StageResult(name, status='failed', return_code=1,
            diagnostics=["syntax error near ';' [candidate.sv:2]"], elapsed_seconds=0.01)
    monkeypatch.setattr(vivado, '_stage_result', stage)
    rtl = tmp_path/'initial.sv'; rtl.write_text(BAD)
    requests = []
    class Cosmetic:
        def repair(self, request):
            requests.append(request)
            return BAD + '// changed comment only\n'
    result = run_controller(task=PublicRTLTask('unseen', PROMPT), initial_candidate_file=rtl,
        run_dir=tmp_path/'controller', tools=TOOLS, config=ControllerConfig(max_rounds=3, total_timeout_seconds=120),
        knowledge_base=VivadoKnowledgeBase([]), repair_provider=Cosmetic())
    assert not result['passed'] and result['termination_reason'] == 'duplicate_candidate_retries_exhausted'
    assert result['rounds_completed'] == 1 and calls == ['compile']
    assert len(requests) == 3 and all(not r.force_reasoning for r in requests)
    assert all(r.repair_protocol == 'diagnostic_edit' for r in requests)


def test_preflight_failure_retains_historical_compiler_obligation(tmp_path,stages,monkeypatch):
    from fpga_agent import vivado
    calls=[]
    def stage(name,command,run_dir,timeout,*args,**kw):
        source=(run_dir/'candidate.sv').read_text() if (run_dir/'candidate.sv').exists() else ''
        failed=name=='compile' and 'choose ? first;' in source
        return StageResult(name,status='failed' if failed else 'passed',return_code=int(failed),
            diagnostics=['original compiler diagnostic'] if failed else [],elapsed_seconds=.01)
    monkeypatch.setattr(vivado,'_stage_result',stage)
    class Provider:
        def repair(self,request):
            calls.append(request)
            return GOOD.replace('endmodule','assign result=first;\nendmodule') if len(calls)==1 else GOOD
    rtl=tmp_path/'initial.sv';rtl.write_text(BAD)
    result=run_controller(task=PublicRTLTask('unseen',PROMPT),initial_candidate_file=rtl,
        run_dir=tmp_path/'controller',tools=TOOLS,config=ControllerConfig(max_rounds=3,total_timeout_seconds=120),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Provider())
    assert result['passed'] and len(calls)==2
    assert calls[1].failure['category']=='static_check_failed'
    # The edited source was evaluated, not silently re-edited in the retry
    # loop using a compiler diagnostic from a different source hash.
    evaluated=json.loads((tmp_path/'controller/rounds/round_01/evaluation.json').read_text())
    assert evaluated['stop_reason']=='static_check_failed'
    assert calls[1].candidate != BAD and calls[1].failure['category']=='static_check_failed'


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_REAL_VIVADO') != '1', reason='opt-in actual local EDA')
def test_real_vivado_model_authored_edit_changes_compiler_result(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.vivado import verify_rtl_structure
    tools = resolve_vivado_tools()
    bad = tmp_path/'bad.sv'; good = tmp_path/'good.sv'
    bad.write_text(BAD); good.write_text(apply_rtl_edit(BAD, json.dumps(edit()), protocol='anchored_edits'))
    for source, expected in [(bad, False), (good, True)]:
        verdict = verify_rtl_structure(tools=tools, rtl_file=source, design_top='TopModule',
            run_dir=tmp_path/source.stem, task_id='generic_edit', run_synthesis=False, total_timeout=60)
        assert verdict.passed is expected, verdict.to_dict()
    from fpga_agent.vivado import verify_rtl
    tb = tmp_path/'selftest.sv'
    tb.write_text('''module fpga_agent_selftest;
logic choose, first, second; wire result;
TopModule dut(choose, first, second, result);
initial begin
for (integer i=0;i<8;i=i+1) begin
{choose,first,second}=i; #1;
if(result !== (choose ? first : second)) begin
$display("SELFTEST_FAIL"); $finish;
end
end
$display("SELFTEST_PASS"); $finish;
end
endmodule
''')
    checked = verify_rtl(tools=tools, rtl_file=good, testbench_file=tb, support_files=[],
        design_top='TopModule', testbench_top='fpga_agent_selftest', run_dir=tmp_path/'functional',
        task_id='generic_edit', pass_marker='SELFTEST_PASS', simulation_fail_patterns=(r'SELFTEST_FAIL',),
        run_synthesis=False, total_timeout=60)
    assert checked.passed, checked.to_dict()
