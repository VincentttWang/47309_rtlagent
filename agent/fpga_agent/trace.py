"""Per-request, append-only trace for the official single-task entry point."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator


_trace_file: ContextVar[Path | None] = ContextVar("fpga_agent_trace_file", default=None)


def tracing_active() -> bool:
    return _trace_file.get() is not None


@contextmanager
def trace_to(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    token = _trace_file.set(path)
    try:
        yield
    finally:
        _trace_file.reset(token)


def record(tool: str, **fields: object) -> None:
    path = _trace_file.get()
    if path is None:
        return
    event = {"ts": time.time(), "tool": tool, **fields}
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
