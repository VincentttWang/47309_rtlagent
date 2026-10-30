"""Ask the model to transcribe a table, then check it before believing it.

The model's only job here is perception: copy the block, name the variables,
list the cells or the edges. It never writes RTL for these paths. Anything it
returns is validated against the problem text and the port list; a failed
check is fed back as a specific complaint, twice at most.
"""
from __future__ import annotations

import json
import re

from verilogcoder import fsm as fsm_model
from verilogcoder import interface
from verilogcoder import kmap as kmap_model
from verilogcoder import invariants as inv_model
from verilogcoder import logicast
from verilogcoder import units as unit_model
from verilogcoder import wavecombo
from verilogcoder import waveframes

DIAGRAM = re.compile(r"^\s*\S+\s*(\([^)]*\))?\s*-{2,}[^>]*->", re.M)


def has_table_text(spec: str) -> bool:
    """Does the problem visibly contain a diagram or a piped table?"""
    return bool(DIAGRAM.search(spec or "")) or any(
        line.count("|") >= 2 for line in (spec or "").splitlines())


def evidence_lines(spec: str) -> str:
    """The lines that look tabular, quoted back verbatim for the retry."""
    lines = [line.rstrip() for line in (spec or "").splitlines()
             if DIAGRAM.search(line) or line.count("|") >= 2]
    return "\n".join(lines[:8]) or "(none found)"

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
  "state_outputs": {{"A": {{"z": 0}}}},
  "clock_port": "clk",
  "reset_port": "reset"}}

[Rules]
- quote: copy the diagram lines or the table rows exactly as printed. Do not paraphrase.
- states in the order they first appear.
- clock_port / reset_port: copy the port names from the interface list above.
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

FSM_LOGIC_PROMPT = """This module has no clock. The current state arrives on an input port, and the
module only computes the next-state bits it exposes. Transcribe the state machine below.

[Problem]
{spec}

[Output]
{{"kind": "fsm",
  "quote": "<the diagram lines or the table rows, copied verbatim>",
  "states": ["A", "B"],
  "reset_state": "A",
  "moore": true,
  "inputs": ["w"],
  "transitions": [{{"from": "A", "when": {{"w": 0}}, "to": "A"}}],
  "state_input": "y",
  "state_codes": {{"A": 0, "B": 1}},
  "output_bits": {{"Y1": 1}}}}

[Rules]
- state_input: the input port that carries the current state.
- state_codes: the assignment the problem states (a one-hot code is 1, 2, 4, ...).
  If the problem gives none, use 0, 1, 2, ... in state order.
- output_bits: map each output port to the next-state bit index it exposes. A port
  that carries a single bit gets one index: {{"Y1": 1}}. A port that carries the whole
  next state gets one index per bit, most significant first: {{"next_state": [1, 0]}}.
  Every output port must appear.
  (for example Y1 -> 1). The bits are of the NEXT state, not of the current one.
- inputs: only the data input ports the transitions test, never the state input.
- Every state needs exactly one transition for every combination of those inputs.
- quote: copy the diagram lines exactly as printed.
- If the problem shows no state diagram or table, output {{"kind": "none"}}.
- Output one JSON object and nothing else.
"""

HANDOFF = """Write the SystemVerilog module for the problem below.

[Problem]
{spec}

[Verified logic - use it verbatim]
{equations}

[Implementation notes]
{notes}

[Interface - must match exactly]
{header}

[Rules]
- Keep every equation exactly as written: same operators, same bit selects, same widths.
- state and next are the state register and its next value; declare them when the
  notes mention them.
- Add only the structure the problem asks for (assign statements, always_comb, registers).
- Do not add, rename or reorder ports. No clock or reset the problem does not declare.
- One code block in a ```systemverilog fence, nothing else.
"""

TABLE_HANDOFF = """Write the SystemVerilog module for the problem below.

[Problem]
{spec}

[Verified table - every row below was printed in the problem]
{facts}

[Implementation notes]
{notes}

[Interface - must match exactly]
{header}

[Rules]
- The module must produce exactly these outputs for these inputs; nothing else is specified.
- Use case, assign or a lookup however you like, but keep the port names and widths.
- A combination that is not listed has no required behaviour. Pick anything, except x.
- Do not add, rename or reorder ports. No clock or reset the problem does not declare.
- One code block in a ```systemverilog fence, nothing else.
"""

VERIFY = """Two short expressions were derived from the state machine below. Check them
against the diagram: every transition should be covered, and every state's
output should match.

[Problem]
{spec}

[Expressions]
{equations}

Answer with one JSON object and nothing else.
If they agree: {{"agree": true}}
If one is wrong, name a single point where it is wrong so the claim can be checked:
{{"agree": false, "signal": "<which expression>", "state": "<state name>",
  "inputs": {{"<input>": 0}}, "expected": <what the diagram requires>,
  "got": <what the expression above gives>, "why": "<one sentence>"}}
"""

WAVE_PROMPT = """Read the table below and transcribe it as JSON. Each row is one moment in time.

[Problem]
{spec}

[Output]
{{"kind": "waveform",
  "quote": "<the table rows copied verbatim>",
  "time": [0, 5, 10, 15],
  "clock": "clk",
  "clk": [0, 1, 0, 1],
  "a": [0, 0, 0, 0],
  "q": ["x", "x", "x", 1]}}

[Rules]
- One array per port in the interface, named exactly as the port.
- "time" is the time column as printed, one number per row.
- "clock" is the name of the clock port. If the table has no clock column, write null.
- Values are copied as printed, not converted: "x" stays "x", and a multi-bit port
  keeps its hexadecimal text ("2c" for 8 bits, "1232" for 16 bits).
- If a column shows a signal name instead of a number, the signal never changes;
  copy that letter as it is printed.
- If the problem shows no table, output {{"kind": "none"}}.
- Output one JSON object and nothing else.
"""

INVARIANT_PROMPT = """The problem below describes a circuit in words. Translate every
sentence that states a requirement into one checkable assertion. Do not write
SystemVerilog and do not describe the module — only the assertions.

[Problem]
{spec}

[Output]
{{"kind": "invariants",
  "quote": "<one line copied from the problem>",
  "rules": [
    {{"id": "r1", "invariant": "<the requirement in your words>",
      "check": {{"kind": "implies", "when": "<expr>", "then": "<expr>"}},
      "quote": "<the sentence this comes from>"}},
    {{"id": "r2", "invariant": "...",
      "check": {{"kind": "equals", "signal": "out", "expr": "<expr>"}},
      "quote": "..."}}],
  "ambiguities": ["<something the problem never pins down>"]}}

[Rules]
- One rule per requirement. Every output port must be mentioned by at least one rule.
- Use "equals" whenever the problem fixes the value, and put the condition in the
  expression: {{"kind":"equals","signal":"pedge[0]","expr":"(prev_in[0]==0 && in[0]==1) ? 1'b1 : 1'b0"}}.
  "implies" states one direction only and a wrong design slips through it: the rule
  "on a 0-to-1 edge pedge is 1" is satisfied by a design that simply outputs
  pedge = in. Only use "implies" when the problem really says nothing about the
  other case.
- check.kind is exactly one of:
  implies — whenever <when> holds, <then> must hold
  equals  — <signal> must equal <expr>
  range   — <signal> is between min and max
  after   — once <trigger> happens, <hold> must stay true until reset. Use it for
            anything that happens over cycles ("stays high until reset",
            "remains 1 after a 1-to-0 transition"). Give trigger and hold; the
            hold is first checked one cycle after the trigger.
- Expressions use only port names, bit selects (in[3]), the operators
  & | ^ ^~ ! == != < > <= >= && || and ?:, and numeric literals such as 3'd5.
  No assignments, no if, no $, no function calls.
- The value an input port held on the previous clock cycle is written prev_<port>:
  prev_in[3] is bit 3 of in one cycle ago. Never invent other names for it.
- quote must be copied word for word from the problem.
- ambiguities lists what the problem leaves unclear. Use [] when nothing is.
- Output one JSON object and nothing else.
"""

RETRY = """The transcription you gave does not pass the checks:

{problems}

These lines of the problem look like a table or diagram. Check them against what
you wrote:

{evidence}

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


INVARIANT_RETRY = """Your previous reply did not pass the checks:

{problems}

This task is only to list assertions about the problem — no SystemVerilog, no
module. "rules" must be an array of JSON objects, never an array of strings:

  "rules": [
    {{"id": "r1", "invariant": "<the requirement in your words>",
      "check": {{"kind": "equals", "signal": "out", "expr": "<expression>"}},
      "quote": "<the sentence this comes from>"}},
    {{"id": "r2", "invariant": "<another requirement>",
      "check": {{"kind": "implies", "when": "<expr>", "then": "<expr>"}},
      "quote": "<a different sentence>"}}
  ]

Every rule needs a "check" object whose "kind" is one of: equals (signal,
expr), implies (when, then), range (signal, min, max), after (trigger, hold).
One rule per sentence: two rules with the same quote are refused, because that
is one requirement counted twice and the second one is usually a restatement
that pins the output to a constant. Use port names only; the value an input
held one clock cycle ago is written prev_<port>.

[Problem]
{spec}

Output one JSON object with "kind": "invariants", a "quote", a "rules" array
and an "ambiguities" array. Nothing else.
"""


def _transcribe(client, prompt: str, spec: str, ports: tuple[interface.Port, ...],
                parser, label: str, timeout: float | None, retries: int,
                retry_prompt: str | None = None):
    answer = client.ask(prompt.format(spec=spec), max_tokens=4096, timeout=timeout,
                        label=label)
    problems: list[str] = []
    payload = json_object(answer.text)
    if payload is not None and str(payload.get("kind", "")).lower() == "none":
        # "There is no table here" is an answer — unless the problem plainly
        # shows one, in which case the model misread it and gets one more go.
        if not has_table_text(spec):
            return None, "the problem has no table of this kind"
        problems = ["the problem does contain a diagram or table, but you answered kind=none"]
        note = "the model answered kind=none although the problem shows a table"
    elif payload is not None:
        parsed, problems = parser(payload, ports, spec)
        if parsed:
            return parsed, parsed.summary()
        note = "; ".join(problems[:4]) or "the transcription did not validate"
        if problems and all("not stated" in item for item in problems):
            # The problem does not say, and asking again will not make it say.
            return None, note
    else:
        problems = ["the reply contained no JSON object"]
        note = "no JSON in the reply" + (f" ({answer.error})" if answer.error else "")

    for attempt in range(retries):
        if answer.finish == "timeout":
            break                      # out of budget, not out of care
        template = retry_prompt or RETRY
        prompt_text = template.format(
            problems="\n".join(f"- {item}" for item in problems[:6]),
            evidence=evidence_lines(spec), spec=spec)
        answer = client.ask(prompt_text, max_tokens=4096, timeout=timeout,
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
         timeout: float | None = None, retries: int = 3):
    """``(map, note)``; ``map`` is ``None`` when the model did not produce a usable one."""
    return _transcribe(client, KMAP_PROMPT, spec, ports, kmap_model.parse,
                       "kmap_spec", timeout, retries)


def fsm(client, spec: str, ports: tuple[interface.Port, ...], *,
        timeout: float | None = None, retries: int = 3):
    """``(machine, note)``; ``machine`` is ``None`` when nothing usable came back.

    The clocked shape is asked first because it is the common case and its
    schema is small. A module with no clock can only be told apart after a
    transcription fails on that point, so the next-state-logic shape gets its
    own, narrower question instead of widening the first one.
    """
    machine, note = _transcribe(client, FSM_PROMPT, spec, ports, fsm_model.parse,
                                "fsm_spec", timeout, 0)
    if machine:
        return machine, note
    if "clock" in note.lower():
        # Wrong shape, not a bad transcription: ask the narrower question.
        return _transcribe(client, FSM_LOGIC_PROMPT, spec, ports, fsm_model.parse,
                           "fsm_logic_spec", timeout, retries)
    return _transcribe(client, FSM_PROMPT, spec, ports, fsm_model.parse,
                       "fsm_spec", timeout, retries)


def _wave_parser(payload, ports, prompt):
    """A table with no clock column is a truth table, not a state machine."""
    clock = str((payload or {}).get("clock") or "").strip().lower()
    if clock in {"", "null", "none"}:
        return wavecombo.parse(payload, ports, prompt)
    return waveframes.parse(payload, ports, prompt)


UNIT_RETRY = """The unit description was refused:

{problems}

Answer again with one JSON object and nothing else — no SystemVerilog, no
explanation. Name the template, the port jobs and the slots. Every port of the
problem must do some job, and every number in slots must be a number the problem
states.

{{"template": "counter", "roles": {{"clock": "clk", "load": "load", "data": "q"}},
 "slots": {{"min": 0, "max": 9}}, "quote": "counts from 0 to 9"}}

[Problem]
{spec}
"""

LOGIC_RETRY = """The graph was refused:

{problems}

Draw the problem below again as a graph of operations, not as expressions and not
as Verilog. "nodes" must contain at least one node, every node needs a quote, and
each entry of "outputs" must name a node id.

In "sentences", copy the sentences of [Problem] below — not anything from this
message. The port list and the preamble are not sentences and are not counted.

[Problem]
{spec}

One JSON object: {{"kind": "logic", "nodes": [{{"id", "op", "args", "quote"}}],
"outputs": {{"port": "node id"}}, "sentences": [{{"text", "used_by"}}]}}.
"""


def logic(client, spec: str, ports: tuple[interface.Port, ...], prompt: str, *,
          timeout: float | None = None, retries: int = 1):
    """``(graph, note)`` — the described circuit as a graph of operations.

    The quotes and the sentence list are checked against ``prompt`` (the problem
    as printed), not against ``spec`` (which carries the interface block too).
    """
    answer = client.ask(logicast.LOGIC_PROMPT.format(spec=spec), max_tokens=4096,
                        timeout=timeout, label="logic_spec")
    payload = json_object(answer.text)
    if isinstance(payload, dict) and str(payload.get("kind") or "").lower() == "none":
        # The model says the circuit needs an operation the table does not have.
        # Asking again cannot add operators, so hand back and let the caller use
        # its normal path instead of spending another two minutes.
        why = str(payload.get("why") or "").strip()[:120]
        return None, f"no operator fits: {why}"
    graph, problems = ((logicast.parse(payload, ports, prompt)) if payload
                       else (None, ["no JSON in the reply"]))
    if graph:
        return graph, graph.summary()
    note = "; ".join(problems[:4])
    for attempt in range(retries):
        text = LOGIC_RETRY.format(
            problems="\n".join(f"- {item}" for item in problems[:6]), spec=spec)
        answer = client.ask(text, max_tokens=4096, timeout=timeout,
                            label=f"logic_spec_retry{attempt + 1}")
        payload = json_object(answer.text)
        if not payload:
            note = "retry returned no JSON"
            continue
        graph, problems = logicast.parse(payload, ports, prompt)
        if graph:
            return graph, graph.summary()
        note = "; ".join(problems[:4])
    return None, note


def units(client, spec: str, ports: tuple[interface.Port, ...], prompt: str, *,
          timeout: float | None = None, retries: int = 1):
    """``(unit, note)`` — which standard unit this is, and its slots.

    The quotes are checked against ``prompt`` (the problem as printed), not
    against ``spec`` (which carries the interface block too).
    """
    answer = client.ask(unit_model.PROMPT.format(spec=spec), max_tokens=2048,
                        timeout=timeout, label="unit_spec")
    payload = json_object(answer.text)
    if isinstance(payload, dict) and str(payload.get("kind") or "").lower() == "none":
        # Not one of the four units. Asking again cannot add a template.
        return None, f"not a standard unit: {str(payload.get('why') or '')[:100]}"
    unit, problems = ((unit_model.parse(payload, ports, prompt)) if payload
                      else (None, ["no JSON in the reply"]))
    if unit:
        return unit, unit.summary()
    note = "; ".join(problems[:4])
    for attempt in range(retries):
        text = UNIT_RETRY.format(
            problems="\n".join(f"- {item}" for item in problems[:6]), spec=spec)
        answer = client.ask(text, max_tokens=2048, timeout=timeout,
                            label=f"unit_spec_retry{attempt + 1}")
        payload = json_object(answer.text)
        if not payload:
            note = "retry returned no JSON"
            continue
        unit, problems = unit_model.parse(payload, ports, prompt)
        if unit:
            return unit, unit.summary()
        note = "; ".join(problems[:4])
    return None, note


def invariants(client, spec: str, ports: tuple[interface.Port, ...], *,
               timeout: float | None = None, retries: int = 1):
    """``(invariants, note)`` — one assertion per sentence of the problem."""
    return _transcribe(client, INVARIANT_PROMPT, spec, ports, inv_model.parse,
                       "invariants", timeout, retries, retry_prompt=INVARIANT_RETRY)


def waveform(client, spec: str, ports: tuple[interface.Port, ...], *,
             timeout: float | None = None, retries: int = 2):
    """``(frames or table, note)`` — a timing diagram or a combinational table."""
    return _transcribe(client, WAVE_PROMPT, spec, ports, _wave_parser,
                       "wave_spec", timeout, retries)


def handoff(client, spec: str, equations: dict[str, str],
            ports: tuple[interface.Port, ...], top: str = "TopModule", *,
            notes: str = "", timeout: float | None = None):
    """Give the verified equations to the model and let it write the wrapper.

    Used when the problem wants a shape the templates do not cover: next-state
    logic exposed as outputs, a required encoding, a mux. The equations are the
    answer; the model only places them.
    """
    body = "\n".join(f"  {name} = {expression};" for name, expression in equations.items())
    prompt = HANDOFF.format(spec=spec, equations=body, notes=notes or "(none)",
                            header=interface.canonical(ports, top))
    return client.ask(prompt, max_tokens=2048, timeout=timeout, label="expr_handoff")


def handoff_table(client, spec: str, facts: str,
                  ports: tuple[interface.Port, ...], top: str = "TopModule", *,
                  notes: str = "", timeout: float | None = None):
    """Give the observed rows to the model and let it write the module.

    A drawn truth table has no expressions to hand over — the shortest exact
    form is a lookup — so what is passed on is the data, not a formula. Same
    split as ``handoff``: the reading is settled here, the RTL is the model's.
    """
    prompt = TABLE_HANDOFF.format(spec=spec, facts=facts, notes=notes or "(none)",
                                  header=interface.canonical(ports, top))
    return client.ask(prompt, max_tokens=2048, timeout=timeout, label="table_handoff")


def verify(client, spec: str, equations: dict[str, str], *,
           timeout: float | None = None) -> tuple[bool, str, dict | None, float]:
    """Ask the model whether the equations match the diagram.

    A one-line expression such as ``z = 1'b0`` next to a diagram that marks two
    states with a 1 is a discrepancy a reader can spot; the same error buried in
    a twelve-row table is not. A complaint is only useful if it names a point,
    so the reply must carry a counterexample — the caller checks it against the
    equation before acting on it.
    """
    body = "\n".join(f"  {name} = {expression};" for name, expression in equations.items())
    answer = client.ask(VERIFY.format(spec=spec, equations=body), max_tokens=1024,
                        timeout=timeout, label="expr_check")
    payload = json_object(answer.text) or {}
    agree = payload.get("agree")
    if not isinstance(agree, bool):
        # No verdict is not agreement. 079 answered with prose, the check was
        # recorded as passed, and the wrapper went on to score L1; the caller's
        # reaction to a "no" without a counterexample is only a trace line, so
        # saying "not confirmed" here costs nothing and stops the trace lying.
        return False, "no verdict in the reply", None, answer.seconds
    counter = payload if agree is False else None
    return agree, str(payload.get("why") or "").strip()[:160], counter, answer.seconds
