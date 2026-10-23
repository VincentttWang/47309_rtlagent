"""Lexical checks that need no elaboration front end.

These are pure text rules so they also work on machines where the native
front end is unavailable.  They return plain findings; ``rtl_checks`` turns
them into ``CheckIssue`` objects so one implementation serves every tree.
"""

from __future__ import annotations

import re

STRING_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"')
SIZED_LITERAL = re.compile(r"(?<![\w'])(\d+)'([sS]?)([bBoOdDhH])([0-9a-fA-F_xXzZ]+)")
RADIX = {"b": 2, "o": 8, "d": 10, "h": 16}
TYPE_KEYWORDS = {
    "signed", "unsigned", "logic", "reg", "wire", "input", "output",
    "inout", "var", "bit", "integer", "int",
}


def literal_width_findings(source: str) -> list[dict]:
    """A sized literal must fit in the width it declares.

    ``8'd256`` is legal SystemVerilog but silently truncates to zero, which is
    how a ``sel < 8'd256`` guard became "never true".  Truncation is an error
    instead of something that only shows up in simulation.
    """

    findings: list[dict] = []
    text = STRING_LITERAL.sub('""', source)
    for match in SIZED_LITERAL.finditer(text):
        size = int(match.group(1))
        signed = bool(match.group(2))
        radix = RADIX[match.group(3).lower()]
        digits = match.group(4).replace("_", "")
        if size <= 0 or size > 1024:
            continue
        if any(char in "xXzZ" for char in digits):
            continue
        try:
            value = int(digits, radix)
        except ValueError:
            continue
        limit = 1 << (size - 1 if signed else size)
        if value >= limit:
            findings.append({
                "severity": "error",
                "code": "literal_width_overflow",
                "message": (
                    f"{match.group(0)} does not fit its declared {size}-bit width "
                    f"(value {value}); it would be silently truncated."
                ),
            })
    return findings


RESET_NAME = re.compile(r"^(?:a?reset\w*|a?rst\w*|s?rst\w*|resetn?|reset_n)$", re.IGNORECASE)
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)


def reset_port_findings(source: str) -> list[dict]:
    """A declared reset input must actually appear in the logic.

    Prob136 declared ``reset`` in the port list and never used it, so the
    state register started from ``x`` and 21 of 200 samples disagreed.  A
    declared control input that the body never mentions is always a defect:
    every reference solution in the public set with a reset port drives it.
    """

    text = COMMENT.sub(" ", source)
    header = re.search(r"\bmodule\b[^;]*;", text)
    if header is None:
        return []
    declared = [
        name for name in re.findall(r"[A-Za-z_]\w*", header.group(0))
        if RESET_NAME.match(name) and name != "module"
    ]
    if not declared:
        return []
    body = text[header.end():]
    # 非 ANSI 风格的端口声明写在模块体内，这些行不算"使用"。
    body = re.sub(r"(?m)^\s*(?:input|output|inout)\b[^;]*;", " ", body)
    return [
        {
            "severity": "error",
            "code": "reset_port_unused",
            "message": (
                f"reset input {name!r} is declared but never used in the module body; "
                "the registers would keep an undefined value after reset."
            ),
        }
        for name in dict.fromkeys(declared)
        if not re.search(rf"\b{re.escape(name)}\b", body)
    ]


def declared_signal_widths(source: str) -> dict[str, int]:
    """Declared widths parsed from plain declarations, without any frontend."""

    widths: dict[str, int] = {}
    for item in re.finditer(r"\b(?:input|output|inout|wire|reg|logic)\b([^,;)]*)", source):
        text = item.group(1)
        bounds = re.search(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", text)
        width = abs(int(bounds.group(1)) - int(bounds.group(2))) + 1 if bounds else 1
        names = [name for name in re.findall(r"[A-Za-z_]\w*", text) if name not in TYPE_KEYWORDS]
        if names:
            widths.setdefault(names[-1], width)
    return widths


def case_coverage_findings(source: str, widths: dict[str, int]) -> list[dict]:
    """Flag a ``case`` that cannot reach every value of its selector.

    Only numeric labels are counted.  A ``default`` branch or an unknown
    selector width makes the check abstain; it never guesses coverage.
    """

    findings: list[dict] = []
    for match in re.finditer(r"\bcase[zx]?\s*\(([^()]*)\)", source):
        selector = match.group(1).strip()
        width = widths.get(selector)
        if width is None or not 1 <= width <= 8:
            continue
        depth, end = 1, None
        for token in re.finditer(r"\b(case[zx]?|endcase)\b", source[match.end():]):
            depth += 1 if token.group(1) != "endcase" else -1
            if depth == 0:
                end = match.end() + token.start()
                break
        if end is None:
            continue
        body = source[match.end():end]
        if re.search(r"\bdefault\b", body):
            continue
        labels = set()
        # 只统计"行首标签 + 冒号"形式，行内右值和三元表达式不参与。
        for line in re.finditer(r"(?m)^\s*([^:\n]+?)\s*:(?!:)", body):
            for item in line.group(1).split(","):
                raw = item.strip()
                try:
                    if re.fullmatch(r"\d+'[bBoOdDhH][0-9a-fA-F_]+", raw):
                        digits = raw.split("'", 1)[1]
                        labels.add(int(digits[1:].replace("_", ""), RADIX[digits[0].lower()]))
                    elif re.fullmatch(r"\d+", raw):
                        labels.add(int(raw))
                except ValueError:
                    continue
        values = 1 << width
        if 0 < len(labels) < values:
            findings.append({
                "severity": "warning",
                "code": "case_coverage_gap",
                "message": (
                    f"case on {selector!r} covers {len(labels)} of {values} values "
                    "and has no default branch."
                ),
            })
    return findings
