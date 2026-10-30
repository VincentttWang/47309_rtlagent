"""Thin client: one place that spends the budget and records what was asked."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from fpga_agent.llm import GenerationTimeoutError, OpenAICompatibleClient

from cxd_pipeline.task import Budget

# Two knobs that only exist because decode speed is a property of the backend.
# The 300 s cap and the 16384-token output budget were both sized for vLLM on a
# 20B model (~100 tok/s): the largest call then finished in under two minutes.
# On the 27B GGUF backend measured on this box, decode is 25 tok/s, so a full
# 16384-token answer needs 655 s — the client gave up at 300 s with zero tokens
# returned, and every stage recorded "no JSON" while the server was healthy.
# Neither knob is a logic change, so both default to the old behaviour.
def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


TIMEOUT_CAP = _env_float("VC_LLM_TIMEOUT_CAP", 300.0)
MAX_OUTPUT = _env_int("VC_LLM_MAX_OUTPUT", 0)      # 0 = leave the caller's value


@dataclass
class Answer:
    text: str = ""
    seconds: float = 0.0
    tokens_out: int = 0
    finish: str = ""
    ok: bool = False
    error: str = ""


class Client:
    def __init__(self, *, model: str, budget: Budget, base_url: str | None = None,
                 api_key: str | None = None, temperature: float = 0.0,
                 top_p: float = 1.0, effort: str = "low",
                 log_dir: Path | None = None) -> None:
        self.model = model
        self.budget = budget
        self.temperature = temperature
        self.top_p = top_p
        self.effort = effort
        self.log_dir = log_dir
        self.calls = 0
        # 逐次调用写进统一 trace.jsonl（契约第五节）
        self.trace_path: Path | None = None
        self.inner = OpenAICompatibleClient(
            base_url=base_url or os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1"),
            api_key=api_key or os.environ.get("LOCAL_LLM_API_KEY"),
            timeout_seconds=max(30.0, min(TIMEOUT_CAP, budget.remaining())),
        )

    def ask(self, prompt: str, *, max_tokens: int = 2048,
            timeout: float | None = None, effort: str | None = None,
            label: str = "call", system: str | None = None) -> Answer:
        remaining = self.budget.remaining()
        if remaining <= 10:
            return self._record(label, prompt, Answer(error="deadline exhausted before the call"))
        seconds = min(remaining, timeout or remaining)
        if MAX_OUTPUT:
            max_tokens = min(max_tokens, MAX_OUTPUT)
        try:
            response = self.inner.generate(
                model=self.model,
                messages=([{"role": "system", "content": system}] if system else [])
                         + [{"role": "user", "content": prompt}],
                temperature=self.temperature, top_p=self.top_p,
                max_tokens=max_tokens, seed=0,
                reasoning_effort=effort or self.effort,
                timeout_seconds=seconds,
            )
        except GenerationTimeoutError as error:
            partial = getattr(error, "partial_response", None)
            return self._record(label, prompt, Answer(
                text=getattr(partial, "text", "") or "", seconds=seconds,
                finish="timeout", error="model timeout"))
        except Exception as error:  # noqa: BLE001 - a failed call is a stage failure, not a crash
            return self._record(label, prompt, Answer(
                seconds=seconds, error=f"{type(error).__name__}: {error}"))
        usage = getattr(response, "usage", None) or {}
        return self._record(label, prompt, Answer(
            text=response.text or "",
            seconds=float(response.elapsed_seconds or 0.0),
            tokens_out=int(usage.get("completion_tokens") or 0),
            finish=response.finish_reason or "", ok=bool(response.text)))

    def _record(self, label: str, prompt: str, answer: Answer) -> Answer:
        """Keep every exchange on disk; a failed stage is otherwise unexplainable."""
        self.calls += 1
        if self.log_dir is None:
            return answer
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            name = f"{self.calls:02d}_{label}.txt"
            header = (f"# {label} model={self.model} seconds={answer.seconds:.1f} "
                      f"tokens_out={answer.tokens_out} finish={answer.finish} "
                      f"error={answer.error or '-'}\n")
            (self.log_dir / name).write_text(
                header + "\n[PROMPT]\n" + prompt[:20000] + "\n\n[REPLY]\n"
                + (answer.text or "")[:40000] + "\n", encoding="utf-8")
        except OSError:
            pass
        self._emit_trace(label, prompt, answer)
        return answer

    def _emit_trace(self, label: str, prompt: str, answer: "Answer") -> None:
        """One JSONL line per model call, same shape as the fpga_agent trace.

        The contract asks for every tool and model call; keeping the verbose
        exchange in diagnostics/ is for humans, not for the organisers, because
        that directory never leaves the request.
        """
        path = getattr(self, "trace_path", None)
        if path is None:
            return
        try:
            line = json.dumps({
                "ts": time.time(),
                "tool": "llm",
                "label": label,
                "model": self.model,
                "seconds": round(getattr(answer, "seconds", 0.0), 3),
                "tokens_out": getattr(answer, "tokens_out", None),
                "finish": getattr(answer, "finish", None),
                "error": getattr(answer, "error", None),
                "prompt_chars": len(prompt or ""),
                "output_chars": len(getattr(answer, "text", "") or ""),
            }, ensure_ascii=False)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except Exception:
            pass

