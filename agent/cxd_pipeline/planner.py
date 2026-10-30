"""Stage 1/3: plan by signal, then complete one subtask at a time.

This is VerilogCoder's `task_planner.make_plans` + `complete_functional_correct_code`
without the AutoGen group chats: same decomposition, same "carry the previous
code forward" contract, one call per subtask so the budget stays countable.
"""
from __future__ import annotations

import json
import re

from cxd_pipeline import prompts
from cxd_pipeline.client import Client
from cxd_pipeline.task import extract_fences, extract_module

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
              timeout: float | None = None) -> tuple[list[dict], float, str]:
    """``(plan, seconds, note)`` — the note says why a plan came back empty."""
    prompt = prompts.PLAN.format(spec=spec, max_subtasks=max_subtasks)
    # A reasoning model spends most of its budget thinking before it writes the
    # JSON; 1024 tokens produced an empty reply on every task in the last run.
    answer = client.ask(prompt, max_tokens=2048, timeout=timeout, label="plan")
    plan = parse_plan(answer.text, max_subtasks=max_subtasks)
    if plan:
        return plan, answer.seconds, f"{len(plan)} subtasks"
    reason = f", {answer.error}" if answer.error else ""
    if answer.finish == "length" and not answer.text.strip():
        reason = ", output cap consumed by reasoning"
    return plan, answer.seconds, f"0 subtasks (reply {len(answer.text)} chars{reason})"


def write_module(client: Client, spec: str, plan: list[dict], *, top: str = "TopModule",
                 timeout_each: float | None = None, examples: str = "",
                 budget=None, tail_needed: float = 260.0) -> tuple[str, list[dict]]:
    """Complete the module subtask by subtask, feeding the previous code forward.

    A subtask that returns no code block is skipped rather than aborting: partial
    progress is still a compilable module and beats an empty file.

    ``budget`` bounds the number of calls: once the time left is only enough for
    the testbench, one simulation and one repair, another rewrite of the module
    would cost the verification it needs.
    """
    steps: list[dict] = []
    code = ""
    if not plan:
        plan = [{"id": "1", "content": f"Implement {top} fully.", "source": spec}]
    for index, item in enumerate(plan):
        if index and budget is not None and budget.remaining() < tail_needed:
            steps.append({"id": item["id"], "seconds": 0.0, "chars": 0, "ok": False,
                          "error": f"skipped: {budget.remaining():.0f}s left"})
            break
        prompt = prompts.COMPLETE.format(
            spec=spec, previous=code or "(nothing yet)",
            task=item["content"], source=item.get("source") or "",
            examples=examples or "(none)")
        # 4096 is the declared output cap; anything smaller truncates the reply
        # mid-module on a reasoning model, and an unclosed fence yields nothing.
        answer = client.ask(prompt, max_tokens=4096, timeout=timeout_each,
                            label=f"complete_{item['id']}")
        candidate = extract_module(answer.text, top, allow_any=True) or ""
        step = {"id": item["id"], "seconds": round(answer.seconds, 2),
                "chars": len(candidate), "ok": bool(candidate.strip()),
                "error": answer.error or ("" if candidate.strip() else
                                          "output cap consumed by reasoning"
                                          if answer.finish == "length" else "no module block")}
        if candidate.strip():
            code = candidate
        steps.append(step)
        if not answer.ok:
            break

    if not code.strip():
        # Nothing compilable came back. One blunt retry is cheaper than
        # delivering an empty file, which scores zero without any signal.
        prompt = prompts.COMPLETE.format(
            spec=spec, previous="(nothing yet)",
            task=f"Write the complete {top} module now.", source="(the whole problem above)",
            examples=examples or "(none)")
        answer = client.ask(prompt, max_tokens=4096, timeout=timeout_each,
                            label="complete_retry")
        candidate = extract_module(answer.text, top, allow_any=True) or ""
        steps.append({"id": "retry", "seconds": round(answer.seconds, 2),
                      "chars": len(candidate), "ok": bool(candidate.strip()),
                      "error": answer.error or ("" if candidate.strip() else "no module block")})
        if candidate.strip():
            code = candidate
    return code, steps


BASELINE_SYS = ("You are an expert Verilog designer. Reply with a single "
                "synthesizable SystemVerilog module named {top}. Output only "
                "code — no prose, no markdown fences.")


def baseline_extract(text: str, top: str) -> str:
    """The reply the baseline prompt asks for: code, and no fences.

    A fence still wins when one shows up; without one the module is cut out of
    the raw reply, and when even that is missing the whole reply ships — that is
    the official baseline's contract, and an empty file scores zero either way.
    """
    blocks = extract_fences(text or "")
    body = blocks[0] if blocks else (text or "")
    match = re.search(rf"(module\s+{re.escape(top)}\b.*?endmodule)", body, re.S)
    return (match.group(1) if match else body).strip() + "\n"


def baseline_write(client: Client, spec: str, *, top: str = "TopModule",
                   timeout: float | None = None) -> tuple[str, float]:
    """One call, in the same shape as the contest baseline.

    This is the fallback for a problem nothing can check: no table, no diagram,
    no assertion that quotes the problem, no standard unit. Writing a plan first
    and a testbench after does not make such a problem more solvable — measured,
    it makes it less (106 prose problems: 83 right for the baseline's single
    call, 79 for this pipeline's multi-step chain) — and the budget those calls
    consume is better spent on the problems that do have a check.
    """
    answer = client.ask(spec, max_tokens=16384, timeout=timeout,
                        label="baseline_write",
                        system=BASELINE_SYS.format(top=top))
    return baseline_extract(answer.text, top), answer.seconds


def write_testbench(client: Client, spec: str, module: str, *, top: str = "TopModule",
                    timeout: float | None = None) -> tuple[str, float]:
    prompt = prompts.TESTBENCH.format(spec=spec, module=module, top=top)
    answer = client.ask(prompt, max_tokens=4096, timeout=timeout, label="testbench")
    blocks = extract_fences(answer.text)
    return (blocks[0] if blocks else ""), answer.seconds


def rewrite_testbench(client: Client, spec: str, module: str, error: str, *,
                      top: str = "TopModule", timeout: float | None = None
                      ) -> tuple[str, float]:
    """Ask for a simpler testbench after the first one failed to compile."""
    prompt = prompts.TESTBENCH_RETRY.format(error=error[-1500:], spec=spec,
                                            module=module, top=top)
    answer = client.ask(prompt, max_tokens=4096, timeout=timeout, label="testbench_retry")
    blocks = extract_fences(answer.text)
    return (blocks[0] if blocks else ""), answer.seconds
