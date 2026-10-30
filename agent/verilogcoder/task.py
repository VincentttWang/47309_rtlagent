"""Shared state for one task: budgets, the spec, the module and its artefacts."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

FENCE = re.compile(r"```(?:verilog|systemverilog|sv)?\s*\n(.*?)```", re.S)


def extract_fences(text: str) -> list[str]:
    """All fenced code blocks, in order. Unfenced replies yield nothing."""
    return [match.group(1).strip() + "\n" for match in FENCE.finditer(text or "")]


def extract_module(text: str, name: str = "TopModule", *, allow_any: bool = False) -> str | None:
    """The code block that declares ``name``.

    ``allow_any`` accepts a block declaring some other module (the completion
    stage tolerates a renamed top), but never a testbench: a repair reply often
    contains both, and delivering the testbench as ``solution.v`` scores zero.
    """
    blocks = extract_fences(text)
    for block in blocks:
        if re.search(rf"\bmodule\s+{re.escape(name)}\b", block):
            return block
    if not allow_any:
        return None
    for block in blocks:
        match = re.search(r"\bmodule\s+(\w+)", block)
        if match and match.group(1).lower() not in {"tb", "testbench", "test"}:
            return block
    return None


@dataclass
class Budget:
    """Wall-clock budget split across stages, all measured from one deadline."""

    total_seconds: float = 895.0

    def __post_init__(self) -> None:
        self.started = time.monotonic()
        self.deadline = self.started + self.total_seconds

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def slice(self, share: float, cap: float) -> float:
        """``share`` of what is left, never above ``cap``."""
        return max(0.0, min(cap, self.remaining() * share))


@dataclass
class Stage:
    name: str
    seconds: float = 0.0
    ok: bool = False
    detail: str = ""


@dataclass
class TaskState:
    task_id: str
    prompt: str
    top: str = "TopModule"
    plan: list[dict] = field(default_factory=list)
    module: str = ""
    testbench: str = ""
    attempts: list[Stage] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    workdir: Path | None = None
    # Written to after every stage, so a task killed by a timeout still says
    # where it stopped. The final trace is rewritten in full by the entry.
    trace_path: Path | None = None

    def record(self, name: str, seconds: float, ok: bool, detail: str = "") -> None:
        self.attempts.append(Stage(name=name, seconds=round(seconds, 3), ok=ok,
                                   detail=detail[:600]))
        event = {"stage": name, "seconds": round(seconds, 3),
                 "ok": ok, "detail": detail[:600]}
        self.trace.append(event)
        if self.trace_path is not None:
            try:
                with self.trace_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            except OSError:
                pass


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_flag(name: str, default: bool = True) -> bool:
    """A switch that can be turned off per run, so an A/B stays attributable."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", "none", ""}
