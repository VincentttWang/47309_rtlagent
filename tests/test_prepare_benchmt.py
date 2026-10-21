"""Data-only packaging: public bytes, evaluator isolation and no silent fallback."""
import json
from pathlib import Path

import pytest

from scripts.prepare_benchmt import prepare, reference_copy, sha
from scripts.bench import resolve_task_pool


def dataset(tmp_path, *, mismatch=False, invalid=False):
    root=tmp_path/'raw';(root/'datasets').mkdir(parents=True)
    reference='module RefModule(input a,output z); assign z=a; endmodule'
    test='module tb; reg a; wire x,y; TopModule dut(a,x); RefModule ref_dut(a,y); endmodule'
    (root/'datasets/verilogeval_human_v2.json').write_text(json.dumps([
        {'name':'synthetic','reference':reference,'test':test}]),encoding='utf-8')
    directory=root/'expanded_cases/by_source/verilogeval_v2/case_0000/variants/operator_substitution'
    directory.mkdir(parents=True)
    meta={'case_id':'VE2_case_0000_operator_substitution','task_id':'VerilogEvalHumanV2-synthetic',
          'top_module':'TopModule','shift_category':'operator_substitution'}
    (directory/'case.json').write_text(json.dumps(meta),encoding='utf-8')
    prompt=b'Implement TopModule.\r\n - input a\r\n - output z\r\nThe output is the inverse of a.\r\n'
    (directory/'description.txt').write_bytes(prompt)
    rtl='module TopModule(input a,output '+('different' if mismatch else 'z')+'); '+(
        'broken syntax' if invalid else 'assign '+('different' if mismatch else 'z')+'=~a;')+' endmodule'
    (directory/'golden_rtl.sv').write_text(rtl,encoding='utf-8')
    return root,directory,prompt,rtl,test


def test_preparation_changes_only_layout_and_reference_module_identity(tmp_path):
    root,directory,prompt,rtl,test=dataset(tmp_path)
    output=tmp_path/'prepared';manifest=prepare(root,output)
    assert manifest['prepared_count']==1 and manifest['quarantined_count']==0
    tasks=resolve_task_pool(output)
    assert len(tasks)==1 and tasks[0].parent==output
    task=tasks[0]
    assert (task/'prompt.txt').read_bytes()==prompt
    assert not (task/'interface.txt').exists()  # No answers/ports derived from reference.
    assert (task/'reference/solution.sv').read_text()==rtl
    assert (task/'ref.sv').read_text()==rtl.replace('module TopModule','module RefModule')
    assert (task/'tb.sv').read_text()==test
    assert manifest['cases'][0]['prompt_sha256']==sha(prompt)
    assert manifest['fixture_validation'].startswith('pending')
    assert not manifest['solver_changed'] and not manifest['scorer_changed']


@pytest.mark.parametrize('bad',['mismatch','invalid','missing_test'])
def test_incompatible_evaluator_assets_are_quarantined_not_repaired(tmp_path,bad):
    root,_,_,_,_=dataset(tmp_path,mismatch=bad=='mismatch',invalid=bad=='invalid')
    if bad=='missing_test':
        p=root/'datasets/verilogeval_human_v2.json';records=json.loads(p.read_text());records[0]['test']=''
        p.write_text(json.dumps(records))
    output=tmp_path/'prepared';result=prepare(root,output)
    assert result['prepared_count']==0 and result['quarantined_count']==1
    assert not list(output.glob('Prob*'))
    assert json.loads((output/'quarantine.json').read_text())[0]['reasons']


def test_existing_outputs_and_raw_dataset_are_not_overwritten(tmp_path):
    root,_,_,_,_=dataset(tmp_path)
    with pytest.raises(FileExistsError):prepare(root,root)
    with pytest.raises(ValueError):prepare(root,root/'new_output')
    output=tmp_path/'prepared';prepare(root,output)
    before={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    with pytest.raises(FileExistsError):prepare(root,output)
    assert before=={p.relative_to(output):p.read_bytes() for p in output.rglob('*') if p.is_file()}


@pytest.mark.parametrize('prefix',['// module TopModule();\n','/* module TopModule(); */\n','// 保留注释\n'])
def test_evaluator_rename_is_not_a_global_text_replacement(prefix):
    source=prefix+'module TopModule(input a,output z); initial $display("TopModule"); assign z=a; endmodule : TopModule'
    renamed=reference_copy(source)
    assert renamed==prefix+'module RefModule(input a,output z); initial $display("TopModule"); assign z=a; endmodule : RefModule'
    with pytest.raises(ValueError):reference_copy(source+'\nmodule TopModule(); endmodule')


def test_no_cases_aborts_before_output_creation(tmp_path):
    root,case,_,_,_=dataset(tmp_path)
    # Relocate only this test fixture metadata; no filesystem deletion needed.
    (case/'case.json').rename(case/'not_a_case.json')
    output=tmp_path/'prepared'
    with pytest.raises(ValueError):prepare(root,output)
    assert not output.exists()
