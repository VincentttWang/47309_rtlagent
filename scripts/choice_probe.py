#!/usr/bin/env python3
"""Ask the model which helper tool a problem needs, and nothing else.

This is step 0 of the tool-choice rewrite: measure how well a model picks the
tool before any of the tool plumbing is replaced. It writes one JSON line per
task, no RTL, no simulation, no grading.

    python3 scripts/choice_probe.py tasks_veval runs/choice_probe.jsonl

The quote field is the point of the exercise: a tool choice that cannot point at
a table row in the problem is a guess, so it is verified here rather than
trusted later.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

from verilogcoder import interface                       # noqa: E402
from verilogcoder.client import Client                   # noqa: E402
from verilogcoder.task import Budget                     # noqa: E402

CHOICE_PROMPT = """Before writing RTL, decide whether one helper tool should process
the problem below. The tool reads the problem and rewrites the part it covers as a
short table or a set of expressions; you would then write the RTL from that.

[Tools]
- kmap: the problem prints a Karnaugh map and asks for minimised logic.
- waveform: the problem prints a timing diagram, or a table whose first column is "time".
- fsm: the problem prints a state transition table, or a drawn state diagram made of
  boxes and arrows.
- invariants: there is no table and no diagram, but the sentences state checkable
  requirements about the outputs, one sentence at a time.
- none: none of the above; the problem has to be read and written directly.

[Problem]
{spec}

[Output]
{{"tool": "kmap|waveform|fsm|invariants|none",
  "quote": "<the first row of that table, or the first line of that diagram, copied
             verbatim from the problem; empty for invariants and none>",
  "why": "<one sentence>"}}

[Rules]
- quote must be copied from the problem character for character. If you cannot copy a
  table row or a diagram line, the answer is not kmap, waveform or fsm.
- A problem that only describes the behaviour in words is invariants or none, even when
  it says "state machine", "transition" or "finite state" many times.
- Output one JSON object and nothing else.
"""

TOOLS = {"kmap", "waveform", "fsm", "invariants", "none"}


def json_object(text: str):
    body = (text or "").strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-zA-Z]*\n", "", body)
        body = re.sub(r"\n```\s*$", "", body)
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(body[start:end + 1])
    except ValueError:
        return None


def quote_found(quote: str, prompt: str) -> bool:
    """The quote has to be in the problem, whitespace aside."""
    body = " ".join((quote or "").split()).lower()
    if len(body) < 8:
        return False
    return body in " ".join((prompt or "").split()).lower()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks_dir")
    parser.add_argument("output")
    parser.add_argument("--model", default="gpt-oss-20b")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    tasks = sorted(path for path in Path(args.tasks_dir).iterdir()
                   if (path / "prompt.txt").is_file())
    tasks = [path for path in tasks if (path / "task.json").is_file()]
    if args.limit:
        tasks = tasks[:args.limit]

    client = Client(model=args.model, budget=Budget(total_seconds=6 * 3600))
    out = open(args.output, "w", encoding="utf-8")
    for index, task in enumerate(tasks, 1):
        prompt = (task / "prompt.txt").read_text(encoding="utf-8")
        ports = interface.parse(prompt)
        spec = interface.augment(prompt, ports, "TopModule") if ports else prompt
        started = time.monotonic()
        answer = client.ask(CHOICE_PROMPT.format(spec=spec), max_tokens=1024,
                            timeout=120.0, label="choice")
        payload = json_object(answer.text) or {}
        tool = str(payload.get("tool") or "").strip().lower()
        quote = str(payload.get("quote") or "").strip()
        shown = quote_found(quote, prompt)
        record = {
            "task": task.name,
            "tool": tool if tool in TOOLS else "invalid",
            "quote": quote[:120],
            "quote_ok": shown,
            # a table tool whose quote is not in the problem is a guess
            "effective": ("none" if tool in {"kmap", "waveform", "fsm"} and not shown
                          else tool),
            "why": str(payload.get("why") or "")[:160],
            "seconds": round(time.monotonic() - started, 1),
            "raw": "" if payload else answer.text[:200],
        }
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
        out.flush()
        print("[%3d/%d] %-28s %-10s quote_ok=%-5s %5.1fs"
              % (index, len(tasks), task.name, record["effective"], shown,
                 record["seconds"]), flush=True)
    out.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
