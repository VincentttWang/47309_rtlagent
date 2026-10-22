"""Stage output capacity is configurable, without changing stage time/effort."""
import json
from types import SimpleNamespace

import pytest

from fpga_agent.generation import GenerationConfig
from fpga_agent.design_contract import extract_design_contract
from fpga_agent.llm import GenerationResponse
from fpga_agent.read_router import route_public_reading
from fpga_agent.reasoning import decide_initial_reasoning


@pytest.mark.parametrize('cap',[4096,6144])
@pytest.mark.parametrize('recover',[False,True])
def test_first_and_format_recovery_share_configured_output_limit_and_time(tmp_path,cap,recover):
    prompt='Implement TopModule.\n - input x\n - output q\nThe output q follows input x.'
    payload={'route':'direct','behavior':'combinational','reason':'Direct connection.',
        'outputs':[{'name':'q','timing':'current_inputs','quote':'The output q follows input x.',
                    'explanation':'Current input only.'}],'uncertainties':[]}
    calls=[]
    def invoke(**kw):
        calls.append(kw)
        return GenerationResponse('{' if recover and len(calls)==1 else json.dumps(payload),'local',0,'stop')
    config=GenerationConfig('local',reading_max_tokens=cap)
    route_public_reading(prompt=prompt,contract=extract_design_contract(prompt),
        decision=decide_initial_reasoning(prompt,mode='adaptive',threshold=2),card_supported=False,
        client=SimpleNamespace(generate=invoke),config=config,run_dir=tmp_path,timeout_seconds=60)
    # A wholly undecodable response has no safe field-local patch. Do not
    # regenerate the entire reading; retain the public-spec fallback instead.
    assert len(calls)==1
    assert all(c['max_tokens']==cap for c in calls)
    assert calls[0]['timeout_seconds']==60
    assert all(0<c['timeout_seconds']<=60 for c in calls)
    assert all(c['reasoning_effort']=='none' for c in calls)  # Existing transport/manifest policy remains.
    metadata=json.loads((tmp_path/'reading.json').read_text())
    assert metadata['status']==('invalid' if recover else 'selected') and metadata['reading_max_tokens']==cap


def test_default_capacity_does_not_change_other_stage_budgets(monkeypatch):
    from fpga_agent.official_entry import _integer
    config=GenerationConfig('local')
    assert config.reading_max_tokens==4096 and config.max_tokens==4096
    assert config.planning_initial_timeout_seconds==90 and config.planning_timeout_seconds==75
    monkeypatch.delenv('READING_MAX_TOKENS',raising=False)
    assert _integer('READING_MAX_TOKENS',4096)==4096
    monkeypatch.setenv('READING_MAX_TOKENS','6144')
    assert _integer('READING_MAX_TOKENS',4096)==6144


@pytest.mark.parametrize('value',[0,-1,True,'4096'])
def test_invalid_capacity_is_not_silently_sent(value):
    with pytest.raises(ValueError,match='reading_max_tokens'):
        GenerationConfig('local',reading_max_tokens=value)


@pytest.mark.parametrize('command',['agent','benchmark'])
def test_development_cli_exposes_same_stage_option(command):
    from fpga_agent.cli import build_parser
    arguments=[command,'--dataset-dir','tasks','--out','runs/test','--model','local']
    if command=='agent':arguments+=['--task-id','unseen']
    args=build_parser().parse_args(arguments+['--reading-max-tokens','6144'])
    assert args.reading_max_tokens==6144
