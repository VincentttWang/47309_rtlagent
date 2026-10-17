"""Verify the wire configuration, official baseline bytes and resource defaults."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path

import pytest

from fpga_agent.llm import OpenAICompatibleClient
from fpga_agent.official_entry import _seconds
from fpga_agent.serve_model import service_command
from fpga_agent.service_health import ready

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('requested',[None,'none','low','medium','high'])
def test_every_actual_request_uses_declared_low_including_stage_overrides(monkeypatch,requested):
    bodies=[]
    def open_(request,**kw):
        bodies.append(json.loads(request.data))
        return io.BytesIO(json.dumps({'model':'gpt-oss-20b','choices':[{'message':{'content':'fixture'},'finish_reason':'stop'}]}).encode())
    monkeypatch.setattr('urllib.request.urlopen',open_)
    response=OpenAICompatibleClient(base_url='http://localhost:8000/v1').generate(model='gpt-oss-20b',messages=[],
        temperature=0,top_p=1,max_tokens=10,reasoning_effort=requested)
    assert bodies[0]['reasoning_effort']=='low'
    assert response.request_policy['sent_effort']=='low'
    assert response.request_policy['generation_source']=='manifest_uniform'


def baseline_module():
    spec=importlib.util.spec_from_file_location('official_baseline_fixture',ROOT/'baseline.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_baseline_is_exact_official_file_and_uses_same_manifest_settings():
    module=baseline_module()
    assert module.MAX_TOKENS==16384 and module.TIMEOUT_S==840
    assert module.load_generation()=={'reasoning_effort':'low'}
    assert hashlib.sha256((ROOT/'baseline.py').read_bytes()).hexdigest()=='17aaa609d4dbd36a94d1390e39f769394448f8588f3ccdd2bd37db9e34ed05e2'


def test_service_capacity_fits_baseline_but_small_override_is_rejected(tmp_path):
    (tmp_path/'config.json').write_text(json.dumps({'quantization_config':{'quant_method':'mxfp4'}}))
    env={'MODEL_DIR':str(tmp_path),'GPU_MEMORY_UTILIZATION':'0.5'}
    cmd=service_command(env,total_bytes=48*2**30)
    context=int(cmd[cmd.index('--max-model-len')+1])
    assert context==24576 and context>baseline_module().MAX_TOKENS+2048
    with pytest.raises(ValueError,match='cannot fit baseline'):
        service_command(dict(env,MAX_MODEL_LEN='16384'),total_bytes=48*2**30)


@pytest.mark.parametrize('capacity,expected',[(16384,False),(24576,True)])
def test_startup_detects_old_vllm_context(monkeypatch,capacity,expected):
    monkeypatch.setenv('MODEL_NAME','gpt-oss-20b');monkeypatch.delenv('MAX_MODEL_LEN',raising=False)
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**k:io.BytesIO(json.dumps({
        'data':[{'id':'gpt-oss-20b','max_model_len':capacity}]}).encode()))
    assert ready('model') is expected


def test_official_budget_default_and_smaller_request_deadline(monkeypatch):
    monkeypatch.delenv('FPGA_DEADLINE_S',raising=False)
    assert _seconds('FPGA_DEADLINE_S',360)==900
    monkeypatch.setenv('FPGA_DEADLINE_S','70')
    assert _seconds('FPGA_DEADLINE_S',900)==70


def test_official_planning_budget_configuration(monkeypatch):
    monkeypatch.delenv('PLANNING_TIMEOUT_S', raising=False)
    monkeypatch.delenv('PLANNING_INITIAL_TIMEOUT_S', raising=False)
    assert _seconds('PLANNING_TIMEOUT_S', 240) == 240
    assert _seconds('PLANNING_INITIAL_TIMEOUT_S', 90) == 90
