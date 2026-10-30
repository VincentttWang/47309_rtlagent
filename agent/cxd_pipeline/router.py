"""Which extractor should read this problem, and on what evidence.

The route is decided by what the problem *prints*, not by what it is about. A
Karnaugh grid, a time column and a drawn state diagram are each a data source a
parser can read; a paragraph of prose is not. Measured over the 156-problem set
against the hand-written W taxonomy (docs/expert_routing_20261024.md):

    cue                    fires   true class
    "karnaugh"/"k-map"         7      7      exact
    "-->" / "Present state"   19     19      exact
    line starting "time"      16     11      + 4 protocol problems, 1 hybrid
    keyword family (W6/W7)    91     43      useless as a discriminator

So only three cues are used, in the order above, and the route carries the
literal line that justified it. An empty evidence string means "nothing here can
be parsed": the caller must not run a table tool, and a mismatch reported by a
bench the model wrote for such a problem is not a fact about the design.

The model was asked to choose a tool for all 156 problems (`scripts/choice_probe.py`).
It committed 30 times and was right every time — and all 30 were problems one of
these three cues already catches. It also added two false K-map routes on prose.
A second opinion that never adds a true positive is not worth a call.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Words that make a printed trace an illustration rather than the specification.
# 108 (Rule 90) and 124 (Rule 110) print a time table, but the table shows eight
# ticks of a cellular automaton: the rule is the spec, the table only pictures it.
ILLUSTRATIVE = ("rule 90", "rule 110", "rule90", "rule110", "cellular automaton",
                "cellular automata", "game of life", "conway")

STATE_TABLE = re.compile(r"state\s*\|\s*next|present\s+state", re.IGNORECASE)
PORT = re.compile(r"^\s*-?\s*(?:input|output|inout)\s+([A-Za-z_]\w*)", re.IGNORECASE)
# The word, not the prefix: 156 opens a sentence with "timer delay, referred to
# as delay[3:0]" and ``startswith("time")`` read that as a column header. A
# header also carries at least two signal names, so "time" alone is not one.
TIME_HEADER = re.compile(r"^\s*time\b", re.IGNORECASE)


@dataclass(frozen=True)
class Route:
    """A decision, the text that supports it, and where the decision came from."""

    kind: str                 # "kmap" | "waveform" | "fsm" | "truthtable" | "prose"
    evidence: str = ""        # a line copied from the problem, "" for prose
    source: str = "cue"       # "cue" | "model" | "abstain"
    note: str = ""

    @property
    def verified(self) -> bool:
        """Is there something a parser can read, or only prose?"""
        return bool(self.evidence.strip())

    def __str__(self) -> str:
        return f"{self.kind} via {self.source}" + (f": {self.note}" if self.note else "")


PROSE = Route(kind="prose", source="abstain", note="nothing printable to parse")


def _line_with(prompt: str, test) -> str:
    for line in prompt.splitlines():
        if test(line):
            return line.strip()
    return ""


def _truth_table(prompt: str) -> tuple[str, int]:
    """A pipe table whose header row names ports of this module, and its rows.

    069 prints one and no cue sees it, because it is not a Karnaugh grid and
    says nothing about states. The header test is what keeps this exact: a
    prose table, a Karnaugh axis or a state table's label row does not have
    every cell named as a port of this module.
    """
    names = {match.group(1) for line in prompt.splitlines()
             if (match := PORT.match(line))}
    if not names:
        return "", 0
    lines = prompt.splitlines()
    for index, line in enumerate(lines):
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 3 or not all(cells) or not set(cells) <= names:
            continue
        rows = 1
        for later in lines[index + 1:]:
            shape = [cell.strip() for cell in later.split("|")]
            if len(shape) != len(cells) or not all(shape):
                break
            rows += 1
        if rows >= 3:
            return line.strip(), rows
    return "", 0



def _time_header(line: str) -> bool:
    """A row of column names: ``time  a  b  q``, not a sentence about timing.

    Every waveform header in the corpus is the word followed by bare signal
    names, so punctuation in the line or a token that is not an identifier both
    mean prose. 156's "timer delay, referred to as delay[3:0]" fails on the word
    boundary; "time is not important here, ..." fails on the comma.
    """
    tokens = line.split()
    if len(tokens) < 3 or tokens[0].lower() != "time":
        return False
    if any(mark in line for mark in ",.;:"):
        return False
    return all(re.fullmatch(r"[A-Za-z_]\w{0,15}", token) for token in tokens[1:])


def decide(prompt: str) -> Route:
    """The route for a problem, from its text alone. No model, no ports."""
    text = prompt or ""
    low = text.lower()
    lines = text.splitlines()

    if any(word in low for word in ILLUSTRATIVE):
        return Route(kind="prose", source="abstain",
                     note="the printed trace illustrates a rule, it is not the spec")

    if "karnaugh" in low or "k-map" in low:
        return Route(kind="kmap", source="cue",
                     evidence=_line_with(text, lambda l: "karnaugh" in l.lower()
                                         or "k-map" in l.lower()),
                     note="karnaugh map printed")

    time_line = _line_with(text, _time_header)
    if time_line:
        return Route(kind="waveform", source="cue", evidence=time_line,
                     note="time column printed")

    for line in lines:
        if "-->" in line or STATE_TABLE.search(line):
            return Route(kind="fsm", source="cue", evidence=line.strip(),
                         note="state table or diagram printed")

    header, rows = _truth_table(text)
    if header:
        return Route(kind="truthtable", source="cue", evidence=header,
                     note=f"truth table printed, {rows} rows")

    return PROSE


def from_model(kind: str, evidence: str, note: str = "") -> Route:
    """Wrap a model's answer. Without a quoted line it is a guess, so it is prose."""
    if kind not in {"kmap", "waveform", "fsm", "truthtable"} or not evidence.strip():
        return PROSE
    return Route(kind=kind, evidence=evidence, source="model", note=note)

