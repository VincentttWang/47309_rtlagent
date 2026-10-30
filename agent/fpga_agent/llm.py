from __future__ import annotations

import json
import os
import hashlib
import uuid
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable
from pathlib import Path
from fpga_agent.trace import record


def reasoning_request_policy(model: str, requested: str | None, *, qwen_template_control: bool = False) -> dict:
    """Do not treat DeepSeek's tokenizer as GPT-OSS's effort-controlled template.

    Use the canonical served name (or the documented ds-r1 alias). R1 still
    reasons natively; omitting this field does not disable its reasoning.
    """
    name = model.lower().replace("_", "-")
    native_r1 = "deepseek-r1" in name or name.startswith("ds-r1-")
    if "gpt-oss" in name:
        if requested not in {None, "none", "low", "medium", "high"}:
            raise ValueError("GPT-OSS supports low, medium or high reasoning effort")
        return {"requested_effort": requested,
                "sent_effort": "low" if requested == "none" else requested,
                "mode": "gpt_oss_reasoning_levels", "effort_control_supported": True}
    if qwen_template_control and "qwen3" in name and not native_r1:
        return {
            "requested_effort": requested,
            "sent_effort": None,
            "mode": "qwen3_thinking_switch",
            "effort_control_supported": False,
            "enable_thinking": None if requested is None else requested != "none",
        }
    return {
        "requested_effort": requested,
        "sent_effort": None if native_r1 else requested,
        "mode": "native_r1_reasoning" if native_r1 else "backend_effort_parameter",
        "effort_control_supported": False if native_r1 else None,
    }


CONTEXT_PER_SLOT_DEFAULT = 18432
OUTPUT_RESERVE_DEFAULT = 512
MIN_OUTPUT_TOKENS_DEFAULT = 256
CHAT_TEMPLATE_TOKEN_OVERHEAD = 64


def _int_env(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, "") or default))
    except (TypeError, ValueError):
        return default


def estimate_prompt_tokens(base_url: str, messages: list[dict[str, str]]) -> int:
    """Count prompt tokens before sending so the completion budget can shrink.

    llama.cpp exposes /tokenize, which is exact and cheap (no inference). The
    fallback is deliberately conservative: over-estimating the prompt only
    costs a slightly smaller completion budget, while under-estimating risks
    truncating the prompt itself, which is far more damaging.
    """
    text = "".join(f"{m.get('role', '')}\n{m.get('content') or ''}\n" for m in messages)
    body = json.dumps({"content": text}).encode("utf-8")
    # llama.cpp serves /tokenize at the server root, while the OpenAI-compatible
    # chat endpoint lives under /v1. Try both without guessing the deployment.
    roots = [base_url.rstrip("/")]
    if roots[0].endswith("/v1"):
        roots.append(roots[0][:-3])
    for root in roots:
        try:
            request = urllib.request.Request(
                root + "/tokenize", data=body,
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            tokens = payload.get("tokens")
            if isinstance(tokens, list) and tokens:
                return len(tokens) + CHAT_TEMPLATE_TOKEN_OVERHEAD
        except Exception:
            continue
    # Offline fallback. English RTL prompts run near 4.5 chars/token, Chinese
    # near 1.5; 3.2 is the conservative middle and never under-counts badly.
    return int(len(text) / 3.2) + 12 * len(messages)


@dataclass(frozen=True)
class GenerationResponse:
    text: str
    model: str
    elapsed_seconds: float
    finish_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    reasoning: str | None = None
    request_policy: dict = field(default_factory=dict)


class GenerationTimeoutError(TimeoutError):
    """A generation deadline expired, optionally after streamed output arrived."""

    def __init__(self, message: str, partial_response: GenerationResponse) -> None:
        super().__init__(message)
        self.partial_response = partial_response


class DeadlineClient:
    """Constrain a whole stage, including its retries and nested reviews."""

    # A late stage must not be starved into an instant timeout: a call that is
    # already generating needs at least this long to be worth attempting.
    MIN_CALL_SECONDS = 60.0

    def __init__(self, client, deadline: float, *, first_call_timeout_seconds: float | None = None):
        self.client, self.deadline = client, deadline
        self.first_call_timeout_seconds = first_call_timeout_seconds

    def __getattr__(self, name):
        return getattr(self.client, name)

    def generate(self, **kwargs):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GenerationTimeoutError("Planning stage deadline exhausted",
                                         GenerationResponse(text="", model=kwargs["model"], elapsed_seconds=0,
                                                            finish_reason="timeout"))
        requested = kwargs.get("timeout_seconds")
        budget = float(requested) if requested is not None else remaining
        kwargs["timeout_seconds"] = max(min(remaining, budget), min(self.MIN_CALL_SECONDS, budget))
        if self.first_call_timeout_seconds is not None:
            kwargs["timeout_seconds"] = min(kwargs["timeout_seconds"], self.first_call_timeout_seconds)
            # A failed/timeout call also spends the initial-call allowance.
            self.first_call_timeout_seconds = None
        return self.client.generate(**kwargs)


class OpenAICompatibleClient:
    """Small HTTP-only client that works with Ollama, vLLM, and llama.cpp."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        timeout_seconds: float = 300.0,
        generation_settings: dict | None = None,
    ) -> None:
        self.endpoint = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._models_rejecting_none_effort: set[str] = set()
        if generation_settings is None:
            manifest=Path(__file__).resolve().parents[2]/'manifest.json'
            generation_settings=json.loads(manifest.read_text(encoding='utf-8')).get('generation') or {}
        self.generation_settings={}
        effort=generation_settings.get('reasoning_effort')
        if isinstance(effort,str) and effort:self.generation_settings['reasoning_effort']=effort
        template=generation_settings.get('chat_template_kwargs')
        if isinstance(template,dict):
            template={k:v for k,v in template.items() if isinstance(k,str) and isinstance(v,(bool,int,float,str))}
            if template:self.generation_settings['chat_template_kwargs']=template

    def generate(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        top_p: float,
        max_tokens: int,
        seed: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, object] | None = None,
        timeout_seconds: float | None = None,
        stream: bool = False,
        stream_callback: Callable[[GenerationResponse], None] | None = None,
    ) -> GenerationResponse:
        # The project's historical Ollama endpoint uses its effort adapter.
        # vLLM Qwen3 instead exposes a binary chat-template thinking switch.
        policy = reasoning_request_policy(
            model, reasoning_effort,
            qwen_template_control=urllib.parse.urlparse(self.endpoint).port != 11434,
        )
        reasoning_effort = policy["sent_effort"]
        if reasoning_effort == "none" and model in self._models_rejecting_none_effort:
            reasoning_effort = "low"
        policy["sent_effort"] = reasoning_effort
        # Dynamic completion budget: prompt + max_tokens must fit one llama.cpp
        # slot. A fixed cap either starves long prompts (truncating the spec,
        # worse than truncating the answer) or wastes headroom on short ones.
        # LLM_MAX_TOKENS stays the declared upper bound.
        declared_max_tokens = max_tokens
        context_per_slot = _int_env("LLM_CONTEXT_PER_SLOT", CONTEXT_PER_SLOT_DEFAULT)
        prompt_tokens = estimate_prompt_tokens(
            self.endpoint.rsplit("/chat/completions", 1)[0], messages)
        headroom = context_per_slot - prompt_tokens - _int_env(
            "LLM_OUTPUT_RESERVE", OUTPUT_RESERVE_DEFAULT)
        if headroom < max_tokens:
            max_tokens = max(
                _int_env("LLM_MIN_OUTPUT_TOKENS", MIN_OUTPUT_TOKENS_DEFAULT), int(headroom))
        payload: dict[str, object] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if seed is not None:
            payload["seed"] = seed
        if reasoning_effort is not None:
            payload["reasoning_effort"] = reasoning_effort
        if policy.get("enable_thinking") is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": policy["enable_thinking"]}
        if self.generation_settings:
            # Every stage uses the same declared inference configuration as
            # the unmodified official baseline, including retries/reviews.
            payload.pop('reasoning_effort',None)
            payload.pop('chat_template_kwargs',None)
            payload.update(self.generation_settings)
            policy.update(sent_effort=payload.get('reasoning_effort'),
                          generation_source='manifest_uniform',declared_generation=self.generation_settings)
        if response_format is not None:
            payload["response_format"] = response_format
        if stream and urllib.parse.urlparse(self.endpoint).port != 11434:
            payload["stream_options"] = {"include_usage": True}
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            self.endpoint,
            data=body,
            headers=headers,
            method="POST",
        )
        started = time.monotonic()
        request_timeout = (
            self.timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        request_id = uuid.uuid4().hex
        record("llm_request", request_id=request_id, model=model,
               request_sha256=hashlib.sha256(body).hexdigest(),
               temperature=temperature, top_p=top_p, max_tokens=max_tokens, seed=seed,
               max_tokens_declared=declared_max_tokens, prompt_tokens_estimate=prompt_tokens,
               context_per_slot=context_per_slot,
               timeout_seconds=request_timeout, request_policy=policy,
               response_format=response_format, stream=stream)

        def recorded_response(value):
            record("llm_response", request_id=request_id, model=value.model,
                   finish_reason=value.finish_reason, elapsed_seconds=value.elapsed_seconds,
                   usage=value.usage, content_sha256=hashlib.sha256(value.text.encode()).hexdigest(),
                   content_characters=len(value.text), reasoning_characters=len(value.reasoning or ""),
                   response_state=("reasoning_only_truncated" if value.finish_reason == "length" and not value.text.strip() and value.reasoning
                                   else "truncated" if value.finish_reason == "length" else "completed"))
            return value
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        streamed_model = model
        streamed_finish_reason: str | None = None
        streamed_usage: dict[str, int] = {}

        def partial_response(default_finish_reason: str | None = None) -> GenerationResponse:
            return GenerationResponse(
                text="".join(text_parts),
                model=streamed_model,
                elapsed_seconds=round(time.monotonic() - started, 3),
                finish_reason=streamed_finish_reason or default_finish_reason,
                usage=dict(streamed_usage),
                reasoning="".join(reasoning_parts) or None,
                request_policy=policy,
            )

        try:
            with urllib.request.urlopen(
                request,
                timeout=request_timeout,
            ) as response:
                if stream:
                    received_chunk = False
                    received_done = False
                    for raw_line in response:
                        if time.monotonic() - started >= request_timeout:
                            raise GenerationTimeoutError(
                                "Local model generation exceeded its total deadline",
                                partial_response("timeout"),
                            )
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if line == "[DONE]":
                            received_done = True
                            break
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        streamed_usage.update({key: int(value) for key, value in (chunk.get("usage") or {}).items()
                                               if isinstance(value, (int, float))})
                        details = (chunk.get("usage") or {}).get("completion_tokens_details") or {}
                        if isinstance(details.get("reasoning_tokens"), (int, float)):
                            streamed_usage["reasoning_tokens"] = int(details["reasoning_tokens"])
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        message = choice.get("delta") or choice.get("message") or {}
                        content_delta = message.get("content") or ""
                        reasoning_delta = (
                            message.get("reasoning")
                            or message.get("reasoning_content")
                            or ""
                        )
                        if content_delta:
                            text_parts.append(str(content_delta))
                        if reasoning_delta:
                            reasoning_parts.append(str(reasoning_delta))
                        streamed_model = str(chunk.get("model", streamed_model))
                        streamed_finish_reason = (
                            choice.get("finish_reason") or streamed_finish_reason
                        )
                        received_chunk = True
                        if stream_callback is not None:
                            stream_callback(partial_response())
                        if time.monotonic() - started >= request_timeout:
                            raise GenerationTimeoutError(
                                "Local model generation exceeded its total deadline",
                                partial_response("timeout"),
                            )
                    if not received_chunk:
                        raise RuntimeError(
                            "Model server returned no parseable streaming chat chunks"
                        )
                    if not received_done and streamed_finish_reason is None:
                        raise GenerationTimeoutError(
                            "Model stream ended without a completion marker; partial output is not complete",
                            partial_response("interrupted"),
                        )
                    return recorded_response(partial_response("stop"))
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            record("llm_error", request_id=request_id, error="HTTPError", http_status=error.code,
                   elapsed_seconds=round(time.monotonic() - started, 3))
            detail = error.read().decode("utf-8", errors="replace")
            # Some OpenAI-compatible servers (notably vLLM's GPT-OSS
            # endpoint) reject reasoning_effort="none" because their schema
            # only permits low/medium/high.  GPT-OSS does not expose a true
            # no-thinking level through this API, so retry explicitly at the
            # lowest supported level rather than silently relying on a server
            # default. Keep sending "none" to backends that accept it (for
            # example Ollama), preserving their existing behavior.
            if (
                error.code == 400
                and reasoning_effort == "none"
                and "reasoning_effort" in detail
                and "low" in detail
                and "medium" in detail
                and "high" in detail
            ):
                self._models_rejecting_none_effort.add(model)
                return self.generate(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    top_p=top_p,
                    max_tokens=max_tokens,
                    seed=seed,
                    reasoning_effort="low",
                    response_format=response_format,
                    timeout_seconds=timeout_seconds,
                    stream=stream,
                    stream_callback=stream_callback,
                )
            raise RuntimeError(
                f"Local model server returned HTTP {error.code}: {detail[:1000]}"
            ) from error
        except GenerationTimeoutError as error:
            record("llm_error", request_id=request_id, error="GenerationTimeoutError",
                   elapsed_seconds=error.partial_response.elapsed_seconds,
                   content_characters=len(error.partial_response.text),
                   reasoning_characters=len(error.partial_response.reasoning or ""),
                   usage=error.partial_response.usage)
            raise
        except urllib.error.URLError as error:
            record("llm_error", request_id=request_id, error="URLError",
                   elapsed_seconds=round(time.monotonic() - started, 3))
            if isinstance(error.reason, (TimeoutError, socket.timeout)):
                raise GenerationTimeoutError(
                    "Local model generation timed out", partial_response("timeout")
                ) from error
            raise RuntimeError(
                f"Cannot reach local model server at {self.endpoint}: {error.reason}"
            ) from error
        except (TimeoutError, socket.timeout) as error:
            record("llm_error", request_id=request_id, error="TimeoutError",
                   elapsed_seconds=round(time.monotonic() - started, 3),
                   content_characters=sum(map(len, text_parts)),
                   reasoning_characters=sum(map(len, reasoning_parts)), usage=streamed_usage)
            raise GenerationTimeoutError(
                "Local model generation timed out", partial_response("timeout")
            ) from error

        try:
            choice = result["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
            reasoning = message.get("reasoning") or message.get("reasoning_content")
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Model server returned an invalid chat completion") from error
        usage = {
            key: int(value)
            for key, value in result.get("usage", {}).items()
            if isinstance(value, (int, float))
        }
        return recorded_response(GenerationResponse(
            text=text,
            model=str(result.get("model", model)),
            elapsed_seconds=round(time.monotonic() - started, 3),
            finish_reason=choice.get("finish_reason"),
            usage=usage,
            reasoning=str(reasoning) if reasoning else None,
            request_policy=policy,
        ))
