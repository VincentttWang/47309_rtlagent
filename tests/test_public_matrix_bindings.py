"""Public-data regressions: care masks, axis bindings and real AMD execution.

No hidden tests/reference implementation is used. Coordinate facts are parsed
from public data; only confirmed complete maps can authorize canonical repair.
"""
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_binary_matrix import explicit_binary_matrix
from fpga_agent.self_test import generate_public_self_test, _karnaugh_map_testbench, _deterministic_public_tests
from fpga_agent.verilog_eval import PublicRTLTask


# Exact publicly visible table shape which the previous parser never selected.
PUBLIC_TABLE=('Implement TopModule.\n - input x (4 bits)\n - output f\n'
    "The function is shown below. d is don't-care, which means you may choose any convenient value.\n"
    '                x[1]x[2]\n'
    '  x[3]x[4]   00  01  11  10\n'
    '        00 | d | 0 | d | d |\n'
    '        01 | 0 | d | 1 | 0 |\n'
    '        11 | 1 | 1 | d | d |\n'
    '        10 | 1 | 1 | 0 | d |\n')
CARE={2:0,4:1,6:1,7:0,8:0,9:0,11:1,12:1,14:1}


def canonical_prompt():
    return re.sub(r'x\[([1-4])\]',lambda m:f'x[{int(m[1])-1}]',PUBLIC_TABLE)


def test_public_ordinal_table_is_selected_but_mapping_is_not_claimed_explicit():
    evidence={}
    _,_,values=explicit_binary_matrix(extract_design_contract(PUBLIC_TABLE),PUBLIC_TABLE,evidence=evidence)
    assert {k:v for k,v in values.items() if v is not None}==CARE
    assert len(values)==16 and sum(v is None for v in values.values())==7
    assert evidence['mapping_basis']=='ordinal_labels_unconfirmed'
    assert not evidence['public_indices_verified']
    assert evidence['bindings']['x[4]']==dict(port='x',index=3)
    assert evidence['point_to_input']==sorted(CARE)
    source=_karnaugh_map_testbench(extract_design_contract(PUBLIC_TABLE),PUBLIC_TABLE)
    assert 'if (care)' in source and 'PUBLIC_POINTS_DONE binary_matrix 9' in source
    assert 'point_index' in source and "4'd0: begin care = 1'b0" in source


@pytest.mark.parametrize('literal',[False,True])
def test_matrix_is_selected_without_model_generation_and_records_binding(tmp_path,literal):
    prompt=canonical_prompt() if literal else PUBLIC_TABLE
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('Public matrix must not need model-generated tests')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=60,seed=0,scenario_mode=True)
    assert result.accepted and result.source=='deterministic_public_contract'
    assert result.repair_eligible is literal
    evidence=json.loads((tmp_path/'public_matrix.json').read_text())
    assert evidence['public_indices_verified'] is literal
    assert len(evidence['checked_inputs'])==9 and len(evidence['ignored_inputs'])==7
    assert json.loads((tmp_path/'coverage_inventory.json').read_text())['selected_checks']==['complete_public_karnaugh_map']


def matrix(width,name,output,indices,*,ordinal=False,swap=False,order=0):
    # Generator knows its synthetic bit relation, independent of the parser.
    physical=list(indices)
    labels={bit:(i+1 if ordinal else bit) for i,bit in enumerate(reversed(physical))}
    axes=physical[order:]+physical[:order]
    rows,cols=axes[:width//2],axes[width//2:]
    if swap:rows,cols=cols,rows
    row_values=list(reversed(range(1<<len(rows))))
    col_values=[i^(i>>1) for i in range(1<<len(cols))]
    header=(f' - input {name} ({width} bits)\n - output {output}\n' if ordinal else
            f'module TopModule(input [{physical[0]}:{physical[-1]}] {name},output {output});\n')
    prompt='Implement TopModule.\n'+header+"d denotes a don't-care.\n "
    prompt+=''.join(f'{name}[{labels[i]}]' for i in cols)+'\n '
    prompt+=''.join(f'{name}[{labels[i]}]' for i in rows)+'  '
    prompt+=' '.join(f'{i:0{len(cols)}b}' for i in col_values)+'\n'
    expected={}
    for row in row_values:
        cells=[]
        for col in col_values:
            assignment=dict(zip(rows+cols,f'{row:0{len(rows)}b}'+f'{col:0{len(cols)}b}'))
            number=int(''.join(assignment[b] for b in physical),2)
            value=None if number%5==0 else ((number*5+3)>>(number%3))&1
            expected[number]=value
            cells.append('d' if value is None else str(value))
        prompt+=f'{row:0{len(rows)}b} | '+' | '.join(cells)+' |\n'
    return prompt,expected


@pytest.mark.parametrize('width',[2,3,4,5,6,8])
@pytest.mark.parametrize('layout',['descending','ascending','nonzero','ordinal'])
@pytest.mark.parametrize('swap',[False,True])
def test_renamed_width_range_and_axis_permutations_preserve_cells(width,layout,swap):
    indices=(list(range(width)) if layout=='ascending' else
             list(range(width+3,3,-1)) if layout=='nonzero' else list(reversed(range(width))))
    prompt,expected=matrix(width,'payload','answer',indices,ordinal=layout=='ordinal',swap=swap,order=width//2)
    evidence={};parsed=explicit_binary_matrix(extract_design_contract(prompt),prompt,evidence=evidence)
    assert parsed is not None,prompt
    assert parsed[2]==expected
    assert evidence['public_indices_verified'] is (layout!='ordinal')
    checks,inventory=_deterministic_public_tests(PublicRTLTask('unseen',prompt))
    assert 'complete_public_karnaugh_map' in [reason for _,reason in checks]
    if layout in {'ascending','nonzero'}:
        range_aware = {'complete_public_karnaugh_map', 'signed_addition_boundaries',
                       'literal_partial_graph_histories'}
        assert all(item['status']=='unsupported' for item in inventory
                   if item['check'] not in range_aware)
        assert all(item['status']=='not_applicable' for item in inventory
                   if item['check'] in range_aware - {'complete_public_karnaugh_map'})


@pytest.mark.parametrize('defect',['undefined_d','unknown_cell','all_d','explicit_conflict','duplicate_table','partial_alias'])
def test_uncertain_or_incomplete_table_is_not_silently_repaired(defect):
    prompt=PUBLIC_TABLE
    if defect=='undefined_d':prompt=prompt.replace("d is don't-care",'The following symbols are not explained')
    if defect=='unknown_cell':prompt=prompt.replace('00 | d | 0','00 | z | 0')
    if defect=='all_d':prompt=re.sub(r'\| ([01]) ', '| d ',prompt)
    if defect=='explicit_conflict':prompt=prompt.replace(' - input x (4 bits)\n - output f',
        'module TopModule(input [3:0] x,output f);')
    if defect=='duplicate_table':prompt+='\n'+prompt
    if defect=='partial_alias':prompt=prompt.replace('x[4]','x[8]')
    assert explicit_binary_matrix(extract_design_contract(prompt),prompt) is None


def dut(values,*,ignored=0,flip=None):
    # A test fixture, NOT the production code-generation path.
    entries=' '.join(f"4'd{i}: f=1'b{(1-v if i==flip else v) if v is not None else ignored};"
        for i,v in sorted(values.items()))
    return 'module TopModule(input [3:0] x,output reg f); always @* case(x) '+entries+" default:f=0; endcase endmodule\n"


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('ignored,flip',[(0,None),(1,None),(1,8)])
def test_real_amd_checks_only_defined_cells_and_records_dense_points(tmp_path,ignored,flip):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    prompt=canonical_prompt();contract=extract_design_contract(prompt)
    values={i:CARE.get(i) for i in range(16)}
    rtl=tmp_path/'dut.sv';rtl.write_text(dut(values,ignored=ignored,flip=flip))
    test_dir=tmp_path/'test'
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No model test generator')),
        model='local',run_dir=test_dir,max_tokens=2048,timeout_seconds=60,seed=0,scenario_mode=True)
    evaluation=evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=resolve_vivado_tools(),self_testbench_file=Path(result.testbench_file),
        self_test_repair_eligible=result.repair_eligible,defer_synthesis=True,lint_enabled=False,total_timeout=90)
    points=evaluation['executed_public_points']
    assert points['status']=='complete',evaluation
    assert len(points['passed'])+len(points['failed'])==9
    assert len(points['failed'])==(0 if flip is None else 1)
    assert evaluation['passed'] is (flip is None)


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_ordinal_interpretation_finds_wrong_axis_code_without_auto_authority(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    # The same wrong row/column ordering observed in generated RTL, not a ref.
    wrong={i:int(i in {6,8,9,12,13}) for i in range(16)}
    rtl=tmp_path/'dut.sv';rtl.write_text(dut(wrong))
    test=generate_public_self_test(task=PublicRTLTask('unseen',PUBLIC_TABLE),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No model test generator')),
        model='local',run_dir=tmp_path/'test',max_tokens=2048,timeout_seconds=60,seed=0,scenario_mode=True)
    evaluation=evaluate_public_candidate(task=PublicRTLTask('unseen',PUBLIC_TABLE),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=resolve_vivado_tools(),self_testbench_file=Path(test.testbench_file),
        self_test_repair_eligible=test.repair_eligible,defer_synthesis=True,lint_enabled=False,total_timeout=90)
    assert not test.repair_eligible
    assert evaluation['self_test']['status']=='advisory_failed'
    failure=evaluation['advisory_counterexample']['failure']
    history=json.loads((tmp_path/'test/scenarios.json').read_text())
    point=next(i for i,step in enumerate(history['traces'][0]['steps']) if step['inputs']=={'x':8})
    assert any(f'trace=0 step={point} output=f expected=0 actual=1' in d for d in failure['diagnostics'])
    assert evaluation['failure'] is None  # Mapping convention alone cannot rewrite RTL.


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('indices',[list(range(4)),list(range(7,3,-1))])
def test_real_amd_declared_noncanonical_indices_keep_physical_bit_positions(tmp_path,indices):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    prompt,values=matrix(4,'x','f',indices,swap=True,order=1)
    rtl=tmp_path/'dut.sv'
    rtl.write_text(dut(values,ignored=1).replace('input [3:0] x',f'input [{indices[0]}:{indices[-1]}] x'))
    test=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No model test generator')),
        model='local',run_dir=tmp_path/'test',max_tokens=2048,timeout_seconds=60,seed=0,scenario_mode=True)
    assert test.repair_eligible
    evaluation=evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=rtl,
        run_dir=tmp_path/'evaluation',tools=resolve_vivado_tools(),self_testbench_file=Path(test.testbench_file),
        self_test_repair_eligible=True,defer_synthesis=True,lint_enabled=False,total_timeout=90)
    assert evaluation['passed'],evaluation
    assert len(evaluation['executed_public_points']['passed'])==sum(v is not None for v in values.values())
