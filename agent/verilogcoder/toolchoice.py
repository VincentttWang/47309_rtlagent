"""Which helper tool a problem needs — one question, asked once.

The triggers this replaces were keyword guesses: ``"karnaugh" in prompt``,
``line.startswith("time")``, ``"state machine" in prompt``. Measured on the 145
task set, the first two are exact and the third is not: it fires on 30 problems,
16 of which are prose the model itself says has no table (Lemmings, serial
protocols, HDL-C). Those 16 cost about 700 s of extraction that can only fail.

Asked the same question directly, the model is precise: on 156 problems it named
a state machine for 14 and every one of them really does print a state table or a
diagram — including four (088, 109, 134, 143) the keyword gate never saw. It
also never named a table tool without pointing at a row, because the answer is
required to carry a quote.

So the split of work is: the cheap deterministic triggers keep the two cases they
get exactly right (K-map, timing table), and the model decides the rest.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from verilogcoder.client import Client

TOOLS = ("kmap", "waveform", "fsm", "invariants", "none")
TABLE_TOOLS = {"kmap", "waveform", "fsm"}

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


@dataclass
class Choice:
    tool: str                       # one of TOOLS, or "" when nothing usable came back
    quote: str = ""
    why: str = ""
    quoted: bool = False            # the quote was found in the problem

    def summary(self) -> str:
        mark = "quote ok" if self.quoted else "no quote"
        return f"{self.tool or 'unknown'} ({mark})"


def _flat(text: str) -> str:
    return " ".join((text or "").split()).lower()


def quote_appears(quote: str, prompt: str, tool: str) -> bool:
    """Was that row copied from the problem?

    A K-map has no rows to copy — its table is a grid whose first line is the axis
    labels (``"ab"``). For that tool a short quote is normal, and the problem
    saying "Karnaugh" is the check that matters; everywhere else the quote has to
    be long enough to be a line of a table rather than a stray word.
    """
    body = _flat(quote)
    if not body or body not in _flat(prompt):
        return False
    if tool == "kmap":
        return "karnaugh" in _flat(prompt)
    return len(body) >= 8


def parse(payload, prompt: str) -> tuple[Choice | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["the reply is not a JSON object"]
    tool = str(payload.get("tool") or "").strip().lower()
    if tool not in TOOLS:
        return None, [f"tool is {payload.get('tool')!r}, not one of {TOOLS}"]
    quote = str(payload.get("quote") or "").strip()
    why = str(payload.get("why") or "").strip()[:200]
    quoted = quote_appears(quote, prompt, tool)
    if tool in TABLE_TOOLS and not quoted:
        # The tool was named but the table was not shown: that is a guess, and a
        # guess is worse than nothing because it sends the problem down a path
        # whose extraction can only fail.
        return Choice(tool="none", quote=quote, why=why, quoted=False), [
            f"tool {tool} was named but its quote is not in the problem"]
    return Choice(tool=tool, quote=quote, why=why, quoted=quoted), []


def choose(client: Client, spec: str, prompt: str, *,
           timeout: float | None = None) -> tuple[Choice | None, str]:
    """``(choice, note)`` — one call, no retry: a wrong answer costs a fallback."""
    answer = client.ask(CHOICE_PROMPT.format(spec=spec), max_tokens=1024,
                        timeout=timeout, label="tool_choice")
    payload = _json(answer.text)
    if payload is None:
        return None, "no JSON in the reply" + (f" ({answer.error})" if answer.error else "")
    choice, problems = parse(payload, prompt)
    if choice is None:
        return None, "; ".join(problems[:3])
    return choice, choice.summary() + (f": {choice.why[:60]}" if choice.why else "")


def _json(text: str):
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
