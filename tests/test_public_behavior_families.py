"""Synthetic public contracts, renamed roles, real AMD execution and replay.

No reference implementation or hidden benchmark test is accessed. DUT fixtures
are deliberately simple and independently constructed from synthetic examples.
"""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_waveform import explicit_combinational_observations
from fpga_agent.public_state_logic import extract_state_logic
from fpga_agent.self_test import generate_public_self_test
from fpga_agent.verilog_eval import PublicRTLTask


def generate(prompt,directory):
    return generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('Public behavior must not call a model')),
        model='local',run_dir=directory,max_tokens=2048,timeout_seconds=0,seed=0)


def waveform(names=('alpha','beta','result')):
    a,b,q=names
    return (f'Implement TopModule.\n - input {a}\n - input {b}\n - output {q}\n'
        'Implement a combinational circuit from these simulation waveforms.\n'
        f'time {b} {q} {a}\n0ns 0 0 0\n5ns 0 1 1\n10ns 1 0 1\n15ns 1 1 0\n')


@pytest.mark.parametrize('names',[('alpha','beta','result'),('west','east','parity')])
def test_waveform_literal_columns_and_known_values_are_bound_without_inference(tmp_path,names):
    prompt=waveform(names)
    inputs,outputs,points=explicit_combinational_observations(extract_design_contract(prompt),prompt)
    assert points=={(0,0):{(names[2],0):0},(1,0):{(names[2],0):1},
                    (1,1):{(names[2],0):0},(0,1):{(names[2],0):1}}
    test=generate(prompt,tmp_path)
    assert test.accepted and test.repair_eligible
    assert (tmp_path/'public_observations.json').exists()


@pytest.mark.parametrize('defect',['contradiction','duplicate_header','wrong_column','clock','malformed_cell'])
def test_invalid_waveform_does_not_become_an_oracle(defect):
    prompt=waveform()
    if defect=='contradiction':prompt+='20ns 0 1 0\n'
    if defect=='duplicate_header':prompt+='\n'+prompt
    if defect=='wrong_column':prompt=prompt.replace('time beta result alpha','time beta result unbound')
    if defect=='clock':prompt=prompt.replace(' - input alpha',' - input clk\n - input alpha')
    if defect=='malformed_cell':prompt=prompt.replace('10ns 1 0 1','10ns 1 7 1')
    assert explicit_combinational_observations(extract_design_contract(prompt),prompt) is None


def test_unknown_and_unobserved_waveform_cells_are_not_filled(tmp_path):
    prompt=waveform().replace('10ns 1 0 1','10ns 1 x 1').replace('15ns 1 1 0','15ns x 1 0')
    test=generate(prompt,tmp_path)
    data=json.loads((tmp_path/'public_observations.json').read_text())
    assert len(data['points'])==2 and data['whole_spec_coverage']=='not_proven'
    assert 'PUBLIC_POINTS_DONE waveform 2' in Path(test.testbench_file).read_text()


def test_upload_default_uses_the_renamed_user_directory_only():
    script=(Path(__file__).resolve().parents[1]/'scripts/upload_cloud_test.ps1').read_text(encoding='utf-8')
    assert '$remoteCode = "/workspace/WYH_FPGA_SocChina/$ReleaseName"' in script
    assert '/workspace/fpga_agent_releases/' not in script


def graph(width=3,names=('present','request','successor','tap'),multi=False):
    state,control,next_port,tap=names
    prompt=(f'Implement TopModule.\n - input {state} ({width} bits)\n - input {control}\n'
        f' - output {next_port} ({width} bits)\n - output {tap}\nState machine:\n')
    for i in range(width):
        for value in (0,1):prompt+=f' N{i} ({i%2}) --{value}--> N{(i+1+value)%width}\n'
    prompt+='Assume one-hot code '+state+f'[{width-1}:0] = '+', '.join(
        f'{1<<i:0{width}b}(N{i})' for i in range(width))+'.\n'
    prompt+=f'The next-state vector {next_port} is combinational. '
    prompt+=f'The output signal {tap} should be the input of state flip-flop {state}[1].\n'
    if multi:prompt+='The current state can be a combination of multiple states.\n'
    return prompt


@pytest.mark.parametrize('width',[3,4,5])
@pytest.mark.parametrize('names',[('present','request','successor','tap'),('storage','condition','future','selected')])
@pytest.mark.parametrize('multi',[False,True])
def test_graph_ports_widths_and_multi_hot_bindings(tmp_path,width,names,multi):
    prompt=graph(width,names,multi)
    table=extract_state_logic(extract_design_contract(prompt),prompt)
    assert table is not None and table.multi_hot is multi and table.one_hot
    assert table.state==names[0] and table.control==names[1]
    assert table.encodings=={f'N{i}':1<<i for i in range(width)}
    result=generate(prompt,tmp_path)
    assert result.accepted and result.repair_eligible
    assert (tmp_path/'public_state_logic.json').exists()


@pytest.mark.parametrize('one_hot',[False,True])
@pytest.mark.parametrize('labels',[('IDLE','READ','WAIT'),('Pear','Apple','Plum')])
def test_named_literal_graph_encoding_does_not_require_numeric_state_names(one_hot,labels):
    prompt=graph()
    for i,name in enumerate(labels):prompt=prompt.replace(f'N{i}',name)
    encoded={name:(1<<i if one_hot else i) for i,name in enumerate(labels)}
    prefix='Assume one-hot code' if one_hot else 'Use these binary state assignments'
    prompt=prompt[:prompt.index('Assume one-hot code')]+prefix+': '+', '.join(
        f"{name}=3'b{value:03b}" for name,value in encoded.items())+'. The next-state vector successor is combinational. '
    prompt+='The output signal tap should be the input of state flip-flop present[1].'
    table=extract_state_logic(extract_design_contract(prompt),prompt)
    assert table is not None and table.encodings==encoded and table.one_hot is one_hot


@pytest.mark.parametrize('defect',['missing_edge','duplicate_edge','conflicting_output','missing_encoding','out_of_range_binding','unbound_output'])
def test_graph_uncertainty_never_gets_repaired_by_assumption(defect):
    prompt=graph()
    if defect=='missing_edge':prompt=prompt.replace(' N0 (0) --0--> N1\n','')
    if defect=='duplicate_edge':prompt+=' N0 (0) --0--> N1\n'
    if defect=='conflicting_output':prompt=prompt.replace('N0 (0) --1','N0 (1) --1')
    if defect=='missing_encoding':prompt=prompt.replace('100(N2)','')
    if defect=='out_of_range_binding':prompt=prompt.replace('present[1]','present[9]')
    if defect=='unbound_output':prompt=prompt.replace('next-state vector successor','a vector successor')
    assert extract_state_logic(extract_design_contract(prompt),prompt) is None


def numeric_table():
    return ('Implement TopModule.\n - input clk\n - input choice\n - input current (2 bits)\n'
        ' - output next_bit\n - output observed\nImplement output and next state logic.\n'
        'The output next_bit is destination[1] of the next state signal.\n'
        'Present state input current[1:0] | Next state destination[1:0] when choice=0, Next state destination[1:0] when choice=1 | Output observed\n'
        '00 | 01, 10 | 0\n01 | 10, 00 | 1\n10 | 00, 01 | 0\n')


def test_numeric_table_checks_partial_next_output_without_a_sampling_clock(tmp_path):
    prompt=numeric_table();table=extract_state_logic(extract_design_contract(prompt),prompt)
    assert table is not None and not table.one_hot
    result=generate(prompt,tmp_path)
    source=Path(result.testbench_file).read_text()
    assert 'clk=clock_value' in source and 'check_point(public_codes[i],v,1)' in source
    assert 'PUBLIC_POINTS_DONE state_logic 24' in source
    assert "public_codes[2]=2'd2" in source and "public_codes[3]=" not in source
    bad=prompt.replace('current[1:0]','current[3:0]')
    assert extract_state_logic(extract_design_contract(bad),bad) is None


def serial_counter(width=4,order='most',names=('move','subtract','serial','word')):
    move,count,serial,word=names
    return (f'Implement TopModule.\n - input clk\n - input {move}\n - input {count}\n'
        f' - input {serial}\n - output {word} ({width} bits)\n'
        f'Implement a shift register that also acts as a down counter. Data is shifted in {order}-significant-bit first when {move} is 1. '
        f'The number is decremented when {count} is 1. Both controls together are unspecified. '
        'All sequential logic is triggered on the positive edge of the clock.\n')


@pytest.mark.parametrize('width',[2,5,9])
@pytest.mark.parametrize('order',['most','least'])
def test_composite_serial_counter_width_order_and_control_binding(tmp_path,width,order):
    prompt=serial_counter(width,order,('transfer','reduce','bit_in','value'))
    result=generate(prompt,tmp_path)
    assert result.accepted and not result.repair_eligible
    assert result.reason=='serial_load_modular_decrement'
    source=Path(result.testbench_file).read_text()
    assert 'transfer=1; reduce=0;' in source
    assert f'pattern[{str(width)+"-1-j" if order=="most" else "j"}]' in source
    assert 'transfer=1; reduce=1' not in source


def test_saturating_counter_is_not_silently_treated_as_modular(tmp_path):
    result=generate(serial_counter()+' Stop at the minimum; do not underflow.',tmp_path)
    assert not result.accepted and result.source=='deterministic_only'


def bcd(digits=3,names=('reset','digits','enables')):
    reset,word,enable=names
    return (f'Implement TopModule.\n - input clk\n - input {reset}\n'
        f' - output {word} ({digits*4} bits)\n - output {enable} ({digits-1} bits)\n'
        f'Implement a {digits}-digit BCD counter. Each decimal digit is encoded using 4 bits: '
        f'{word}[3:0] is the ones digit, {word}[7:4] is the tens digit, etc. '
        f'For digits [{digits-1}:1], also output an enable signal indicating when each of the upper digits should be incremented. '
        'Include a synchronous active-high reset. All sequential logic is triggered on the positive edge of the clock.\n')


@pytest.mark.parametrize('digits',[2,3,4,5])
def test_decimal_recurrence_is_not_fixed_to_four_digits_or_reset_value(tmp_path,digits):
    result=generate(bcd(digits,('rst','value','carry_out')),tmp_path)
    assert result.accepted and result.reason=='decimal_counter_recurrence'
    source=Path(result.testbench_file).read_text()
    assert f'for(j=0;j<{digits};' in source
    assert 'expected=previous' in source
    assert 'rst=1\'b1' in source
    assert 'carry_out ===' not in source  # Public bit order is not specified.


def graph_dut(width=3,priority=False):
    lines=[f'module TopModule(input [{width-1}:0] present,input request,output reg [{width-1}:0] successor,output tap);',
           'assign tap=successor[1]; always @* begin successor=0;']
    for i in range(width):
        prefix='else ' if priority and i else ''
        lines.append(f"{prefix}if(present[{i}]) successor=successor | (request ? {width}'d{1<<((i+2)%width)} : {width}'d{1<<((i+1)%width)});")
    return '\n'.join(lines+['end endmodule'])


def serial_dut(width=4,wrong=False):
    rhs=f'{{serial,word[{width-2}:0]}}' if wrong else f'{{word[{width-2}:0],serial}}'
    return (f'module TopModule(input clk,move,subtract,serial,output reg [{width-1}:0] word); '
        f'always @(posedge clk) if(move) word<={rhs}; else if(subtract) word<=word-1\'b1; endmodule')


def bcd_dut(digits=3,wrong=False,initial=0):
    enables='{'+', '.join(f"(digits[{4*i-1}:0]=={4*i}'h{'9'*i})" for i in range(digits-1,0,-1))+'}'
    parts=[f'module TopModule(input clk,reset,output reg [{digits*4-1}:0] digits,output [{digits-2}:0] enables);',
           f'assign enables={enables};', f"always @(posedge clk) if(reset) digits<={digits*4}'h{initial}; else begin"]
    for i in range(digits):
        condition="1'b1" if i==0 else (f"digits[{4*i-1}:{4*i-4}]==4'd9" if wrong else
            f"digits[{4*i-1}:0]=={4*i}'h{'9'*i}")
        parts.append(f"if({condition}) digits[{4*i+3}:{4*i}] <= digits[{4*i+3}:{4*i}]==9 ? 4'd0 : digits[{4*i+3}:{4*i}]+4'd1;")
    return '\n'.join(parts+['end endmodule'])


def evaluate_actual(tmp_path,prompt,source):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    test=generate(prompt,tmp_path/'test');assert test.accepted
    rtl=tmp_path/'dut.sv';rtl.write_text(source,encoding='utf-8')
    return evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=rtl,
        run_dir=tmp_path/'execution',tools=resolve_vivado_tools(),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=test.repair_eligible,
        defer_synthesis=True,lint_enabled=False,total_timeout=120)


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
@pytest.mark.parametrize('family,wrong',[(family,wrong) for family in ('waveform','graph','numeric','serial','bcd') for wrong in (False,True)])
def test_real_amd_public_families_catch_errors_and_retain_scoped_points(tmp_path,family,wrong):
    if family=='waveform':
        prompt=waveform();source='module TopModule(input alpha,beta,output result); assign result=alpha'+('|' if wrong else '^')+'beta; endmodule'
    elif family=='graph':prompt=graph(multi=True);source=graph_dut(priority=wrong)
    elif family=='numeric':
        prompt=numeric_table()
        source=('module TopModule(input clk,choice,input [1:0] current,output reg next_bit,observed); always @* begin '
            "observed=(current==1); case(current) 0:next_bit=choice; 1:next_bit=~choice; 2:next_bit=0; default:next_bit=1'bx; endcase end endmodule")
        if wrong:source=source.replace('0:next_bit=choice','0:next_bit=~choice')
    elif family=='serial':prompt=serial_counter();source=serial_dut(wrong=wrong)
    else:prompt=bcd();source=bcd_dut(wrong=wrong,initial=17)
    result=evaluate_actual(tmp_path,prompt,source)
    assert result['passed'] is (not wrong),result
    points=result['executed_public_points']
    assert points['status']=='complete',result
    assert bool(points['failed']) is wrong
    assert result['requires_candidate_review']  # Observations are not whole-spec proof.


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_counterexample_repair_replays_fixed_serial_suite(tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.controller import ControllerConfig,run_controller
    from fpga_agent.knowledge import VivadoKnowledgeBase
    prompt=serial_counter(width=5);test=generate(prompt,tmp_path/'test')
    rtl=tmp_path/'dut.sv';rtl.write_text(serial_dut(5,wrong=True))
    class Repair:
        def repair(self,request):
            assert request.failure['rtl_repair_allowed']
            assert any('serial_count' in line for line in request.failure['diagnostics'])
            return serial_dut(5)
    result=run_controller(task=PublicRTLTask('unseen',prompt),initial_candidate_file=rtl,
        run_dir=tmp_path/'controller',tools=resolve_vivado_tools(),
        config=ControllerConfig(max_rounds=2,total_timeout_seconds=180),
        knowledge_base=VivadoKnowledgeBase([]),repair_provider=Repair(),
        self_testbench_file=Path(test.testbench_file),self_test_repair_eligible=True,
        require_behavioral_verification=True)
    assert result['best_round']==1 and result['passed'],result
    assert Path(result['best_candidate_file']).read_text().strip()==serial_dut(5).strip()


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_unknown_decimal_start_is_unverified_not_a_fabricated_reset_defect(tmp_path):
    source=("module TopModule(input clk,reset,output [11:0] digits,output [1:0] enables); "
            "assign digits=12'bx; assign enables=0; endmodule")
    result=evaluate_actual(tmp_path,bcd(),source)
    assert result['self_test']['status']=='unavailable',result
    assert result['behavioral_verification']=='unverified'
    assert result['failure'] is None and not result.get('advisory_counterexample')


@pytest.mark.skipif(os.getenv('FPGA_AGENT_REAL_VIVADO')!='1',reason='explicit actual AMD integration')
def test_real_amd_renamed_lsb_first_negative_edge_composite(tmp_path):
    prompt=serial_counter(7,'least',('transfer','reduce','incoming','value')).replace('positive edge','negative edge')
    source=("module TopModule(input clk,transfer,reduce,incoming,output reg [6:0] value); "
            "always @(negedge clk) if(transfer) value<={incoming,value[6:1]}; "
            "else if(reduce) value<=value-1'b1; endmodule")
    result=evaluate_actual(tmp_path,prompt,source)
    assert result['passed'] and not result['executed_public_points']['failed'],result
