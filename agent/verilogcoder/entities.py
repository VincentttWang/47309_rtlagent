"""Stage 2a: pull the signals and state notes out of the problem.

VerilogCoder calls this "entity extraction" (`TaskPlanAgent._extract_entity`) and
feeds the result into the knowledge graph. One call, one JSON object.
"""
from __future__ import annotations

import json
import re

from verilogcoder.client import Client

PROMPT = """Read this RTL problem and extract the entities it talks about.

[Problem]
{spec}

Output one JSON object and nothing else:
{{"signals": [{{"name": "port_or_signal", "role": "input|output|register|state|wire", "note": "one line from the problem"}}],
  "state_transitions": "the state/transition rules in one short paragraph, or empty",
  "examples": "any concrete values, rows or waveforms the problem gives, or empty"}}

Rules:
- every port in the interface list must appear
- internal registers or states the text names must appear
- quote the problem; do not invent behaviour
"""

_OBJECT = re.compile(r"\{.*\}", re.S)
_ROLES = {"input", "output", "register", "state", "wire"}


def parse(text: str) -> dict:
    match = _OBJECT.search(text or "")
    if not match:
        return {"signals": [], "state_transitions": "", "examples": ""}
    try:
        payload = json.loads(match.group(0))
    except ValueError:
        return {"signals": [], "state_transitions": "", "examples": ""}
    if not isinstance(payload, dict):
        return {"signals": [], "state_transitions": "", "examples": ""}
    signals = []
    for row in payload.get("signals") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        role = str(row.get("role") or "wire").strip().lower()
        signals.append({"name": name, "role": role if role in _ROLES else "wire",
                        "note": str(row.get("note") or "").strip()})
    return {"signals": signals,
            "state_transitions": str(payload.get("state_transitions") or "").strip(),
            "examples": str(payload.get("examples") or "").strip()}


def extract(client: Client, spec: str, *, timeout: float | None = None
            ) -> tuple[dict, float]:
    answer = client.ask(PROMPT.format(spec=spec), max_tokens=1024, timeout=timeout,
                        label="entities")
    return parse(answer.text), answer.seconds
