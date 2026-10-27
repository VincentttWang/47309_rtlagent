"""Resolve the interface that a task specification actually declares.

A dataset identifier is not a specification. RTLLM's
``fixed_point_substractor`` entry ships a spec that declares the module as
``fixed_point_subtractor`` and a testbench that instantiates exactly that
name; treating the directory name as authoritative forces every candidate to
elaborate against a module the testbench cannot find.

Rule: an explicitly stated module name wins; a single embedded module header
is used next; the harness default is only a fallback.
"""

from __future__ import annotations

import re

_EXPLICIT_PATTERNS = (
    re.compile(
        r"(?im)^[ \t]*module[ \t]+name[ \t]*[:\-][ \t]*\n?[ \t]*([A-Za-z_]\w*)"
    ),
    re.compile(r"(?im)\bmodule[ \t]+name[ \t]+is[ \t]*[`'\"]?([A-Za-z_]\w*)"),
    re.compile(
        r"(?im)\bname[ \t]+of[ \t]+the[ \t]+module[ \t]+is[ \t]*[`'\"]?([A-Za-z_]\w*)"
    ),
)
_HEADER_PATTERN = re.compile(r"(?m)^[ \t]*module[ \t]+([A-Za-z_]\w*)[ \t]*(?:#|\()")
_NON_NAMES = {
    "the", "a", "an", "this", "that", "it", "is", "as", "below", "following",
    "specified", "given", "required", "same", "above",
}


def declared_module_name(prompt: str, default: str) -> str:
    """Return the module name the specification states, else ``default``."""

    text = prompt or ""
    for pattern in _EXPLICIT_PATTERNS:
        for match in pattern.finditer(text):
            name = match.group(1)
            if name.lower() not in _NON_NAMES:
                return name
    headers = {match.group(1) for match in _HEADER_PATTERN.finditer(text)}
    if len(headers) == 1:
        return headers.pop()
    return default


# ---------------------------------------------------------------------------
# Declared port contract
#
# Several benchmark families state the interface as two labelled blocks:
#
#     Module name:
#         ROM
#     Input ports:
#         addr [7:0]: 8-bit address
#     Output ports:
#         dout [15:0]: 16-bit data
#
# When that template is present it is authoritative: a module that omits a
# declared port cannot elaborate against any harness, so the omission is worth
# reporting before synthesis rather than after a graded failure.
# ---------------------------------------------------------------------------

_PORT_HEADER = re.compile(
    r"(?i)^[ \t]*(input|output|inout)[ \t]*ports?[ \t]*:[ \t]*$"
)
_PORT_ENTRY = re.compile(
    r"^[ \t]*(?P<name>[A-Za-z_]\w*)[ \t]*(?P<range>\[[^\]]*\])?"
    r"[ \t]*:[ \t]*(?P<description>\S.*)$"
)
_PORT_SECTION_STOP = (
    "parameter", "parameterized", "memory", "initial", "behavior",
    "implementation", "internal", "module name", "state", "note", "example",
)


def _is_section_terminator(line: str) -> bool:
    """A column-zero line that ends in a colon and carries no description."""

    if not line or line[0] in " \t":
        return False
    stripped = line.rstrip()
    if not stripped.endswith(":"):
        return False
    label = stripped[:-1].strip().lower()
    if not label or ":" in label:
        return False
    return label in _PORT_SECTION_STOP or len(label.split()) <= 3


def declared_ports(prompt: str) -> list[dict]:
    """Return the port contract stated by the specification template.

    Only the labelled ``Input ports:`` / ``Output ports:`` blocks are read. A
    block ends at the next column-zero heading, so prose that happens to look
    like ``Name: text`` further down the specification cannot invent a port.
    """

    ports: list[dict] = []
    direction: str | None = None
    for raw in (prompt or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        header = _PORT_HEADER.match(line)
        if header:
            direction = header.group(1).lower()
            continue
        if direction is None:
            continue
        if _is_section_terminator(line):
            direction = None
            continue
        entry = _PORT_ENTRY.match(line)
        if entry and entry.group("name").lower() not in _NON_NAMES:
            ports.append(
                {
                    "name": entry.group("name"),
                    "direction": direction,
                    "range": (entry.group("range") or "").replace(" ", ""),
                }
            )
    return ports


_DIRECTION = re.compile(r"\b(input|output|inout)\b")
_IDENTIFIER = re.compile(r"[A-Za-z_]\w*")


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current))
    return parts


def module_ports(source: str, top: str | None = None) -> list[dict]:
    """Best-effort ANSI port list of the module named ``top``.

    Design files may carry helper modules (a RAM primitive, a synchroniser)
    ahead of the graded one, so the named module wins over the first one.
    """

    headers = list(
        re.finditer(
            r"\bmodule\s+(?P<name>[A-Za-z_]\w*)[^;(]*?"
            r"(?:#\s*\([^)]*\)\s*)?\((?P<ports>.*?)\)\s*;",
            source,
            flags=re.DOTALL,
        )
    )
    if not headers:
        return []
    def _matches(match) -> bool:
        if not top:
            return False
        name = match.group("name")
        return name == top or name.endswith("_" + top)

    chosen = next((m for m in headers if _matches(m)), headers[0])
    ports: list[dict] = []
    for chunk in _split_top_level(chosen.group("ports")):
        stripped = re.sub(r"//[^\n]*|/\*.*?\*/", " ", chunk, flags=re.DOTALL).strip()
        if not stripped:
            continue
        direction = _DIRECTION.search(stripped)
        identifiers = _IDENTIFIER.findall(stripped)
        if not identifiers:
            continue
        name = identifiers[-1]
        if name in {"input", "output", "inout", "wire", "reg", "logic", "signed",
                    "unsigned", "var", "bit"}:
            continue
        ranges = re.findall(r"\[[^\]]*\]", stripped)
        ports.append(
            {
                "name": name,
                "direction": direction.group(1) if direction else None,
                "range": ranges[0].replace(" ", "") if ranges else "",
            }
        )
    return ports


def interface_mismatches(prompt: str, source: str) -> list[str]:
    """Report declared ports that the candidate does not implement."""

    expected = declared_ports(prompt)
    if not expected:
        return []
    top = declared_module_name(prompt, "")
    actual = {port["name"]: port for port in module_ports(source, top or None)}
    problems: list[str] = []
    for port in expected:
        found = actual.get(port["name"])
        if found is None:
            problems.append(
                f"declared {port['direction']} port '{port['name']}' "
                f"{port['range'] or ''} is missing from the module header"
            )
            continue
        if (found["direction"] and port["direction"]
                and found["direction"] != port["direction"]):
            problems.append(
                f"port '{port['name']}' is declared {port['direction']} but "
                f"implemented as {found['direction']}"
            )
    return problems
