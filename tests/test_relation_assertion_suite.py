"""Executable public relationship plumbing, not a claim of model extraction quality."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pyslang
import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_relations import validate_relation
from fpga_agent.expression_relations import expression_scenarios, literal_expression_authority
from fpga_agent.relation_checks import write_bundle, load_bundle, collect_bundle, instrument
from fpga_agent.test_scenarios import render_scenarios
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.self_test import generate_public_self_test
from test_arithmetic_and_partial_graph import adder_prompt


def checksum(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize('width',[2,5,12])
@pytest.mark.parametrize('names',[('west','east','result','alarm'),('p','r','word','flag')])
def test_expressions_reuse_operations_not_standard_flag_answers(width,names):
    a,b,out,flag=names
    prompt=adder_prompt(width,names)
    quote=f'{flag} is 1 when the two operand sign bits differ.'
    prompt+='\n'+quote
    c=extract_design_contract(prompt)
    row=dict(kind='combinational',signals={},parameters=dict(expressions={
        out:f'{a}+{b}',flag:f'{a}[{width-1}] ^ {b}[{width-1}]'}),quotes=[quote])
    relation=validate_relation(row,prompt,c)
    history=expression_scenarios(relation,c)
    for trace in history['traces']:
        for step in trace['steps']:
            left,right=step['inputs'][a],step['inputs'][b]
            assert step['expect'][out]==(left+right)%2**width
            assert step['expect'][flag]==((left^right)>>(width-1))
    assert not literal_expression_authority(relation,c,prompt)[flag]


def test_expected_dependencies_use_computed_values_not_dut_values():
    prompt=adder_prompt(3)
    prompt+='\ns = a + b;\noverflow = s[2];\n'
    c=extract_design_contract(prompt)
    relation=validate_relation(dict(kind='combinational',signals={},parameters={
        'expressions':{'s':'a + b','overflow':'s[2]'}},quotes=['s = a + b;']),prompt,c)
    assert literal_expression_authority(relation,c,prompt)=={'s':True,'overflow':True}
    history=expression_scenarios(relation,c)
    for trace in history['traces']:
        for step in trace['steps']:
            assert step['expect']['overflow']==(step['expect']['s']>>2)
    # Corroborating the dependent formula alone cannot bless its premise.
    unbound=prompt.replace('s = a + b;','The result depends on the operands.').replace('Add these numbers to produce s.','Combine the operands.')
    assert not literal_expression_authority(relation,c,unbound)['overflow']


@pytest.mark.parametrize('expressions',[
    {'s':'overflow','overflow':'s[0]'}, {'s':'private_register'},
    {'s':'a; b'}, {'s':'$random'}, {'overflow':'s[0]'}, {'s':'a=0'},
])
def test_unsafe_missing_and_cyclic_expressions_abstain(expressions):
    prompt=adder_prompt()
    with pytest.raises(ValueError):
        validate_relation(dict(kind='combinational',signals={},parameters={'expressions':expressions},
            quotes=['Add these numbers to produce s.']),prompt,extract_design_contract(prompt))


def build(tmp_path, *, flag_authority=False):
    prompt=adder_prompt(3)
    task=PublicRTLTask('unseen',prompt); contract=extract_design_contract(prompt)
    history=dict(schema_version=1,supported=True,limitations=[],traces=[dict(name='one',steps=[dict(
        inputs={'a':0,'b':0},phase='settled',cycles=0,expect={'s':0,'overflow':1},spec_quote='Add these numbers to produce s.')])])
    source=render_scenarios(history,contract)
    path,packet=write_bundle(tmp_path,task,contract,[dict(name='current_behavior',source=source,
        output_authority={'s':True,'overflow':flag_authority},sidecars={'scenarios.json':history})])
    return task,path,packet


def execute(tmp_path, task, path, packet, statuses):
    rtl=tmp_path/'candidate.sv';rtl.write_text('module TopModule; endmodule')
    log=tmp_path/'simulate.log'
    lines=[]
    for a in packet['components'][0]['assertions']:
        passed=statuses[a['output']]
        lines.append(f"RELATION_LOG 0 RELATION_ASSERT {a['id']} {int(passed)} 1 {int(passed):x}")
        point=a['scenario_point']
        lines.append(f'RELATION_LOG 0 SCENARIO_POINT {point[0]} {point[1]} {point[2]} {int(passed)}')
        if not passed:
            expected=a['expected_value']
            lines.append(f'RELATION_LOG 0 SELFTEST_FAIL trace={point[0]} step={point[1]} output={point[2]} expected={expected} actual=0')
    lines.append('RELATION_LOG 0 RELATION_DONE 0')
    log.write_text('\n'.join(lines)+'\n')
    verification=dict(rtl_file=str(rtl),testbench_file=str(path),stages={
        'compile':{'status':'passed'},'elaborate':{'status':'passed'},
        'simulate':{'status':'failed','return_code':0,'log_file':str(log)}})
    return collect_bundle(verification,path,task,checksum(rtl.read_text()),tmp_path/'collected')


@pytest.mark.parametrize('sum_ok,flag_ok',[(True,False),(False,True),(False,False),(True,True)])
def test_mixed_results_preserve_independent_authority(tmp_path,sum_ok,flag_ok):
    task,path,packet=build(tmp_path)
    assert load_bundle(path,task)
    data=execute(tmp_path,task,path,packet,{'s':sum_ok,'overflow':flag_ok})
    assert len(data['failed'])==int(not sum_ok)
    assert len(data['passed'])==int(sum_ok)
    assert len(data['advisory_failures'])==int(not flag_ok)
    if not flag_ok:
        evidence=data['advisory_failures'][0]
        assert all('output=overflow ' in d for d in evidence['failure']['diagnostics'])
        assert evidence['evidence_scope']=='this_executed_assertion_only'
    for row in data['assertions']:
        assert row['input_history']==[dict(inputs={'a':0,'b':0},phase='settled',cycles=0)]
        assert row['whole_spec_coverage']=='not_proven'


def test_bundle_detects_authority_tampering_without_changing_driver(tmp_path):
    task,path,packet=build(tmp_path)
    packet['components'][0]['assertion_authority']['overflow']=True
    (tmp_path/'relation_suite.json').write_text(json.dumps(packet))
    assert load_bundle(path,task) is None
    data=collect_bundle({},path,task,'unused',tmp_path/'output')
    assert data['reason']=='relation_bundle_binding_invalid' and not data['passed'] and not data['failed']


def test_unbound_failure_cannot_hide_behind_a_trusted_pass(tmp_path):
    task,path,packet=build(tmp_path)
    execute(tmp_path,task,path,packet,{'s':True,'overflow':True})
    log=tmp_path/'simulate.log'
    log.write_text(log.read_text()+'RELATION_LOG 0 SELFTEST_FAIL unsupported_predicate\n')
    rtl=tmp_path/'candidate.sv'
    verification=dict(rtl_file=str(rtl),testbench_file=str(path),stages={
        'compile':{'status':'passed'},'elaborate':{'status':'passed'},
        'simulate':{'status':'failed','return_code':0,'log_file':str(log)}})
    data=collect_bundle(verification,path,task,checksum(rtl.read_text()),tmp_path/'replayed')
    assert data['passed'] and data['unresolved_components']


def test_instrumentation_preserves_activation_scope_and_does_not_trust_output_reads():
    source='''module fpga_agent_selftest;
logic gate,actual,other;
initial begin
if (gate) if (actual !== other) begin $display("SELFTEST_FAIL"); $finish; end
$display("SELFTEST_PASS"); $finish;
end endmodule'''
    changed, rows=instrument(source,{'actual','other'},{'actual':True})
    assert len(rows)==1 and not rows[0]['repair_eligible']
    assert 'if (gate) begin' in changed
    assert not any(d.isError() for d in pyslang.syntax.SyntaxTree.fromText(changed).diagnostics)


def test_arithmetic_sum_and_modified_flag_are_not_blanket_authorized(tmp_path):
    prompt=adder_prompt(8)+"\noverflow is NOT (a[7] XOR b[7])."
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('no new model call')),
        model='local',run_dir=tmp_path,max_tokens=4096,timeout_seconds=0,seed=0)
    packet=load_bundle(Path(result.testbench_file),PublicRTLTask('unseen',prompt))
    assert any(a['output']=='s' and a['repair_eligible'] for c in packet['components'] for a in c['assertions'])
    assert not any(a['output']=='overflow' and a['repair_eligible'] for c in packet['components'] for a in c['assertions'])


def test_current_expression_rebinds_default_flag_without_changing_boundary_inputs(tmp_path):
    from fpga_agent.public_arithmetic import signed_addition_scenarios
    prompt=adder_prompt(3)+'\nThe flag is the XOR of operand sign bits.'
    contract=extract_design_contract(prompt)
    baseline=signed_addition_scenarios(contract,prompt)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'overflow':'a[2] ^ b[2]'}},
             quotes=['The flag is the XOR of operand sign bits.'])
    generated=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('no additional extraction call')),
        model='local',run_dir=tmp_path,max_tokens=4096,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    packet=load_bundle(Path(generated.testbench_file),PublicRTLTask('unseen',prompt))
    arithmetic=next(c for c in packet['components'] if c['name']=='signed_addition_boundaries')
    actual=arithmetic['sidecars']['scenarios.json']
    for before,after in zip(baseline['traces'],actual['traces']):
        for old,new in zip(before['steps'],after['steps']):
            assert old['inputs']==new['inputs'] and old['phase']==new['phase'] and old['cycles']==new['cycles']
            assert old['expect']['s']==new['expect']['s']
            assert new['expect']['overflow']==(new['inputs']['a']^new['inputs']['b'])>>2
    assert all(not a['repair_eligible'] for a in arithmetic['assertions'] if a['output']=='overflow')


def test_reading_to_relation_suite_uses_the_existing_single_call(tmp_path):
    from fpga_agent.generation import GenerationConfig
    from fpga_agent.llm import GenerationResponse
    from fpga_agent.read_router import route_public_reading, routing_prompt
    from fpga_agent.reading_schema import reading_response_format
    from fpga_agent.reasoning import decide_initial_reasoning
    from test_reading_schema import payload
    import jsonschema
    prompt=adder_prompt(3)+'\nThe flag is the XOR of operand sign bits.'
    contract=extract_design_contract(prompt)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'s':'a+b','overflow':'a[2]^b[2]'}},
             quotes=['The flag is the XOR of operand sign bits.'])
    value=payload(prompt,contract,row)
    jsonschema.validate(value,reading_response_format(contract,routing_prompt(contract))['json_schema']['schema'])
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        return GenerationResponse(json.dumps(value),'local',.1,'stop')
    route_public_reading(prompt=prompt,contract=contract,
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=generate),config=GenerationConfig('local'),run_dir=tmp_path,timeout_seconds=60)
    saved=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
    assert len(calls)==1 and saved['relations'][0]['kind']=='combinational'


@pytest.mark.parametrize('packed,index,offset',[('[4:1]',1,0),('[1:4]',1,3),('[-1:-4]',-4,0)])
def test_expression_bit_selection_preserves_actual_public_ranges(packed,index,offset):
    prompt=f'module TopModule(input {packed} bus,output answer);\nanswer = bus[{index}];'
    contract=extract_design_contract(prompt)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'answer':f'bus[{index}]'}},quotes=[prompt.split('\n')[1]])
    relation=validate_relation(row,prompt,contract)
    history=expression_scenarios(relation,contract)
    for trace in history['traces']:
        for step in trace['steps']:
            assert step['expect']['answer']==(step['inputs']['bus']>>offset)&1


def test_wide_indexed_mapping_is_not_restricted_to_scalar_arithmetic():
    prompt='module TopModule(input [1023:0] packed_data,input [7:0] choose,output [3:0] answer);\nSelect the addressed four-bit word.'
    contract=extract_design_contract(prompt)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'answer':'packed_data[choose*4 +: 4]'}},
             quotes=['Select the addressed four-bit word.'])
    history=expression_scenarios(validate_relation(row,prompt,contract),contract)
    for trace in history['traces']:
        for step in trace['steps']:
            assert step['expect']['answer']==(step['inputs']['packed_data']>>(4*step['inputs']['choose']))&15


def test_buggy_implementation_formula_is_not_promoted_to_a_required_answer():
    prompt=adder_prompt(3)+'\nFix the buggy implementation.\ns = a + b;\noverflow = s[2];\n'
    contract=extract_design_contract(prompt)
    row=dict(kind='combinational',signals={},parameters={'expressions':{'s':'a+b','overflow':'s[2]'}},
             quotes=['s = a + b;'])
    relation=validate_relation(row,prompt,contract)
    assert not any(literal_expression_authority(relation,contract,prompt).values())


def test_conflicting_explicit_output_definition_keeps_formula_unconfirmed():
    prompt='module TopModule(input a,b,output flag);\nflag = a ^ b;\nflag must always be zero.'
    contract=extract_design_contract(prompt)
    relation=validate_relation(dict(kind='combinational',signals={},parameters={'expressions':{'flag':'a ^ b'}},
        quotes=['flag = a ^ b;']),prompt,contract)
    assert not literal_expression_authority(relation,contract,prompt)['flag']


@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
def test_same_bundle_adapter_keeps_native_syntax_and_public_interface(tmp_path,kind):
    from test_vector_relation_entry import fixture
    prompt,contract,row=fixture(kind)
    task=PublicRTLTask('unseen',prompt)
    generated=generate_public_self_test(task=task,client=SimpleNamespace(),model='local',run_dir=tmp_path,
        max_tokens=4096,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    assert generated.accepted
    packet=load_bundle(Path(generated.testbench_file),task)
    rows=[a for c in packet['components'] for a in c['assertions']]
    assert rows and all(not a['repair_eligible'] for a in rows)
    assert all(a.get('input_history') and a.get('scenario_point') for a in rows)
    declarations=[]
    for p in contract.ports:
        packed=p.packed_range or (f'[{p.width-1}:0]' if p.width>1 else '')
        declarations.append(f'{p.direction} logic {packed} {p.name}')
    dut='module TopModule('+','.join(declarations)+'); endmodule'
    compilation=pyslang.ast.Compilation()
    compilation.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(Path(generated.testbench_file).read_text()+'\n'+dut))
    errors=[str(d.code) for d in compilation.getAllDiagnostics() if d.isError()]
    assert not errors


@pytest.mark.parametrize('family',['counter','sequence','window','external_fsm','moore_fsm','mealy_fsm'])
def test_temporal_and_state_families_use_bound_assertions_not_an_arithmetic_only_path(tmp_path,family):
    from test_public_relation_entry import sequence_prompt, window_prompt
    from test_state_relation_bridge import external, sequential
    if family=='sequence': prompt,row=sequence_prompt(),None
    elif family=='window': prompt,row=window_prompt(),None
    elif family=='external_fsm': prompt,row=external()
    elif family in {'moore_fsm','mealy_fsm'}: prompt,row=sequential(family=='mealy_fsm')
    else:
        prompt=('module TopModule(input clk,reset,enable,output [3:0] value);\n'
                'The reset input is active high synchronous. Reset value to 2. When enabled count from 2 through 9, then wrap to 2. '
                'When not enabled hold. All sequential logic uses the positive edge of clk.')
        row=dict(kind='counter',signals={'clock':'clk','reset':'reset','enable':'enable','output':'value'},
            parameters={'lower':2,'upper':9,'reset_value':2,'step':1,'enable_value':1,'reset_priority':'reset'},
            quotes=[prompt.split('\n')[1]])
    task=PublicRTLTask('unseen',prompt)
    generated=generate_public_self_test(task=task,client=SimpleNamespace(),model='local',run_dir=tmp_path,
        max_tokens=4096,timeout_seconds=0,seed=0,reading_relation_rows=[row] if row else None)
    assert generated.accepted
    packet=load_bundle(Path(generated.testbench_file),task)
    rows=[a for c in packet['components'] if c.get('sidecars',{}).get('scenarios.json') for a in c['assertions']]
    assert rows and all(a.get('input_history') and a.get('scenario_point') for a in rows)
    if row: assert all(not a['repair_eligible'] for a in rows)
