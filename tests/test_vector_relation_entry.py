"""Executor/transport tests, NOT evidence that a live reader understands prose.

Rows below are explicit fixtures. The optional live reading audit is reported
separately; a mock response must never be called an extraction success.
"""
import copy
import os
import json
from types import SimpleNamespace

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.public_relations import validate_relation, reading_relations, resolve_relations
from fpga_agent.vector_relations import vector_scenarios, _update, vector_schema
from fpga_agent.read_router import routing_prompt
from fpga_agent.self_test import generate_public_self_test, _deterministic_public_tests
from fpga_agent.test_scenarios import validate_scenarios, render_scenarios
from fpga_agent.verilog_eval import PublicRTLTask


def fixture(kind='vector_modes', width=8, suffix='', ascending=False):
    s={role:name+suffix for role,name in dict(clock='pulse',output='result').items()}
    p=dict(priority=['reset','update'],reset_value=0)
    if kind=='priority_encode':
        s=dict(data='request'+suffix,output='position'+suffix)
        p=dict(direction='highest',empty=None,index_origin='physical')
    elif kind=='vector_modes':
        s.update(load='write'+suffix,data='payload'+suffix,selector='choice'+suffix)
        p=dict(priority=['load','update'],load_active=1,modes=[
            dict(code=i,operation=op,distance=d) for i,op,d in
            [(0,'hold',0),(1,'rotate_left',1),(2,'logical_right',2),(3,'arithmetic_right',2)]])
    elif kind=='sticky_event':
        s.update(reset='reset'+suffix,data='sample'+suffix)
        p.update({'from':0,'to':1,'history_reset':'unspecified'})
    elif kind=='enabled_slices':
        s.update(data='payload'+suffix,enable='lane'+suffix)
        p=dict(priority=['update'],slice_width=width//2,enable_value=1,lane_order=[1,0] if ascending else [0,1])
    elif kind=='galois_feedback':
        s.update(reset='reset'+suffix)
        p.update(direction='right',taps=[width-1,1])
        p['reset_value']=1
    elif kind=='cell_update':
        s.update(load='write'+suffix,data='payload'+suffix)
        p=dict(priority=['load','update'],load_active=0,table=[0,1,1,1,1,0,0,0],boundary='wrap')
    if 'load' in s:
        p['load_expression']=s['data']
    widths={'clock':1,'reset':1,'load':1,'selector':2,'enable':2,'data':width,'output':(4 if kind=='priority_encode' else width)}
    decl=[]
    for role,name in s.items():
        w=widths[role];bounds=(f'[0:{w-1}]' if ascending else f'[{w-1}:0]') if w>1 else ''
        decl.append(f'{"output logic" if role=="output" else "input"} {bounds} {name}')
    prose='Retain and update the public word according to the specified control mapping.'
    if 'clock' in s:prose+=f' All sequential logic uses the positive edge of {s["clock"]}.'
    if 'reset' in s:prose+=' The reset input is active high synchronous.'
    prompt='module TopModule('+','.join(decl)+');\n'+prose
    contract=extract_design_contract(prompt)
    row=dict(kind=kind,signals=s,parameters=p,quotes=[prose])
    return prompt,contract,row


@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
@pytest.mark.parametrize('width,suffix,ascending',[(4,'',False),(8,'_renamed',True),(12,'_bus',False)])
def test_typed_executor_transport_and_bounds(kind,width,suffix,ascending,tmp_path):
    prompt,c,row=fixture(kind,width,suffix,ascending)
    r=validate_relation(row,prompt,c)
    history=vector_scenarios(r,c)
    assert not validate_scenarios(history,c,prompt)
    source=render_scenarios(history,c)
    assert 'SELFTEST_PASS' in source and c.design_top+' dut(' in source
    assert row['signals']['output'] in source
    # No new generation call and no fabricated literal authority.
    result=generate_public_self_test(task=PublicRTLTask('unseen',prompt),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No extra model call')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=0,seed=0,
        reading_relation_rows=[row])
    assert result.accepted and not result.repair_eligible
    assert result.confidence=='per_assertion_authority'
    assert json.loads((tmp_path/'public_behavior_resolution.json').read_text())['selected_vector']['kind']==kind
    assert vector_schema(c) in routing_prompt(c)


def test_runtime_does_not_fall_back_to_old_sentence_oracles():
    from test_public_verification_boundaries import capture_prompt
    from pathlib import Path
    import fpga_agent.self_test as module
    forbidden={'per_bit_sticky_event_public_contract','independent_slices_public_contract',
        'explicit_rotation_modes_public_contract','arithmetic_shift_public_contract',
        'priority_encoder_public_contract','galois_lfsr_public_contract','cellular_public_truth_table'}
    _, inventory=_deterministic_public_tests(PublicRTLTask('unseen',capture_prompt()))
    assert not forbidden & {item['check'] for item in inventory}
    # Deleted legacy dispatch cannot be silently restored behind another phrase.
    text=Path(module.__file__).read_text()
    assert 'def _arithmetic_shift_testbench' not in text
    assert 'def _galois_lfsr_testbench' not in text


def test_reject_incomplete_conflicting_and_injected_relations():
    prompt,c,row=fixture()
    for mutate in [lambda r:r['parameters']['modes'].pop(),
                   lambda r:r['parameters']['modes'][0].update(operation='exec'),
                   lambda r:r['signals'].update(output='private_q'),
                   lambda r:r['parameters'].update(priority=['update','load']),
                   lambda r:r.update(quotes=['not in public text'])]:
        bad=copy.deepcopy(row);mutate(bad)
        assert not reading_relations({'behavior_relations':[bad]},prompt,c)['relations']
    other=copy.deepcopy(row);other['parameters']['modes'][1]['operation']='rotate_right'
    assert resolve_relations([row,other],prompt,c)[2]['selected_vector'] is None


@pytest.mark.parametrize('n',[3,5,12])
def test_mode_operations_against_independent_bit_lists(n):
    for old in range(1 << min(n,6)):
        bits=[old>>i & 1 for i in range(n)]
        for distance in [1,n,n+1]:
            for op in ['rotate_left','rotate_right','logical_left','logical_right','arithmetic_right']:
                expected=[]
                for i in range(n):
                    j=i-distance if op.endswith('left') else i+distance
                    expected.append(bits[j%n] if op.startswith('rotate') else bits[j] if 0<=j<n else bits[-1] if op=='arithmetic_right' else 0)
                p=dict(modes=[dict(code=0,operation=op,distance=distance)])
                assert _update('vector_modes',p,old,0,0,0,n,tuple(range(n)),0)==sum(b<<i for i,b in enumerate(expected))


def test_semantic_changes_change_expectations_not_just_family_labels():
    prompt,c,row=fixture()
    original=vector_scenarios(validate_relation(row,prompt,c),c)
    other=copy.deepcopy(row)
    other['parameters']['modes'][1]['operation']='rotate_right'
    assert vector_scenarios(validate_relation(other,prompt,c),c)!=original
    other=copy.deepcopy(row)
    other['parameters']['modes'][3]['operation']='logical_right'
    assert vector_scenarios(validate_relation(other,prompt,c),c)!=original


def test_slice_enable_mapping_uses_physical_labels_not_names_or_positions():
    p=dict(slice_width=4,enable_value=1,lane_order=[0,1])
    # An ascending [0:1] control has physical bit 1 at packed significance 0.
    # Control bit 0, not "first listed" or LSB, owns the low output slice here.
    assert _update('enabled_slices',p,0,0xab,0,1,8,tuple(range(8)),0,(1,0))==0xa0
    assert _update('enabled_slices',p,0,0xab,0,2,8,tuple(range(8)),0,(1,0))==0x0b


def test_bounded_driver_does_not_starve_later_selectors():
    prompt,c,row=fixture()
    prompt=prompt.replace('[1:0] choice','[3:0] choice')
    c=extract_design_contract(prompt);row['quotes']=[prompt.split('\n')[1]]
    row['parameters']['modes']=[dict(code=i,operation='logical_right',distance=i+1) for i in range(16)]
    history=vector_scenarios(validate_relation(row,prompt,c),c)
    seen={step['inputs']['choice'] for trace in history['traces'] for step in trace['steps'] if step['inputs']['write']==0}
    assert seen==set(range(16))
    assert not validate_scenarios(history,c,prompt)


def test_unknown_capture_history_never_gets_a_zero_default():
    prompt,c,row=fixture('sticky_event')
    history=vector_scenarios(validate_relation(row,prompt,c),c)
    # For rising capture, first post-reset all-ones sample is ambiguous.
    trace=history['traces'][1]
    assert trace['steps'][0]['expect']=={row['signals']['output']:0}
    assert trace['steps'][1]['expect']=={}


def test_no_implicit_reset_or_physical_tap_numbering():
    prompt,c,row=fixture('galois_feedback')
    bad=copy.deepcopy(row);bad['parameters']['taps']=[c.ports[1].width]
    with pytest.raises(ValueError):validate_relation(bad,prompt,c)
    del row['parameters']['reset_value']
    with pytest.raises(ValueError):validate_relation(row,prompt,c)


def test_advisory_events_survive_driver_binding_without_overriding_facts(tmp_path):
    from fpga_agent.test_scenarios import bound_scenarios,scenario_contract
    prompt,c,row=fixture()
    changed=prompt.replace('All sequential logic uses the positive edge of pulse.',
        'The word samples only when pulse makes a low-to-high transition.')
    assert not extract_design_contract(changed).clock_ports
    row['quotes']=[changed.split('\n')[1]]
    row['parameters']['event']={'clock_edge':'posedge'}
    result=generate_public_self_test(task=PublicRTLTask('unseen',changed),
        client=SimpleNamespace(generate=lambda **kw:pytest.fail('No extra model call')),
        model='local',run_dir=tmp_path,max_tokens=2048,timeout_seconds=0,seed=0,reading_relation_rows=[row])
    assert result.accepted and not result.repair_eligible
    from pathlib import Path
    path=Path(result.testbench_file);task=PublicRTLTask('unseen',changed)
    assert scenario_contract(path,task).clock_edge=='posedge'
    assert bound_scenarios(path,task) is not None
    packet=json.loads((tmp_path/'vector_relation.json').read_text())
    packet['prompt_sha256']='different task'
    (tmp_path/'vector_relation.json').write_text(json.dumps(packet))
    assert bound_scenarios(path,task) is None
    row['quotes']=[prompt.split('\n')[1]]
    row['parameters']['event']['clock_edge']='negedge'
    with pytest.raises(ValueError):validate_relation(row,prompt,c)


def reader_case(kind,variant=False):
    """Public paraphrases; expected relation stays OUT of the model request."""
    original,_,row=fixture(kind,8,'_alt')
    s=row['signals'];header=original.split('\n')[0]
    if kind=='vector_modes':
        description=(f"On each rising edge of {s['clock']}, when {s['load']} is one, copy {s['data']} to {s['output']}, regardless of {s['selector']}. "
          f"Otherwise selector codes 0,1,2,3 respectively mean retain the word, cyclically move it one place toward the most significant end, "
          "move it two places toward the least significant end with zero fill, or move it two places toward that end replicating the old sign bit. No reset exists.")
    elif kind=='priority_encode':
        description=(f"For the asserted bits of {s['data']}, {s['output']} gives the greatest numeric bit index. "
          "When no bit is asserted the result is unspecified. There is no storage.")
    elif kind=='sticky_event':
        description=(f"At the positive edge of {s['clock']}, each bit of {s['output']} remembers whether the corresponding bit of {s['data']} "
          f"has made a low-to-high change between consecutive samples. A remembered one persists. {s['reset']} is an active-high synchronous reset "
          "that clears the output word. The history register's behavior during reset is unspecified.")
    elif kind=='enabled_slices':
        description=(f"On the rising edge of {s['clock']}, bit 0 of {s['enable']} enables replacement of the least-significant four bits of "
          f"{s['output']} with the matching four bits of {s['data']}; bit 1 similarly controls the upper four bits. "
          "An enable bit of zero leaves its group unchanged. No reset exists.")
    elif kind=='galois_feedback':
        description=(f"The word {s['output']} updates at the positive edge of {s['clock']}. {s['reset']} synchronously resets it to 1 when high. "
          "Otherwise, shift toward the least-significant end with zero fill, then XOR the OLD least-significant bit into "
          "physical destination bits 7 and 1 of that shifted word. The tap labels are actual packed indices.")
    else:
        description=(f"On the positive edge of {s['clock']}, {s['load']}=0 copies {s['data']} into {s['output']}, taking priority over evolution. "
          "Otherwise all bits evolve simultaneously from the old word. The ends wrap. For each bit, the truth-table input order "
          "is neighbor of greater significance, self, neighbor of lesser significance; input triples 000 through 111 give outputs "
          "0,1,1,1,1,0,0,0 respectively.")
    prompt=header+'\n'+description
    if variant:
        if kind=='vector_modes':
            prompt=prompt.replace('cyclically move it one place toward the most significant end',
                'cyclically move it one place toward the least significant end').replace('replicating the old sign bit','inserting zeros')
            row['parameters']['modes'][1]['operation']='rotate_right'
            row['parameters']['modes'][3]['operation']='logical_right'
        elif kind=='priority_encode':
            prompt=prompt.replace('greatest numeric bit index','smallest numeric bit index')
            row['parameters']['direction']='lowest'
        elif kind=='sticky_event':
            prompt=prompt.replace('low-to-high change','high-to-low change')
            row['parameters'].update({'from':1,'to':0})
        elif kind=='enabled_slices':
            prompt=prompt.replace('least-significant four bits','most-significant four bits').replace('upper four bits','lower four bits')
            row['parameters']['lane_order']=[1,0]
        elif kind=='galois_feedback':
            prompt=prompt.replace('least-significant end','most-significant end').replace('OLD least-significant bit','OLD most-significant bit')
            row['parameters']['direction']='left'
        else:
            prompt=prompt.replace('The ends wrap.','Both nonexistent endpoint neighbors are fixed at zero.').replace('0,1,1,1,1,0,0,0 respectively','1,0,0,0,0,1,1,1 respectively')
            row['parameters']['table']=[1-x for x in row['parameters']['table']]
            row['parameters']['boundary']='zero'
        # Rename every public role as well as changing behavior. No familiar
        # task sentence or clk/load/ena/data/q alias can make this test pass.
        for i,(role,name) in enumerate(list(row['signals'].items())):
            renamed='port_'+str(i)
            prompt=prompt.replace(name,renamed);row['signals'][role]=renamed
            if 'load_expression' in row['parameters']:
                row['parameters']['load_expression']=row['parameters']['load_expression'].replace(name,renamed)
    return prompt,row


def canonical_parameters(row,contract):
    """Normalize order/representations only, not behavior mismatches."""
    p=copy.deepcopy(row['parameters'])
    p.pop('event',None)  # compared independently below, not silently ignored
    if 'taps' in p:p['taps'].sort()
    if 'modes' in p:p['modes'].sort(key=lambda m:m['code'])
    if row['kind']=='priority_encode':
        from fpga_agent.vector_relations import _indices
        port=next(port for port in contract.ports if port.name==row['signals']['data'])
        if _indices(port)==tuple(range(port.width)):
            p['index_origin']='zero_based'
    return p


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_LIVE_READ')!='1',reason='real local model opt-in; not a mocked extraction test')
@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
@pytest.mark.parametrize('variant',[False,True])
def test_live_reader_semantics(kind,tmp_path,variant):
    from fpga_agent.llm import OpenAICompatibleClient
    from fpga_agent.read_router import route_public_reading
    from fpga_agent.reasoning import decide_initial_reasoning
    prompt,expected=reader_case(kind,variant);contract=extract_design_contract(prompt)
    client=OpenAICompatibleClient(base_url=os.environ['LLM_BASE_URL'],api_key=os.environ.get('LOCAL_LLM_API_KEY'))
    config=SimpleNamespace(model=os.environ['MODEL_NAME'],reading_max_tokens=int(os.environ.get('READING_MAX_TOKENS','4096')),seed=917)
    decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2)
    route_public_reading(prompt=prompt,contract=contract,decision=decision,card_supported=False,client=client,
        config=config,run_dir=tmp_path,timeout_seconds=60)
    packet=json.loads((tmp_path/'reading_behavior_relations.json').read_text())
    actual=next((r for r in packet['relations'] if r['kind']==kind),None)
    assert actual is not None,packet
    assert actual['signals']==expected['signals']
    assert canonical_parameters(actual,contract)==canonical_parameters(expected,contract)
    from fpga_agent.vector_relations import vector_contract
    contract=vector_contract(actual['signals'],actual['parameters'],contract)
    if 'clock' in actual['signals']:assert contract.clock_edge=='posedge'
    if 'reset' in actual['signals']:
        assert contract.reset_style=='synchronous' and contract.reset_polarity=='active_high'
    history=vector_scenarios(validate_relation(actual,prompt,contract),contract)
    assert not validate_scenarios(history,contract,prompt)


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_REAL_VIVADO')!='1',reason='actual AMD opt-in')
@pytest.mark.parametrize('kind',['vector_modes','sticky_event','enabled_slices','galois_feedback','cell_update','priority_encode'])
def test_actual_vector_driver(kind,tmp_path):
    from fpga_agent.config import resolve_vivado_tools
    from fpga_agent.evaluation import evaluate_public_candidate
    prompt,c,row=fixture(kind)
    history=vector_scenarios(validate_relation(row,prompt,c),c)
    tb=tmp_path/'self_test.sv';tb.write_text(render_scenarios(history,c))
    bodies={
        'vector_modes': 'always @(posedge pulse) if(write)result<=payload; else case(choice) '
            '0:result<=result;1:result<={result[6:0],result[7]};2:result<=result>>2;3:result<=$signed(result)>>>2;endcase',
        'sticky_event': 'reg[7:0]previous;always @(posedge pulse) if(reset)begin result<=0;previous<=0;end '
            'else begin previous<=sample;result<=result | (~previous & sample);end',
        'enabled_slices': 'always @(posedge pulse)begin if(lane[0])result[3:0]<=payload[3:0];'
            'if(lane[1])result[7:4]<=payload[7:4];end',
        'galois_feedback': "always @(posedge pulse) if(reset)result<=1;else result<=(result>>1)^({8{result[0]}} & 8'h82);",
        'cell_update': 'always @(posedge pulse) if(!write)result<=payload;'
            'else result<={result[0],result[7:1]} ^ (result | {result[6:0],result[7]});',
        'priority_encode': 'integer bit_index; always @* begin position=0;'
            'for(bit_index=0;bit_index<8;bit_index=bit_index+1)if(request[bit_index])position=bit_index;end',
    }
    header=prompt.split('\n')[0]
    for label,body in [('correct',bodies[kind]),('wrong',f"assign {row['signals']['output']}='0;")]:
        dut=tmp_path/(label+'.sv');dut.write_text(header+'\n'+body+'\nendmodule')
        result=evaluate_public_candidate(task=PublicRTLTask('unseen',prompt),candidate_file=dut,
            run_dir=tmp_path/label,tools=resolve_vivado_tools(),self_testbench_file=tb,
            self_test_repair_eligible=False,defer_synthesis=True,lint_enabled=False,total_timeout=90)
        observed=result.get('advisory_counterexample',{}).get('verification',result['verification'])
        assert observed['stages']['simulate']['status']==('passed' if label=='correct' else 'failed'),result
        # A fixture/reader oracle is not permission to edit RTL without review.
        assert not (result.get('failure') or {}).get('rtl_repair_allowed'),result
