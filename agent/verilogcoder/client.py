"""Thin client: one place that spends the budget and records what was asked."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from fpga_agent.llm import GenerationTimeoutError, OpenAICompatibleClient

from verilogcoder.task import Budget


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
        self.inner = OpenAICompatibleClient(
            base_url=base_url or os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1"),
            api_key=api_key or os.environ.get("LOCAL_LLM_API_KEY"),
            timeout_seconds=max(30.0, min(300.0, budget.remaining())),
        )

    def ask(self, prompt: str, *, max_tokens: int = 2048,
            timeout: float | None = None, effort: str | None = None,
            label: str = "call", system: str | None = None) -> Answer:
        remaining = self.budget.remaining()
        if remaining <= 10:
            return self._record(label, prompt, Answer(error="deadline exhausted before the call"))
        seconds = min(remaining, timeout or remaining)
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
        return answer

