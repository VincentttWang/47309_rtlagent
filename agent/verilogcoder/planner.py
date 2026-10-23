"""Stage 1/3: plan by signal, then complete one subtask at a time.

This is VerilogCoder's `task_planner.make_plans` + `complete_functional_correct_code`
without the AutoGen group chats: same decomposition, same "carry the previous
code forward" contract, one call per subtask so the budget stays countable.
"""
from __future__ import annotations

import json
import re

from verilogcoder import prompts
from verilogcoder.client import Client
from verilogcoder.task import extract_fences, extract_module

_JSON_OBJECT = re.compile(r"\{.*\}", re.S)


def parse_plan(text: str, *, max_subtasks: int = 6) -> list[dict]:
    """Pull ``{"subtasks": [...]}`` out of a reply, tolerating any prose around it."""
    match = _JSON_OBJECT.search(text or "")
    if not match:
        return []
    try:
        payload = json.loads(match.group(0))
    except ValueError:
        return []
    rows = payload.get("subtasks") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    plan: list[dict] = []
    for index, row in enumerate(rows[:max_subtasks]):
        if not isinstance(row, dict):
            continue
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        plan.append({"id": str(row.get("id") or index + 1), "content": content,
                     "source": str(row.get("source") or "").strip()})
    return plan


def make_plan(client: Client, spec: str, *, max_subtasks: int = 6,
              timeout: float | None = None) -> tuple[list[dict], float]:
    prompt = prompts.PLAN.format(spec=spec, max_subtasks=max_subtasks)
    answer = client.ask(prompt, max_tokens=1024, timeout=timeout)
    return parse_plan(answer.text, max_subtasks=max_subtasks), answer.seconds


def write_module(client: Client, spec: str, plan: list[dict], *, top: str = "TopModule",
                 timeout_each: float | None = None, examples: str = "",
                 retrieved: dict[str, str] | None = None) -> tuple[str, list[dict]]:
    """Complete the module subtask by subtask, feeding the previous code forward.

    A subtask that returns no code block is skipped rather than aborting: partial
    progress is still a compilable module and beats an empty file.
    """
    steps: list[dict] = []
    code = ""
    retrieved = retrieved or {}
    if not plan:
        plan = [{"id": "1", "content": f"Implement {top} fully.", "source": spec}]
    for item in plan:
        prompt = prompts.COMPLETE.format(
            spec=spec, previous=code or "(nothing yet)",
            task=item["content"], source=item.get("source") or "",
            examples=examples or "(none)", retrieved=retrieved.get(item["id"]) or "(none)")
        answer = client.ask(prompt, max_tokens=2048, timeout=timeout_each)
        candidate = extract_module(answer.text, top, allow_any=True) or ""
        step = {"id": item["id"], "seconds": round(answer.seconds, 2),
                "chars": len(candidate), "ok": bool(candidate.strip()),
                "error": answer.error}
        if candidate.strip():
            code = candidate
        steps.append(step)
        if not answer.ok:
            break
    return code, steps


def write_testbench(client: Client, spec: str, module: str, *, top: str = "TopModule",
                    timeout: float | None = None) -> tuple[str, float]:
    prompt = prompts.TESTBENCH.format(spec=spec, module=module, top=top)
    answer = client.ask(prompt, max_tokens=1536, timeout=timeout)
    blocks = extract_fences(answer.text)
    return (blocks[0] if blocks else ""), answer.seconds


def rewrite_testbench(client: Client, spec: str, module: str, error: str, *,
                      top: str = "TopModule", timeout: float | None = None
                      ) -> tuple[str, float]:
    """Ask for a simpler testbench after the first one failed to compile."""
    prompt = prompts.TESTBENCH_RETRY.format(error=error[-1500:], spec=spec,
                                            module=module, top=top)
    answer = client.ask(prompt, max_tokens=1200, timeout=timeout)
    blocks = extract_fences(answer.text)
    return (blocks[0] if blocks else ""), answer.seconds
