"""Ask the model to transcribe a table, then check it before believing it.

The model's only job here is perception: copy the block, name the variables,
list the cells. It never writes RTL for this path. Anything it returns is
validated by ``kmap.parse`` against the problem text and the port list; a
failed check is fed back as a specific complaint, twice at most.
"""
from __future__ import annotations

import json

from verilogcoder import interface, kmap as kmap_model

PROMPT = """Read the Karnaugh map in the problem below and transcribe it as JSON.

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

RETRY = """The transcription you gave does not pass the checks:

{problems}

[Problem]
{spec}

Read the problem above again and output the corrected JSON. Same rules as before:
values only from the problem, labels only as printed, every cell present.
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


def kmap(client, spec: str, ports: tuple[interface.Port, ...], *,
         timeout: float | None = None, retries: int = 2
         ) -> tuple[kmap_model.Kmap | None, str]:
    """``(map, note)``; ``map`` is ``None`` when the model did not produce a usable one."""
    answer = client.ask(PROMPT.format(spec=spec), max_tokens=3072, timeout=timeout,
                        label="kmap_spec")
    problems: list[str] = []
    payload = json_object(answer.text)
    if payload is not None:
        table, problems = kmap_model.parse(payload, ports, spec)
        if table:
            return table, table.summary()
        note = "; ".join(problems[:4]) or "no map in the reply"
    else:
        problems = ["the reply contained no JSON object"]
        note = "no JSON in the reply" + (f" ({answer.error})" if answer.error else "")

    for attempt in range(retries):
        if answer.finish == "timeout":
            break                      # the model is out of budget, not out of care
        prompt = RETRY.format(problems="\n".join(f"- {item}" for item in problems[:6]),
                              spec=spec)
        answer = client.ask(prompt, max_tokens=3072, timeout=timeout,
                            label=f"kmap_spec_retry{attempt + 1}")
        payload = json_object(answer.text)
        if payload is None:
            note = "retry returned no JSON"
            continue
        table, problems = kmap_model.parse(payload, ports, spec)
        if table:
            return table, table.summary()
        note = "; ".join(problems[:4])
    return None, note
