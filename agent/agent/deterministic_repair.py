"""诊断驱动的确定性修复（零 token，移植自队友实现 YH_Wang）。

只做"诊断文本明确指出、变换意图无歧义"的窄修复：过程赋值输出缺 logic 声明、
冗余 ANSI 端口重声明、非法单值 packed 范围、动态升序切片、循环越界等。
接入点：静态检查 error 之后（以静态 issue 为诊断）、verify 失败之后
（以工具链 log 为诊断）——能确定性修的就不花模型调用。

来源：examples/YH_Wang/src/fpga_agent/deterministic_repair.py（队友实现）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DeterministicRepairResult:
    source: str
    transformations: tuple[str, ...]

    @property
    def changed(self) -> bool:
        return bool(self.transformations)


PROCEDURAL_NET_DIAGNOSTIC = re.compile(
    r"procedural assignment to a non-register\s+([A-Za-z_]\w*)",
    flags=re.IGNORECASE,
)
DYNAMIC_ASCENDING_SLICE = re.compile(
    r"\[\s*(?P<base>[A-Za-z_]\w*)\s*\+\s*(?P<offset>\d+)\s*"
    r":\s*(?P=base)\s*\]"
)
SINGLE_VALUE_PACKED_DECLARATION = re.compile(
    r"(?P<prefix>\b(?:input|output|inout|wire|reg|logic|bit)\b"
    r"(?:\s+(?:wire|reg|logic|bit|signed|unsigned|var))*\s*)"
    r"\[\s*(?P<upper>\d+)\s*\]"
)
LOOP_RANGE_DIAGNOSTIC = re.compile(
    r"Loop variable ['\"](?P<var>[A-Za-z_]\w*)['\"] can index .*?"
    r"outside declared range \[\s*(?P<left>-?\d+)\s*:\s*(?P<right>-?\d+)\s*\]",
    flags=re.IGNORECASE,
)
ANSI_PORT_REDECLARATION_DIAGNOSTIC = re.compile(
    r"(?:ANSI port ['\"](?P<static>[A-Za-z_]\w*)['\"] is redeclared|"
    r"redeclaration of ANSI port ['\"](?P<vivado>[A-Za-z_]\w*)['\"])",
    flags=re.IGNORECASE,
)

MULTIPLE_DRIVERS_DIAGNOSTIC = re.compile(
    r"Signal\s+(?P<sig>[A-Za-z_]\w*)\s+has\s+\d+\s+continuous assignment drivers",
    flags=re.IGNORECASE,
)


def _diagnostic_text(failure: dict, static_issues: list[dict]) -> str:
    lines = [str(line) for line in failure.get("diagnostics", [])]
    lines.extend(str(issue.get("message", "")) for issue in static_issues)
    return "\n".join(lines)


def _declare_output_variable(source: str, signal: str) -> tuple[str, bool]:
    """Make one implicitly-net output a SystemVerilog variable.

    The pattern deliberately does not match output wire/reg/logic or a
    user-defined output type, so the transformation stays narrow.
    """

    pattern = re.compile(
        rf"\boutput\s+"
        rf"(?P<prefix>(?:(?:signed|unsigned)\s+)?(?:\[[^\]]+\]\s*)?)"
        rf"(?P<name>{re.escape(signal)})\b"
    )
    return pattern.subn(
        lambda match: "output logic "
        + match.group("prefix")
        + match.group("name"),
        source,
        count=1,
    )


def _has_procedural_assignment(source: str, signal: str) -> bool:
    continuous_spans = [
        (match.start(), match.end())
        for match in re.finditer(
            r"\bassign\b\s*.*?;", source, flags=re.DOTALL | re.IGNORECASE
        )
    ]
    characters = list(source)
    for start, end in continuous_spans:
        characters[start:end] = " " * (end - start)
    without_continuous = "".join(characters)
    return bool(
        re.search(
            rf"\b{re.escape(signal)}\b(?:\s*\[[^\]]+\])?\s*(?:<=|(?<![+\-*/%&|^])=(?!=)|[+\-*/%&|^]=)",
            without_continuous,
        )
    )


def _remove_redundant_ansi_port_declaration(
    source: str, signal: str
) -> tuple[str, bool]:
    """Remove one module-body declaration that duplicates an ANSI port."""

    header = re.search(
        r"\bmodule\s+[A-Za-z_]\w*\b\s*(?:#\s*\(.*?\)\s*)?\(.*?\)\s*;",
        source,
        flags=re.DOTALL,
    )
    if not header:
        return source, False
    head, tail = source[: header.end()], source[header.end() :]
    declaration = re.compile(
        r"(?m)^(?P<indent>\s*)(?P<prefix>(?:wire|reg|logic|bit)\b"
        r"(?:\s+(?:signed|unsigned))*\s*(?:\[[^\]]+\]\s*)?)"
        r"(?P<names>[^;\n]+);"
    )
    for match in declaration.finditer(tail):
        names = [item.strip() for item in match.group("names").split(",")]
        matching = [
            item
            for item in names
            if re.match(rf"^{re.escape(signal)}\b", item)
        ]
        if not matching:
            continue
        remaining = [item for item in names if item not in matching]
        replacement = ""
        if remaining:
            replacement = (
                match.group("indent")
                + match.group("prefix")
                + ", ".join(remaining)
                + ";"
            )
        repaired_tail = tail[: match.start()] + replacement + tail[match.end() :]
        return head + repaired_tail, True
    return source, False


def _dedup_continuous_drivers(source: str, signal: str) -> tuple[str, bool]:
    """同一信号的重复 assign 只保留第一条（后续驱动在仿真中是未定态，均属错误）。"""

    pattern = re.compile(
        rf"(?m)^\s*assign\s+{re.escape(signal)}\s*=\s*[^;]+;\s*\n?"
    )
    matches = list(pattern.finditer(source))
    if len(matches) < 2:
        return source, False
    out: list[str] = []
    last = 0
    for m in matches[1:]:
        out.append(source[last:m.start()])
        last = m.end()
    out.append(source[last:])
    return "".join(out), True


def apply_deterministic_repairs(
    source: str,
    *,
    failure: dict,
    static_issues: list[dict],
) -> DeterministicRepairResult:
    """Apply only diagnosis-backed transformations with unambiguous intent."""

    repaired = source
    transformations: list[str] = []
    diagnostics = _diagnostic_text(failure, static_issues)

    redeclared_signals: list[str] = []
    for match in ANSI_PORT_REDECLARATION_DIAGNOSTIC.finditer(diagnostics):
        signal = match.group("static") or match.group("vivado")
        if signal and signal not in redeclared_signals:
            redeclared_signals.append(signal)
    for signal in redeclared_signals:
        procedural = _has_procedural_assignment(repaired, signal)
        repaired, removed = _remove_redundant_ansi_port_declaration(
            repaired, signal
        )
        typed = False
        if procedural:
            repaired, count = _declare_output_variable(repaired, signal)
            typed = bool(count)
        if removed or typed:
            action = f"removed redundant ANSI port redeclaration for {signal}"
            if typed:
                action += " and declared the procedural output as logic"
            transformations.append(action)

    for signal in dict.fromkeys(PROCEDURAL_NET_DIAGNOSTIC.findall(diagnostics)):
        repaired, count = _declare_output_variable(repaired, signal)
        if count:
            transformations.append(
                f"declared procedurally assigned output {signal} as logic"
            )

    if re.search(
        r"single value range is not allowed in packed dimension|VRFC\s+10-2445",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        repaired, count = SINGLE_VALUE_PACKED_DECLARATION.subn(
            lambda match: match.group("prefix") + f"[{match.group('upper')}:0]",
            repaired,
        )
        if count:
            transformations.append(
                f"expanded {count} invalid single-value packed range(s)"
            )

    if re.search(
        r"part[- ]select|range expression|constant|VRFC\s+10-\d+",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        def replace_slice(match: re.Match[str]) -> str:
            width = int(match.group("offset")) + 1
            return f"[{match.group('base')} +: {width}]"

        repaired, count = DYNAMIC_ASCENDING_SLICE.subn(replace_slice, repaired)
        if count:
            transformations.append(
                f"converted {count} variable range select(s) to indexed part-select"
            )

    for match in LOOP_RANGE_DIAGNOSTIC.finditer(diagnostics):
        variable = match.group("var")
        maximum = max(int(match.group("left")), int(match.group("right")))
        loop_condition = re.compile(
            rf"(?P<prefix>\bfor\s*\([^;]*;\s*{re.escape(variable)}\s*)"
            rf"(?P<operator><|<=)\s*(?P<bound>\d+)",
            flags=re.IGNORECASE,
        )

        def repair_bound(loop_match: re.Match[str]) -> str:
            operator = loop_match.group("operator")
            old_bound = int(loop_match.group("bound"))
            new_bound = maximum + 1 if operator == "<" else maximum
            if old_bound <= new_bound:
                return loop_match.group(0)
            return loop_match.group("prefix") + operator + " " + str(new_bound)

        before_loop_repair = repaired
        repaired, _count = loop_condition.subn(repair_bound, repaired)
        if repaired != before_loop_repair:
            transformations.append(
                f"bounded loop variable {variable} to declared vector range"
            )

    for sig in dict.fromkeys(MULTIPLE_DRIVERS_DIAGNOSTIC.findall(diagnostics)):
        repaired, removed = _dedup_continuous_drivers(repaired, sig)
        if removed:
            transformations.append(
                f"removed duplicate continuous assignments to {sig} (kept the first)"
            )

    return DeterministicRepairResult(
        source=repaired.rstrip() + "\n",
        transformations=tuple(transformations),
    )
