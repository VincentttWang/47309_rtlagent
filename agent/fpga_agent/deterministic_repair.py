from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DeterministicRepairResult:
    source: str
    transformations: tuple[str, ...]
    public_rebuild: bool = False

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
INVALID_LOOP_DISABLE = re.compile(
    r"\bdisable\s+(?P<keyword>for|while|repeat|foreach)\s*;",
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


# --------------------------------------------------------------------------
# Proactive normalization
#
# Everything below is applied to *every* candidate before the first compile.
# Each rule targets a construct that either cannot compile at all (so the
# original could never score) or that contradicts a declaration already
# present in the same file. No rule depends on a diagnostic string, and no
# rule can fire on code that is already legal and consistent.
# --------------------------------------------------------------------------

PROCEDURAL_STATEMENT_TARGET = re.compile(
    r"(?m)(?:^|[;:)]\s*|\bbegin\b|\belse\b|\bend\b)\s*"
    r"(?P<name>[A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)?(?:<=|=(?!=))"
)
BODY_VARIABLE_DECLARATION = re.compile(
    r"(?m)^\s*(?:reg|logic|bit|var|wire)\b[^;\n]*\b(?P<name>{signal})\b"
)


def _strip_comments(source: str) -> str:
    """Remove comments so prose in a comment cannot look like an assignment."""

    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", " ", source)


def _procedural_assignment_targets(source: str) -> list[str]:
    """Identifiers on the left of a procedural assignment, in source order."""

    code = _strip_comments(source)
    without_continuous = re.sub(
        r"\bassign\b\s*.*?;", "", code, flags=re.DOTALL | re.IGNORECASE
    )
    seen: dict[str, None] = {}
    for match in PROCEDURAL_STATEMENT_TARGET.finditer(without_continuous):
        seen.setdefault(match.group("name"), None)
    return list(seen)


def _has_separate_variable_declaration(source: str, signal: str) -> bool:
    """True when the module body already declares the signal as a variable."""

    pattern = BODY_VARIABLE_DECLARATION.pattern.format(signal=re.escape(signal))
    return bool(re.search(pattern, source))


SINGLE_VALUE_PACKED_RANGE = re.compile(
    r"(?P<prefix>\b(?:input|output|inout|wire|reg|logic|bit)\b"
    r"(?:\s+(?:wire|reg|logic|bit|signed|unsigned|var))*\s*)"
    r"\[\s*(?P<upper>\d+)\s*\]"
)
INDEXED_PART_SELECT = re.compile(
    r"\[\s*(?P<base>[A-Za-z_]\w*(?:\s*\*\s*\d+)?)\s*\+\s*(?P<offset>\d+)"
    r"\s*:\s*(?P=base)\s*\]"
)


def normalize_unambiguous_syntax(source: str) -> tuple[str, list[str]]:
    """Repair constructs that are invalid or self-contradictory on their own terms.

    Returns the rewritten source and a list of human-readable actions. The
    function is idempotent: a second pass over its own output changes nothing.
    """

    repaired = source
    actions: list[str] = []

    # (1) A bare ``output q`` is an implicit net; assigning it inside a
    #     procedural block is illegal. SystemVerilog needs ``output logic q``.
    for signal in _procedural_assignment_targets(repaired):
        if _has_separate_variable_declaration(repaired, signal):
            continue
        repaired, count = _declare_output_variable(repaired, signal)
        if count:
            actions.append(
                f"declared procedurally assigned output {signal} as logic"
            )

    # (2) ``reg [15] q`` is a single-value packed range; the only reading that
    #     keeps the intended width is ``[15:0]``.
    repaired, count = SINGLE_VALUE_PACKED_RANGE.subn(
        lambda match: match.group("prefix") + f"[{match.group('upper')}:0]",
        repaired,
    )
    if count:
        actions.append(f"expanded {count} single-value packed range(s) to [N:0]")

    # (3) ``v[sel*4 + 3 : sel*4]`` uses a variable base with the illegal
    #     ``[msb:lsb]`` form; ``[sel*4 +: 4]`` is the equivalent indexed select.
    def _to_indexed(match: re.Match[str]) -> str:
        return f"[{match.group('base')} +: {int(match.group('offset')) + 1}]"

    repaired, count = INDEXED_PART_SELECT.subn(_to_indexed, repaired)
    if count:
        actions.append(
            f"converted {count} variable range select(s) to indexed part-select"
        )

    return repaired, actions


def apply_deterministic_repairs(
    source: str,
    *,
    failure: dict,
    static_issues: list[dict],
    public_prompt: str | None = None,
    design_top: str = 'TopModule',
) -> DeterministicRepairResult:
    """Apply only diagnosis-backed transformations with unambiguous intent."""

    repaired = source
    transformations: list[str] = []
    public_rebuild = False
    diagnostics = _diagnostic_text(failure, static_issues)
    declaration_order_error = ('DeclarationsAtStart' in diagnostics or
        any(issue.get('code') == 'declaration_after_statement' for issue in static_issues))
    if failure.get('category') in {'compile_error', 'static_check_failed'} and declaration_order_error:
        from fpga_agent.rtl_frontend import relocate_late_declarations
        relocated = relocate_late_declarations(repaired)
        if relocated is not None and relocated != repaired:
            repaired = relocated
            transformations.append('moved diagnosed uninitialized integer declarations to their own block declaration region')
    if (public_prompt and failure.get('category') == 'functional_mismatch'
            and failure.get('rtl_repair_allowed') is True):
        from fpga_agent.design_contract import extract_design_contract
        from fpga_agent.public_binary_matrix import canonical_matrix_rtl
        from fpga_agent.public_temporal import canonical_window_rtl
        contract = extract_design_contract(public_prompt, design_top=design_top)
        canonical = (canonical_matrix_rtl(contract, public_prompt)
                     or canonical_window_rtl(contract, public_prompt))
        if canonical is not None and canonical != repaired:
            repaired = canonical
            public_rebuild = True
            transformations.append('rebuilt complete implementation from confirmed literal public behavior; requires full re-execution')

    # Loop keywords cannot name a Verilog block. In a diagnosed compile error,
    # `disable for;` unambiguously attempts to leave the current loop.
    if failure.get("category") == "compile_error" and re.search(
        r"syntax error near ['\"]?(?:for|while|repeat|foreach)|"
        r"keyword ['\"]?(?:for|while|repeat|foreach)['\"]? used in incorrect context",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        repaired, count = INVALID_LOOP_DISABLE.subn("break;", repaired)
        if count:
            transformations.append(
                f"replaced {count} invalid loop-keyword disable statement(s) with break"
            )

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

    return DeterministicRepairResult(
        source=repaired.rstrip() + "\n",
        transformations=tuple(transformations),
        public_rebuild=public_rebuild,
    )
