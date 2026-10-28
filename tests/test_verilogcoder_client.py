"""The timeout and the output cap are backend properties, not logic constants.

Both were sized for vLLM on a 20B model and then met a 27B GGUF backend that
decodes four times slower: a 16384-token answer needs 655 s there, the client
gave up at 300 s, and every stage recorded "no JSON" while the server was
healthy. The knobs let one run be retuned without editing call sites.
"""
from __future__ import annotations

import importlib

from verilogcoder import client as client_mod


def _reload(monkeypatch, **env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return importlib.reload(client_mod)


def test_defaults_are_the_old_limits(monkeypatch):
    module = _reload(monkeypatch)
    try:
        assert module.TIMEOUT_CAP == 300.0
        assert module.MAX_OUTPUT == 0
    finally:
        importlib.reload(client_mod)


def test_caps_follow_the_environment(monkeypatch):
    module = _reload(monkeypatch, VC_LLM_TIMEOUT_CAP="840", VC_LLM_MAX_OUTPUT="6000")
    try:
        assert module.TIMEOUT_CAP == 840.0
        assert module.MAX_OUTPUT == 6000
    finally:
        importlib.reload(client_mod)


def test_a_bad_value_falls_back_instead_of_crashing(monkeypatch):
    module = _reload(monkeypatch, VC_LLM_TIMEOUT_CAP="fast", VC_LLM_MAX_OUTPUT="lots")
    try:
        assert module.TIMEOUT_CAP == 300.0
        assert module.MAX_OUTPUT == 0
    finally:
        importlib.reload(client_mod)


def test_the_output_cap_reaches_the_request(monkeypatch):
    """A short answer is not truncated; a long one is cut to the cap."""
    module = _reload(monkeypatch, VC_LLM_MAX_OUTPUT="6000")
    seen: dict = {}

    class Inner:
        def generate(self, **kwargs):
            seen.update(kwargs)

            class Reply:
                text = "module TopModule(); endmodule"
                elapsed_seconds = 1.0
                usage = {"completion_tokens": 5}
                finish_reason = "stop"

            return Reply()

    try:
        client = module.Client(model="m", budget=module.Budget(total_seconds=900.0))
        client.inner = Inner()
        answer = client.ask("p", max_tokens=16384, label="baseline_write")
        assert seen["max_tokens"] == 6000
        assert answer.ok and answer.text

        client.ask("p", max_tokens=2048)
        assert seen["max_tokens"] == 2048
    finally:
        importlib.reload(client_mod)
