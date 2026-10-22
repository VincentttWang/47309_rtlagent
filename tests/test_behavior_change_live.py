"""Opt-in real model: raw public prompt -> reading -> executed relation histories."""
import json
import os
import time

import pytest

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.generation import GenerationConfig
from fpga_agent.llm import OpenAICompatibleClient
from fpga_agent.public_relations import validate_relation
from fpga_agent.read_router import route_public_reading
from fpga_agent.reasoning import decide_initial_reasoning
from fpga_agent.vector_relations import vector_contract, vector_scenarios
from fpga_agent.verification_budget import RecoveryBudget


def read_relation(prompt,kind,tmp_path):
    contract=extract_design_contract(prompt)
    config=GenerationConfig(os.environ['MODEL_NAME'],reading_max_tokens=4096,seed=917)
    client=OpenAICompatibleClient(base_url=os.environ['LLM_BASE_URL'],api_key=os.environ.get('LOCAL_LLM_API_KEY'))
    started=time.monotonic()
    route_public_reading(prompt=prompt,contract=contract,decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),
        card_supported=False,client=client,config=config,run_dir=tmp_path,timeout_seconds=60,
        recovery_budget=RecoveryBudget(900,lambda:900-(time.monotonic()-started)))
    path=tmp_path/'reading_behavior_relations.json'
    assert path.exists(),json.loads((tmp_path/'reading.json').read_text())
    packet=json.loads(path.read_text())
    row=next((r for r in packet['relations'] if r['kind']==kind),None)
    assert row is not None,packet
    return row,contract


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_LIVE_READ')!='1',reason='real model opt-in')
@pytest.mark.parametrize('family',['loading','reset_value'])
@pytest.mark.parametrize('changed',[False,True])
def test_current_behavior_is_extracted_from_prompt(family,changed,tmp_path):
    if family=='loading':
        width=8 if not changed else 12
        prompt=(f'module TopModule(input beat, input accept, input [{width-1}:0] parcel, output logic [{width-1}:0] held);\n'
            'All storage updates at the positive edge of beat. No reset is present. '
            'accept has priority over the normal update. When accept is one, held receives '
            + ('parcel plus three, reduced to the public output width. ' if changed else 'the unmodified parcel. ')
            + 'When accept is zero, rotate held toward the more significant end by one place, wrapping the outgoing bit.')
        kind='vector_modes'
    else:
        width=8 if not changed else 12
        prompt=(f'module TopModule(input beat, input clear_n, input [1:0] gates, input [{width-1}:0] parcel, output logic [{width-1}:0] held);\n'
            'All storage updates at the positive edge of beat. clear_n is an active-low synchronous reset, with priority over writing. '
            + ('During reset every bit of held becomes one. ' if changed else 'During reset held becomes the unsigned integer one, with other bits zero. ')
            + f'Outside reset, gates[0] being one writes the least significant {width//2} bits from the matching parcel bits; '
            + f'gates[1] writes the most significant {width//2} bits. A disabled slice retains its old value.')
        kind='enabled_slices'
    row,contract=read_relation(prompt,kind,tmp_path)
    contract=vector_contract(row['signals'],row['parameters'],contract)
    history=vector_scenarios(validate_relation(row,prompt,contract),contract)
    if family=='loading':
        assert row['signals']['data']=='parcel' and row['signals']['load']=='accept'
        assert row['parameters']['load_active']==1
        assert row['parameters']['modes']==[dict(code=0,operation='rotate_left',distance=1)]
        checks=[s for t in history['traces'] for s in t['steps'] if s['inputs']['accept']==1]
        assert checks
        for step in checks:
            assert step['expect']['held']==(step['inputs']['parcel']+(3 if changed else 0))&((1<<width)-1)
    else:
        assert row['signals']['reset']=='clear_n' and row['signals']['enable']=='gates'
        assert row['parameters']['reset_value']==((1<<width)-1 if changed else 1)
        assert contract.reset_style=='synchronous' and contract.reset_polarity=='active_low'
        assert row['parameters']['lane_order']==[0,1]
        reset_checks=[s for t in history['traces'] for s in t['steps'] if s['inputs']['clear_n']==0]
        assert reset_checks and all(s['expect']['held']==row['parameters']['reset_value'] for s in reset_checks)


@pytest.mark.skipif(os.environ.get('FPGA_AGENT_LIVE_READ')!='1',reason='real model opt-in')
@pytest.mark.parametrize('family',['load_xor','count_down'])
def test_additional_unseen_behaviors(family,tmp_path):
    if family=='load_xor':
        prompt=('module TopModule(input pulse, input commit, input [9:0] incoming, output logic [9:0] saved);\n'
            'The positive edge of pulse is the only update event. There is no reset. '
            'commit=0 selects replacement of saved by the bitwise exclusive OR of incoming and the integer 5. '
            'commit=1 instead retains the previous saved word. No other update occurs.')
        row,contract=read_relation(prompt,'vector_modes',tmp_path)
        assert row['signals']==dict(clock='pulse',load='commit',data='incoming',output='saved')
        assert row['parameters']['load_active']==0
        assert row['parameters']['modes']==[dict(code=0,operation='hold',distance=0)]
        history=vector_scenarios(validate_relation(row,prompt,contract),contract)
        steps=[s for t in history['traces'] for s in t['steps'] if s['inputs']['commit']==0]
        assert steps and all(s['expect']['saved']==(s['inputs']['incoming']^5) for s in steps)
    else:
        prompt=('module TopModule(input phase, input restart, output logic [5:0] position);\n'
            'All sequential logic is triggered on the negative edge of phase. '
            'restart is an active-low synchronous reset that sets position to 7. '
            'Outside reset, position counts down by one from 12 to 3, inclusive, with a period of 10 cycles; '
            'the update following 3 returns to 12. There is no enable input.')
        row,contract=read_relation(prompt,'counter',tmp_path)
        assert row['signals']==dict(clock='phase',reset='restart',output='position')
        p=row['parameters']
        assert (p['lower'],p['upper'],p['step'],p['reset_value'])==(3,12,-1,7)
        assert contract.clock_edge=='negedge' and contract.reset_polarity=='active_low'
        from fpga_agent.public_temporal import temporal_scenarios
        history=temporal_scenarios(validate_relation(row,prompt,contract),contract)
        values=[s['expect']['position'] for t in history['traces'] for s in t['steps'] if 'position' in s['expect']]
        assert 3 in values and 12 in values
