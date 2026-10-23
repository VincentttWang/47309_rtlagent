"""Ask the model to transcribe a table, then check it before believing it.

The model's only job here is perception: copy the block, name the variables,
list the cells or the edges. It never writes RTL for these paths. Anything it
returns is validated against the problem text and the port list; a failed
check is fed back as a specific complaint, twice at most.
"""
from __future__ import annotations

import json

from verilogcoder import fsm as fsm_model
from verilogcoder import interface
from verilogcoder import kmap as kmap_model

KMAP_PROMPT = """Read the Karnaugh map in the problem below and transcribe it as JSON.

[Problem]
{spec}

[Output]
{{"kind": "kmap",
  "quote": "<the map copied verbatim from the problem, line by line>",
  "row_vars": ["c", "d"],
  "col_vars": ["a", "b"],
  "rows": ["00", "01", "11", "10"],
  "cols": ["01", "00", "10", "11"],
  "cells": [{{"row": "00", "col": "01", "value": "1"}}],
  "output": "out"}}

[Rules]
- quote must be copied verbatim from the problem. Do not reformat, reorder or fix it.
- row_vars/col_vars are the variable names printed above the row and column labels,
  most significant first.
- rows/cols are the labels exactly as printed. Do not sort them and do not assume
  Gray-code order: a rotated layout such as 01 00 10 11 is normal.
- One entry per cell, no omissions, row_major order.
- value is "0", "1" or "x" for a don't-care cell.
- output must be the output port declared in the interface list above.
- If the problem has no Karnaugh map, output {{"kind": "none"}}.
- Output one JSON object and nothing else.
"""

FSM_PROMPT = """Read the state machine in the problem below and transcribe it as JSON.

[Problem]
{spec}

[Output]
{{"kind": "fsm",
  "quote": "<the diagram lines or the table rows, copied verbatim>",
  "states": ["A", "B"],
  "reset_state": "A",
  "reset_style": "sync",
  "reset_level": "high",
  "moore": true,
  "inputs": ["w"],
  "transitions": [{{"from": "A", "when": {{"w": 0}}, "to": "A"}}],
  "state_outputs": {{"A": {{"z": 0}}}}}}

[Rules]
- quote: copy the diagram lines or the table rows exactly as printed. Do not paraphrase.
- states in the order they first appear.
- reset_state, reset_style (sync/async) and reset_level (high/low) come from the
  problem text only. If the text does not say, write "unknown" - do not guess.
- inputs: only the data input ports the transitions test, never clk or reset.
- Every state needs exactly one transition for every combination of those inputs.
- state_outputs: the Moore output of each state.
- Only Moore machines. If the output depends on the input too (Mealy), output
  {{"kind": "none"}}.
- If the problem shows neither a state diagram nor a state table, output
  {{"kind": "none"}}.
- Output one JSON object and nothing else.
"""

RETRY = """The transcription you gave does not pass the checks:

{problems}

[Problem]
{spec}

Read the problem above again and output the corrected JSON. Same rules as before:
values only from the problem, labels only as printed, every cell or edge present.
"""


def json_object(text: str) -> dict | None:
    """The first balanced JSON object in a reply, tolerating prose around it."""
    start = text.find("{")
    while start != -1:
        depth, in_string, escaped = 0, False, False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        payload = json.loads(text[start:index + 1])
                    except ValueError:
                        break
                    return payload if isinstance(payload, dict) else None
        start = text.find("{", start + 1)
    return None


def _transcribe(client, prompt: str, spec: str, ports: tuple[interface.Port, ...],
                parser, label: str, timeout: float | None, retries: int):
    answer = client.ask(prompt.format(spec=spec), max_tokens=3072, timeout=timeout,
                        label=label)
    problems: list[str] = []
    payload = json_object(answer.text)
    if payload is not None and str(payload.get("kind", "")).lower() == "none":
        # A deliberate "there is no table here" is an answer, not a failure:
        # re-asking only burns a call.
        return None, "the problem has no table of this kind"
    if payload is not None:
        parsed, problems = parser(payload, ports, spec)
        if parsed:
            return parsed, parsed.summary()
        note = "; ".join(problems[:4]) or "the transcription did not validate"
    else:
        problems = ["the reply contained no JSON object"]
        note = "no JSON in the reply" + (f" ({answer.error})" if answer.error else "")

    for attempt in range(retries):
        if answer.finish == "timeout":
            break                      # out of budget, not out of care
        prompt_text = RETRY.format(problems="\n".join(f"- {item}" for item in problems[:6]),
                                   spec=spec)
        answer = client.ask(prompt_text, max_tokens=3072, timeout=timeout,
                            label=f"{label}_retry{attempt + 1}")
        payload = json_object(answer.text)
        if payload is None:
            note = "retry returned no JSON"
            continue
        if str(payload.get("kind", "")).lower() == "none":
            return None, "the problem has no table of this kind"
        parsed, problems = parser(payload, ports, spec)
        if parsed:
            return parsed, parsed.summary()
        note = "; ".join(problems[:4])
    return None, note


def kmap(client, spec: str, ports: tuple[interface.Port, ...], *,
         timeout: float | None = None, retries: int = 2):
    """``(map, note)``; ``map`` is ``None`` when the model did not produce a usable one."""
    return _transcribe(client, KMAP_PROMPT, spec, ports, kmap_model.parse,
                       "kmap_spec", timeout, retries)


def fsm(client, spec: str, ports: tuple[interface.Port, ...], *,
        timeout: float | None = None, retries: int = 2):
    """``(machine, note)``; ``machine`` is ``None`` when nothing usable came back."""
    return _transcribe(client, FSM_PROMPT, spec, ports, fsm_model.parse,
                       "fsm_spec", timeout, retries)
