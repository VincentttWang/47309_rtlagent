from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fpga_agent.trace import record
from fpga_agent.rtl_frontend import analyze_interface
from fpga_agent.literal_checks import (
    case_coverage_findings,
    declared_signal_widths,
    literal_width_findings,
    reset_port_findings,
)


PORT_KEYWORD_BLACKLIST = {
    "input", "output", "inout", "wire", "reg", "logic", "parameter", "parameters",
    "internal", "implementation", "module", "endmodule", "function", "task",
    "begin", "end", "always", "assign", "case", "if", "else", "note", "notes",
    "interface",
}

PORT_SECTION_PATTERN = re.compile(
    r"(?P<dir>Input|Output|Inout)\s+ports?\s*:\s*(?P<body>.*?)(?=\n\s*(?:Input\b|Output\b|Inout\b|Internal\b|Implementation\b|Parameters?\b|State\b|Notes?\b|Module\b|Function\b|Signals?\b|\d+\.|\*|#+|$))",
    re.IGNORECASE | re.DOTALL,
)

PORT_BULLET = re.compile(
    r"^[ \t]*-[ \t]*(?P<dir>input|output|inout)[ \t]+"
    r"(?:(?:wire|reg|logic|signed|unsigned)[ \t]+)*"
    r"(?:\[(?P<rng1>[^\]]+)\][ \t]*)?"
    r"(?P<name>[A-Za-z_]\w*)"
    r"(?:[ \t]*\[(?P<rng2>[^\]]+)\])?"
    r"[ \t]*,?"
    r"(?:[ \t]*\([ \t]*(?P<bits>\d+)[ \t]+bits?[ \t]*\))?",
    flags=re.IGNORECASE | re.MULTILINE,
)
PROMPT_TOP_MODULE_HEADER = re.compile(
    r"\bmodule\s+(?:TopModule|[A-Za-z_]\w*)\b\s*(?:#\s*\(.*?\)\s*)?"
    r"\((?P<header>.*?)\)\s*;",
    flags=re.IGNORECASE | re.DOTALL,
)
BUG_FIX_REQUEST = re.compile(
    r"\b(?:buggy|incorrect|broken)\s+(?:implementation|module|circuit|code)\b|"
    r"\b(?:implementation|module|circuit|code)\s+(?:has|contains)\s+"
    r"(?:a\s+)?(?:bug|error)\b|"
    r"\bfix(?:es|ed|ing)?\s+(?:the|this|a)\s+(?:bug|error)\b",
    flags=re.IGNORECASE,
)
MODULE_DECLARATION = re.compile(r"\bmodule\s+([A-Za-z_]\w*)\b")
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", flags=re.DOTALL)


def literal_width_issues(source: str) -> list["CheckIssue"]:
    """Lexical check: a sized literal must fit in its declared width."""

    return [CheckIssue(**finding) for finding in literal_width_findings(source)]


def case_coverage_issues(source: str, widths: dict[str, int]) -> list["CheckIssue"]:
    """A ``case`` without ``default`` should reach every selector value."""

    return [CheckIssue(**finding) for finding in case_coverage_findings(source, widths)]


def reset_port_issues(source: str) -> list["CheckIssue"]:
    """A declared reset input must be used by the logic it resets."""

    return [CheckIssue(**finding) for finding in reset_port_findings(source)]
ASSIGNMENT_OPERATOR = r"(?:<=|(?<![+\-*/%&|^])=(?!=)|[+\-*/%&|^]=)"
NONIDENTITY_VECTOR_MAPPING_REQUEST = re.compile(
    r"\b(?:reverse(?:d|s|ing)?\s+(?:the\s+)?(?:bits?|bytes?)|"
    r"bit\s+(?:order(?:ing)?\s+)?reversal|"
    r"reorder(?:ed|ing)?\s+(?:the\s+)?(?:bits?|bytes?|vector)|"
    r"(?:bit|byte)\s+permut\w*|transpose|byte\s+swap|"
    r"swap\s+(?:the\s+)?bytes?)\b",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class PortContract:
    direction: str
    name: str
    width: int = 1
    packed_range: str | None = None
    signed: bool | None = None
    width_known: bool = True

    @property
    def canonical_indexing(self) -> bool:
        if not self.width_known:
            return False
        return self.packed_range is None or re.sub(r"\s+", "", self.packed_range) == f"[{self.width - 1}:0]"


@dataclass(frozen=True)
class CheckIssue:
    severity: str
    code: str
    message: str


@dataclass
class StaticCheckResult:
    design_top: str
    expected_ports: list[PortContract] = field(default_factory=list)
    declared_modules: list[str] = field(default_factory=list)
    candidate_ports: list[str] = field(default_factory=list)
    issues: list[CheckIssue] = field(default_factory=list)
    frontend: dict = field(default_factory=dict)
    specification_conflicts: list[dict] = field(default_factory=list)
    state_relation_audit: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["passed"] = self.passed
        return data

    def write_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def prompt_port_shape_is_authoritative(prompt: str) -> bool:
    """Whether the prompt presents a specification rather than faulty example RTL."""

    if PORT_BULLET.search(prompt):
        return True
    return not bool(
        PROMPT_TOP_MODULE_HEADER.search(prompt) and BUG_FIX_REQUEST.search(prompt)
    )


def public_interface_evidence(prompt: str) -> dict:
    """Resolve only declarations already present in the public prompt.

    A width-only bullet does not erase a compatible explicit packed range.
    Conflicting declarations are reported, never silently given precedence.
    Faulty example implementations are not treated as replacement interfaces.
    """
    ports: list[PortContract] = []
    for match in PORT_BULLET.finditer(prompt):
        name = match.group("name")
        if name.lower() in PORT_KEYWORD_BLACKLIST:
            continue
        direction = match.group("dir").lower()
        rng = match.group("rng1") or match.group("rng2")
        bits = match.group("bits")
        width = int(bits) if bits else 1
        width_known = bool(bits)
        packed_range = None
        if rng:
            rng = rng.strip()
            num_m = re.match(r"(\d+)\s*:\s*0", rng)
            if num_m:
                width = int(num_m.group(1)) + 1
                width_known = True
            else:
                width_known = False
            packed_range = f"[{rng}]"
        ports.append(
            PortContract(
                direction=direction,
                name=name,
                width=width,
                packed_range=packed_range,
                width_known=width_known,
            )
        )
    if not ports:
        for sec in PORT_SECTION_PATTERN.finditer(prompt):
            direction = sec.group("dir").lower()
            body = sec.group("body")
            for line in body.splitlines():
                line = line.strip()
                if not line or line.startswith("//"):
                    continue
                m = re.match(
                    r"^(?:-\s*)?(?:(?:input|output|inout|wire|reg|logic)\s+)?(?:\[([^\]]+)\]\s*)?([A-Za-z_]\w*)(?:\s*\[([^\]]+)\])?\s*:(.*)$",
                    line,
                    re.IGNORECASE,
                )
                if m:
                    rng = m.group(1) or m.group(3)
                    name = m.group(2)
                    desc = m.group(4)
                    if name.lower() in PORT_KEYWORD_BLACKLIST:
                        continue
                    width = 1
                    width_known = False
                    packed_range = None
                    if rng:
                        rng = rng.strip()
                        num_m = re.match(r"(\d+)\s*:\s*0", rng)
                        if num_m:
                            width = int(num_m.group(1)) + 1
                            width_known = True
                        else:
                            width = 1
                            width_known = False
                        packed_range = f"[{rng}]"
                    else:
                        wm = re.search(
                            r"\b(?:data\s+)?width\s+of\s+(\d+)\s+bits?\b|\b(\d+)\s*-?\s*bits?\b",
                            desc,
                            re.IGNORECASE,
                        )
                        if wm:
                            bits_str = wm.group(1) or wm.group(2)
                            w = int(bits_str)
                            if w > 1:
                                width = w
                                width_known = True
                                packed_range = f"[{w-1}:0]"
                            elif w == 1:
                                width = 1
                                width_known = True
                        else:
                            width = 1
                            width_known = True
                    ports.append(
                        PortContract(
                            direction=direction,
                            name=name,
                            width=width,
                            packed_range=packed_range,
                            width_known=width_known,
                        )
                    )
    if ports and BUG_FIX_REQUEST.search(prompt):
        return dict(ports=ports, source='public_bullets', conflicts=[])
    headers = []
    for header in PROMPT_TOP_MODULE_HEADER.finditer(prompt):
        facts = analyze_interface(header.group(0) + "\nendmodule")
        if facts['status'] == 'parsed':
            row = [PortContract(**p) for p in facts['ports']]
        else:
            signedness = _header_signedness(header.group('header'))
            row = [PortContract(direction=d, name=n, width=w or 1, packed_range=r,
                    signed=signedness.get(n), width_known=w is not None)
                   for n, (d, w, r) in _header_port_contracts(header.group('header')).items() if d]
        if row:
            headers.append(row)
    conflicts = []
    chosen = headers[0] if headers else ports
    def signature(rows):
        return {p.name:(p.direction,p.width,p.packed_range,p.signed,p.width_known) for p in rows}
    if any(signature(row) != signature(chosen) for row in headers[1:]):
        conflicts.append(dict(kind='public_interface_header_conflict',
            message='Multiple public module headers disagree; no replacement API is authorized.'))
    if ports and headers:
        by_name = {p.name:p for p in chosen}
        if any(not p.width_known for p in chosen):
            conflicts.append(dict(kind='public_interface_header_conflict',
                message='Public module header contains unresolved widths; width bullets cannot establish its indices.'))
        if (set(by_name) != {p.name for p in ports} or any(
                p.name not in by_name or p.direction != by_name[p.name].direction
                or (by_name[p.name].width_known and p.width != by_name[p.name].width) for p in ports)):
            conflicts.append(dict(kind='public_interface_header_conflict',
                message='Public port bullets and module declaration disagree in names, directions or widths.'))
    if conflicts:
        chosen = ports or chosen
    return dict(ports=chosen, source='public_module_header' if headers and not conflicts else 'public_bullets',
                conflicts=conflicts)


def extract_port_contract(prompt: str) -> list[PortContract]:
    return public_interface_evidence(prompt)['ports']


def _header_signedness(header: str) -> dict[str, bool]:
    result = {}
    current = False
    for item in header.split(","):
        if re.search(r"\b(input|output|inout)\b", item):
            current = bool(re.search(r"\bsigned\b", item))
        for name in _header_port_contracts(item):
            result[name] = current
    return result


def _top_module_header(source: str, design_top: str) -> str | None:
    pattern = re.compile(
        rf"\bmodule\s+{re.escape(design_top)}\b\s*(?:#\s*\(.*?\)\s*)?"
        r"\((.*?)\)\s*;",
        flags=re.DOTALL,
    )
    match = pattern.search(source)
    return match.group(1) if match else None


def _header_port_names(header: str) -> list[str]:
    names: list[str] = []
    for item in header.split(","):
        without_ranges = re.sub(r"\[[^\]]+\]", " ", item)
        identifiers = re.findall(r"[A-Za-z_]\w*", without_ranges)
        identifiers = [
            name
            for name in identifiers
            if name.lower()
            not in {
                "input",
                "output",
                "inout",
                "wire",
                "reg",
                "logic",
                "signed",
                "unsigned",
                "var",
            }
        ]
        if identifiers:
            names.append(identifiers[-1])
    return names


def _header_port_contracts(
    header: str,
) -> dict[str, tuple[str | None, int | None, str | None]]:
    """Extract simple ANSI port direction/width declarations for early checks."""

    contracts: dict[str, tuple[str | None, int | None, str | None]] = {}
    current_direction: str | None = None
    current_width: int | None = 1
    current_range: str | None = None
    ignored = {
        "input",
        "output",
        "inout",
        "wire",
        "reg",
        "logic",
        "signed",
        "unsigned",
        "var",
    }
    for item in header.split(","):
        direction_match = re.search(r"\b(input|output|inout)\b", item, re.IGNORECASE)
        if direction_match:
            current_direction = direction_match.group(1).lower()
            current_width = 1
            current_range = None
        range_match = re.search(r"\[([^\]]+)\]", item)
        if range_match:
            current_range = range_match.group(0)
            bounds = re.fullmatch(
                r"\s*(-?\d+)\s*:\s*(-?\d+)\s*", range_match.group(1)
            )
            current_width = (
                abs(int(bounds.group(1)) - int(bounds.group(2))) + 1
                if bounds
                else None
            )
        identifiers = [
            name
            for name in re.findall(r"[A-Za-z_]\w*", re.sub(r"\[[^\]]+\]", " ", item))
            if name.lower() not in ignored
        ]
        if identifiers:
            contracts[identifiers[-1]] = (
                current_direction,
                current_width,
                current_range,
            )
    return contracts


def _format_indices(indices: set[int]) -> str:
    if not indices:
        return ""
    ordered = sorted(indices)
    groups: list[tuple[int, int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
            continue
        groups.append((start, previous))
        start = previous = value
    groups.append((start, previous))
    return ", ".join(
        str(start) if start == end else f"{start}:{end}" for start, end in groups
    )


def _assignment_names(source: str) -> set[str]:
    names = {
        match.group("name")
        for match in re.finditer(
            r"(?:\bassign\s+)?\b(?P<name>[A-Za-z_]\w*)"
            r"(?:\s*\[[^\]]+\])?\s*(?:<=|(?<![+\-*/%&|^])=(?!=)|[+\-*/%&|^]=)",
            source,
        )
    }

    # Assignments can drive several signals through a concatenation, for
    # example ``assign {cout, sum} = a + b``.  Extract every identifier from
    # continuous and procedural concatenation left-hand sides as a driver.
    ignored = {"assign", "wire", "reg", "logic", "signed", "unsigned"}
    for match in re.finditer(
        r"\bassign\b(?P<lhs>.*?)(?<![+\-*/%&|^])=(?!=)",
        source,
        flags=re.DOTALL,
    ):
        lhs = match.group("lhs")
        if ";" in lhs:
            continue
        names.update(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_]\w*\b", lhs)
            if identifier.lower() not in ignored
        )
    for match in re.finditer(
        r"(?P<lhs>\{[^;{}]+\})\s*(?:<=|(?<![+\-*/%&|^])=(?!=))",
        source,
        flags=re.DOTALL,
    ):
        names.update(re.findall(r"\b[A-Za-z_]\w*\b", match.group("lhs")))
    return names


def _lhs_targets(lhs: str) -> list[tuple[str, str]]:
    """Return base names and normalized selects from an assignment left side."""

    ignored = {"assign", "wire", "reg", "logic", "signed", "unsigned"}
    targets: list[tuple[str, str]] = []
    for match in re.finditer(
        r"\b(?P<name>[A-Za-z_]\w*)\b(?P<select>(?:\s*\[[^\]]+\])*)",
        lhs,
    ):
        name = match.group("name")
        if name.lower() in ignored:
            continue
        selection = re.sub(r"\s+", "", match.group("select"))
        targets.append((name, selection))
    return targets


def _continuous_assignments(source: str) -> list[tuple[int, int, str]]:
    assignments: list[tuple[int, int, str]] = []
    pattern = re.compile(
        r"\bassign\b\s*(?P<lhs>.*?)(?<![+\-*/%&|^])=(?!=).*?;",
        flags=re.DOTALL,
    )
    for match in pattern.finditer(source):
        lhs = match.group("lhs")
        if ";" not in lhs:
            assignments.append((match.start(), match.end(), lhs))
    return assignments


def _mask_spans(source: str, spans: list[tuple[int, int]]) -> str:
    characters = list(source)
    for start, end in spans:
        characters[start:end] = " " * (end - start)
    return "".join(characters)


def _module_scopes(source: str) -> list[tuple[str, str]]:
    """Keep identically named signals in separate module namespaces."""

    scopes = [
        (match.group("name"), match.group(0))
        for match in re.finditer(
            r"\bmodule\s+(?P<name>[A-Za-z_]\w*)\b.*?\bendmodule\b",
            source,
            flags=re.DOTALL,
        )
    ]
    return scopes or [("", source)]


def _check_driver_conflicts(source: str, result: StaticCheckResult) -> None:
    continuous = _continuous_assignments(source)
    continuous_targets: list[tuple[str, str]] = []
    for _start, _end, lhs in continuous:
        continuous_targets.extend(_lhs_targets(lhs))

    # Exact repeated targets are always suspicious.  Distinct constant slices
    # such as out[0] and out[1] remain legal and are intentionally separate.
    target_counts: dict[tuple[str, str], int] = {}
    for target in continuous_targets:
        target_counts[target] = target_counts.get(target, 0) + 1
    for (name, selection), count in sorted(target_counts.items()):
        if count <= 1:
            continue
        result.issues.append(
            CheckIssue(
                "error",
                "multiple_continuous_drivers",
                f"Signal {name}{selection} has {count} continuous assignment drivers.",
            )
        )

    # A signal driven by both ``assign`` and a procedural assignment violates
    # the single-driver rule.  Mask continuous statements before searching for
    # procedural assignments so the same statement is not counted twice.
    masked = _mask_spans(source, [(start, end) for start, end, _ in continuous])
    for name in sorted({name for name, _selection in continuous_targets}):
        if re.search(
            rf"\b{re.escape(name)}\b(?:\s*\[[^\]]+\])?\s*{ASSIGNMENT_OPERATOR}",
            masked,
        ):
            result.issues.append(
                CheckIssue(
                    "error",
                    "mixed_assignment_drivers",
                    f"Signal {name!r} is driven by both a continuous assign and a procedural assignment.",
                )
            )

    # A whole signal assigned inside a repeated generate-for is expanded into
    # multiple concurrent drivers.  Per-instance locals and indexed elements
    # (for example lane[i]) are not flagged.
    for generate in re.finditer(
        r"\bgenerate\b(?P<body>.*?)\bendgenerate\b", source, flags=re.DOTALL
    ):
        body = generate.group("body")
        loop = re.search(
            r"\bfor\s*\(\s*(?:(?:int|integer|genvar)\s+)?"
            r"(?P<var>[A-Za-z_]\w*)\s*=\s*(?P<start>\d+)\s*;\s*"
            r"(?P=var)\s*(?P<op><|<=)\s*(?P<end>\d+)",
            body,
            flags=re.IGNORECASE,
        )
        if not loop:
            continue
        start = int(loop.group("start"))
        stop = int(loop.group("end")) + (1 if loop.group("op") == "<=" else 0)
        if stop - start <= 1:
            continue
        local_names = {
            match.group("name")
            for match in re.finditer(
                r"\b(?:logic|wire|reg|bit)\b\s*(?:\[[^\]]+\]\s*)?"
                r"(?P<name>[A-Za-z_]\w*)\b",
                body,
            )
        }
        body_continuous = _continuous_assignments(body)
        body_targets: list[tuple[str, str]] = []
        for _start, _end, lhs in body_continuous:
            body_targets.extend(_lhs_targets(lhs))
        body_without_assign = _mask_spans(
            body, [(start, end) for start, end, _ in body_continuous]
        )
        body_targets.extend(
            (match.group("name"), match.group("select") or "")
            for match in re.finditer(
                rf"\b(?P<name>[A-Za-z_]\w*)\b"
                rf"(?P<select>\s*\[[^\]]+\])?\s*{ASSIGNMENT_OPERATOR}",
                body_without_assign,
            )
        )
        for name, selection in sorted(set(body_targets)):
            if name == loop.group("var") or name in local_names or selection.strip():
                continue
            result.issues.append(
                CheckIssue(
                    "error",
                    "generate_repeated_driver",
                    f"Generate loop repeatedly drives whole signal {name!r}; each iteration becomes a concurrent driver.",
                )
            )


def _procedural_block_records(source: str) -> list[tuple[str, str]]:
    """Return ``(header, body)`` pairs for simple always-family blocks."""

    blocks: list[tuple[str, str]] = []
    starter = re.compile(
        r"\b(?:always_(?:comb|latch)\b|"
        r"always_ff\b(?:\s*@\s*\([^)]*\))?|"
        r"always\s*@\s*\([^)]*\))",
        re.IGNORECASE,
    )
    for match in starter.finditer(source):
        cursor = match.end()
        while cursor < len(source) and source[cursor].isspace():
            cursor += 1
        begin_match = re.match(r"begin\b", source[cursor:], re.IGNORECASE)
        if not begin_match:
            semicolon = source.find(";", cursor)
            if semicolon >= 0:
                blocks.append((match.group(0), source[cursor : semicolon + 1]))
            continue
        body_start = cursor + begin_match.end()
        depth = 1
        body_end = len(source)
        for token in re.finditer(
            r"\b(?:begin|end)\b", source[body_start:], re.IGNORECASE
        ):
            if token.group(0).lower() == "begin":
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    body_end = body_start + token.start()
                    break
        blocks.append((match.group(0), source[body_start:body_end]))
    return blocks


def _procedural_blocks(source: str) -> list[str]:
    """Return bodies of simple always-family procedural blocks."""

    return [body for _header, body in _procedural_block_records(source)]


def _procedural_targets(block: str) -> set[tuple[str, str]]:
    # Block-local temporaries and loop indices are separate objects even when two
    # procedural blocks reuse the same spelling (for example ``for (int i=...)``).
    # They must not be mistaken for a shared register with multiple drivers.
    local_names = {
        match.group("name")
        for match in re.finditer(
            r"\b(?:int|integer|logic|reg|bit)\b\s*"
            r"(?:signed\s+|unsigned\s+)?(?:\[[^\]]+\]\s*)?"
            r"(?P<name>[A-Za-z_]\w*)",
            block,
            re.IGNORECASE,
        )
    }
    targets: set[tuple[str, str]] = set()
    for match in re.finditer(
        rf"(?P<lhs>(?:\{{[^;{{}}]+\}}|[A-Za-z_]\w*(?:\s*\[[^\]]+\])*))"
        rf"\s*{ASSIGNMENT_OPERATOR}",
        block,
        re.DOTALL,
    ):
        targets.update(
            target
            for target in _lhs_targets(match.group("lhs"))
            if target[0] not in local_names
        )
    return targets


def _check_multiple_procedural_drivers(
    source: str, result: StaticCheckResult
) -> None:
    assignments: dict[str, list[tuple[int, str]]] = {}
    for block_index, block in enumerate(_procedural_blocks(source)):
        for name, selection in _procedural_targets(block):
            assignments.setdefault(name, []).append((block_index, selection))
    for name, drivers in sorted(assignments.items()):
        block_ids = {block_index for block_index, _selection in drivers}
        if len(block_ids) <= 1:
            continue
        selections = [selection for _block_index, selection in drivers]
        overlaps = "" in selections or len(set(selections)) < len(selections)
        if not overlaps:
            continue
        result.issues.append(
            CheckIssue(
                "error",
                "multiple_procedural_drivers",
                f"Signal {name!r} is assigned in more than one procedural block; keep one owner for each register/output.",
            )
        )


def _check_procedural_output_storage(
    source: str,
    header: str | None,
    result: StaticCheckResult,
) -> None:
    """Reject implicit-net ANSI outputs written by procedural blocks."""

    if header is None:
        return
    procedural_names = {
        name
        for block in _procedural_blocks(source)
        for name, _selection in _procedural_targets(block)
    }
    current_direction: str | None = None
    current_variable = False
    for item in header.split(","):
        direction = re.search(r"\b(input|output|inout)\b", item, re.IGNORECASE)
        if direction:
            current_direction = direction.group(1).lower()
            current_variable = bool(
                re.search(
                    r"\b(?:var|reg|logic|bit|integer|int)\b",
                    item,
                    re.IGNORECASE,
                )
            )
        if current_direction != "output":
            continue
        names = [
            name
            for name in re.findall(
                r"[A-Za-z_]\w*", re.sub(r"\[[^\]]+\]", " ", item)
            )
            if name.lower()
            not in {
                "output",
                "wire",
                "reg",
                "logic",
                "bit",
                "integer",
                "int",
                "signed",
                "unsigned",
                "var",
            }
        ]
        if not names:
            continue
        name = names[-1]
        if name in procedural_names and not current_variable:
            result.issues.append(
                CheckIssue(
                    "error",
                    "procedural_net_output",
                    f"Procedural assignment to a non-register {name} is not permitted; declare the ANSI output as logic/reg/var.",
                )
            )


_NARRATIVE_CONTROL_PATTERN = re.compile(
    r"\b(?:finite\s+state|state\s+machine|fsm|protocol|controller|"
    r"current\s+state|next\s+state|transition|resume|remember|history)\b",
    re.IGNORECASE,
)
_CLOCK_OR_RESET_PORT = re.compile(
    r"(?:^|_)(?:clk|clock|reset|rst|areset|resetn|rstn)(?:_|$)",
    re.IGNORECASE,
)


def _check_unused_behavioral_inputs(
    source: str,
    prompt: str,
    design_top: str,
    expected_ports: list[PortContract],
    result: StaticCheckResult,
) -> None:
    """Reject omitted control inputs for narrative stateful designs.

    Combinational truth tables may legitimately simplify away an input, so the
    check is restricted to prompts that explicitly describe state/control
    behavior.  Only the public interface and candidate body are inspected.
    """

    if not _NARRATIVE_CONTROL_PATTERN.search(prompt):
        return
    module = re.search(
        rf"\bmodule\s+{re.escape(design_top)}\b\s*(?:#\s*\(.*?\)\s*)?"
        r"\(.*?\)\s*;",
        source,
        re.IGNORECASE | re.DOTALL,
    )
    body = source[module.end() :] if module else source
    for port in expected_ports:
        if port.direction != "input" or _CLOCK_OR_RESET_PORT.search(port.name):
            continue
        if re.search(rf"\b{re.escape(port.name)}\b", body):
            continue
        if re.search(
            rf"\b{re.escape(port.name)}\b[\s\S]{{0,40}}"
            r"\b(?:unused|not used|ignore(?:d)? in all states|reserved)\b",
            prompt,
            re.IGNORECASE,
        ):
            continue
        result.issues.append(
            CheckIssue(
                "warning",
                "unused_behavioral_input",
                f"Input {port.name!r} is never referenced in the RTL body. Narrative classification alone does not prove it affects behavior; check the complete public relation before proposing a repair.",
            )
        )


def _check_incomplete_procedural_statements(
    source: str, result: StaticCheckResult
) -> None:
    """Catch a standalone identifier left by an incomplete model emission."""

    reported: set[str] = set()
    for block in _procedural_blocks(source):
        for line in block.splitlines():
            statement = line.strip()
            if not re.fullmatch(r"[A-Za-z_]\w*", statement):
                continue
            if statement.lower() in {
                "begin",
                "end",
                "endcase",
                "else",
                "default",
            }:
                continue
            if statement in reported:
                continue
            reported.add(statement)
            result.issues.append(
                CheckIssue(
                    "error",
                    "incomplete_procedural_statement",
                    f"Standalone identifier {statement!r} is not a complete procedural statement; a model response may have dropped an operator or assignment.",
                )
            )


def _leading_reset_branch(body: str, reset_names: tuple[str, ...]) -> str | None:
    first_if = re.search(r"\bif\s*\((?P<condition>[^)]*)\)\s*begin\b", body, re.I)
    if not first_if or not any(
        re.search(rf"\b{re.escape(name)}\b", first_if.group("condition"))
        for name in reset_names
    ):
        return None
    branch_start = first_if.end()
    depth = 1
    for token in re.finditer(r"\b(?:begin|end)\b", body[branch_start:], re.I):
        if token.group(0).lower() == "begin":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return body[branch_start : branch_start + token.start()]
    return None


def _check_unreset_sequential_outputs(
    source: str,
    expected_ports: list[PortContract],
    result: StaticCheckResult,
) -> None:
    """Require deterministic reset values for outputs owned by a reset block."""

    reset_names = tuple(
        port.name
        for port in expected_ports
        if port.direction == "input" and _CLOCK_OR_RESET_PORT.search(port.name)
        and re.search(r"(?:reset|rst)", port.name, re.I)
    )
    output_names = {
        port.name for port in expected_ports if port.direction == "output"
    }
    if not reset_names or not output_names:
        return
    reported: set[str] = set()
    for header, body in _procedural_block_records(source):
        if not re.search(r"\b(?:pos|neg)edge\b", header, re.I):
            continue
        reset_branch = _leading_reset_branch(body, reset_names)
        if reset_branch is None:
            continue
        assigned = {name for name, _selection in _procedural_targets(body)}
        reset_assigned = {
            name for name, _selection in _procedural_targets(reset_branch)
        }
        for name in sorted((assigned & output_names) - reset_assigned - reported):
            reported.add(name)
            result.issues.append(
                CheckIssue(
                    "error",
                    "sequential_output_not_reset",
                    f"Sequential output {name!r} is assigned in a resettable clocked block but has no value in that block's reset branch.",
                )
            )


def _check_explicit_async_reset(source: str, prompt: str, result: StaticCheckResult) -> None:
    # Local import avoids the design-contract -> port-parser import cycle.
    from fpga_agent.design_contract import extract_design_contract

    contract = extract_design_contract(prompt, design_top=result.design_top)
    if contract.reset_style != "asynchronous" or len(contract.reset_ports) != 1:
        return
    reset = contract.reset_ports[0]
    # Limit findings to recognizable blocks that directly use the sole public
    # reset. Do not demand reset on unrelated datapath/history registers or
    # diagnose hierarchy, derived clocks or indirect reset implementations.
    for header, body in _procedural_block_records(source):
        if not any(re.search(rf"\b(?:pos|neg)edge\s+{re.escape(clock)}\b", header)
                   for clock in contract.clock_ports):
            continue
        if not (
            re.search(rf"\bif\s*\([^)]*\b{re.escape(reset)}\b", body)
            or re.search(rf"\b{re.escape(reset)}\b\s*\?", body)
        ):
            continue
        event = re.search(rf"\b(posedge|negedge)\s+{re.escape(reset)}\b", header)
        expected = {"active_high": "posedge", "active_low": "negedge"}.get(contract.reset_polarity)
        if event is None or (expected and event.group(1) != expected):
            result.issues.append(CheckIssue(
                "error", "explicit_async_reset_event_mismatch",
                f"Public specification requires asynchronous reset {reset!r}, but a clocked "
                f"block using it lacks the required {expected or 'reset edge'} event. "
                "Implement the public reset timing rather than a clock-only synchronous reset.",
            ))


def _check_loop_index_bounds(
    source: str,
    result: StaticCheckResult,
    declared_contracts: dict[str, tuple[str | None, int | None, str | None]],
) -> None:
    loop_pattern = re.compile(
        r"\bfor\s*\(\s*(?:(?:int|integer|genvar)\s+)?"
        r"(?P<var>[A-Za-z_]\w*)\s*=\s*(?P<start>\d+)\s*;\s*"
        r"(?P=var)\s*(?P<op><|<=)\s*(?P<end>\d+)",
        flags=re.IGNORECASE,
    )
    for loop in loop_pattern.finditer(source):
        start = int(loop.group("start"))
        stop = int(loop.group("end")) + (1 if loop.group("op") == "<=" else 0)
        if stop <= start or stop - start > 4096:
            continue
        variable = loop.group("var")
        indices = set(range(start, stop))
        for name, (_direction, _width, range_text) in declared_contracts.items():
            if not range_text or not re.search(
                rf"\b{re.escape(name)}\s*\[\s*{re.escape(variable)}\s*\]",
                source[loop.end() :],
            ):
                continue
            bounds = re.fullmatch(r"\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]", range_text)
            if not bounds:
                continue
            left, right = int(bounds.group(1)), int(bounds.group(2))
            allowed = set(range(min(left, right), max(left, right) + 1))
            outside = indices - allowed
            if outside:
                result.issues.append(
                    CheckIssue(
                        "error",
                        "loop_index_out_of_range",
                        f"Loop variable {variable!r} can index {name}[{_format_indices(outside)}] outside declared range {range_text}.",
                    )
                )


def _check_procedural_structure(source: str, result: StaticCheckResult) -> None:
    for loop in re.finditer(r"\bfor\s*\((?P<header>[^()]*)\)", source):
        semicolons = loop.group("header").count(";")
        if semicolons != 2:
            result.issues.append(
                CheckIssue(
                    "error",
                    "invalid_for_header",
                    f"A procedural for-loop header must contain two separators, but {semicolons} were found.",
                )
            )

    # SystemVerilog block declarations must precede executable statements in
    # their block.  Keep this deliberately conservative: inspect only the
    # leading, unnested portion of an explicit procedural begin/end block.
    always_pattern = re.compile(
        r"\b(?:always_comb|always_ff|always_latch|always\s*@\s*\([^)]*\))\s*begin\b"
        r"(?P<body>.*?)\bend\b",
        flags=re.DOTALL,
    )
    declaration_pattern = re.compile(
        r"\b(?:logic|reg|wire|bit|integer|int)\b[^;]*;",
        flags=re.DOTALL,
    )
    for block in always_pattern.finditer(source):
        body = block.group("body")
        for declaration in declaration_pattern.finditer(body):
            prefix = body[: declaration.start()]
            last_for = prefix.rfind("for")
            if last_for >= 0:
                for_prefix = prefix[last_for:]
                if for_prefix.count("(") > for_prefix.count(")"):
                    # Declaring a loop variable in the initialization clause is
                    # legal even after earlier procedural statements.
                    continue
            # A nested begin starts a NEW declaration scope. Previously any
            # nested block disabled this check, hiding declarations after an
            # assignment inside the first reset/conditional branch.
            prefix = re.split(r"\bbegin\b(?:\s*:\s*[A-Za-z_]\w*)?", prefix)[-1]
            preceding = [statement.strip() for statement in prefix.split(";") if statement.strip()]
            if preceding and any(
                not re.match(
                    r"^(?:logic|reg|wire|bit|integer|int)\b", statement
                )
                for statement in preceding
            ):
                result.issues.append(
                    CheckIssue(
                        "error",
                        "declaration_after_statement",
                        "A procedural block declares a local variable after an executable statement; move declarations to the start of the block.",
                    )
                )
                break


def _check_ansi_port_redeclarations(
    source: str,
    result: StaticCheckResult,
    design_top: str,
    declared_contracts: dict[str, tuple[str | None, int | None, str | None]],
) -> None:
    """Reject Verilog-style body redeclarations after an ANSI port header."""

    module = re.search(
        rf"\bmodule\s+{re.escape(design_top)}\b\s*(?:#\s*\(.*?\)\s*)?"
        r"\((?P<header>.*?)\)\s*;(?P<body>.*?)\bendmodule\b",
        source,
        flags=re.DOTALL,
    )
    if not module:
        return
    body = module.group("body")

    # A declaration may initialize an internal signal from a public port, for
    # example ``wire in3 = in[3];``.  Searching the whole statement for the port
    # name mistakes that RHS reference for a second declaration.  Parse only the
    # declarator side of each comma-separated net/variable declaration instead.
    declared_in_body: set[str] = set()
    declaration_pattern = re.compile(
        r"(?ms)^\s*(?:wire|reg|logic|bit)\b(?P<declarators>.*?);"
    )
    for declaration in declaration_pattern.finditer(body):
        text = declaration.group("declarators")
        parts: list[str] = []
        start = 0
        nesting = 0
        for index, character in enumerate(text):
            if character in "([{":
                nesting += 1
            elif character in ")]}":
                nesting = max(0, nesting - 1)
            elif character == "," and nesting == 0:
                parts.append(text[start:index])
                start = index + 1
        parts.append(text[start:])

        for part in parts:
            declarator = part.split("=", 1)[0]
            declarator = re.sub(r"\[[^\]]*\]", " ", declarator)
            identifiers = re.findall(r"[A-Za-z_]\w*", declarator)
            identifiers = [
                identifier
                for identifier in identifiers
                if identifier.lower()
                not in {"wire", "reg", "logic", "bit", "signed", "unsigned"}
            ]
            if identifiers:
                declared_in_body.add(identifiers[-1])

    for name, (direction, _width, _range_text) in declared_contracts.items():
        if direction is None:
            continue
        if name in declared_in_body:
            result.issues.append(
                CheckIssue(
                    "error",
                    "ansi_port_redeclaration",
                    f"ANSI port {name!r} is redeclared in the module body; keep one declaration in the port header.",
                )
            )


def _check_required_nonidentity_mapping(
    source: str,
    prompt: str,
    result: StaticCheckResult,
    expected_ports: list[PortContract],
) -> None:
    """Catch an identity implementation when the public task requests reordering."""

    if not NONIDENTITY_VECTOR_MAPPING_REQUEST.search(prompt):
        return
    inputs = [port for port in expected_ports if port.direction == "input"]
    outputs = [port for port in expected_ports if port.direction == "output"]
    if not inputs or not outputs:
        return
    input_port = inputs[0]
    output_port = outputs[0]
    if input_port.width != output_port.width or input_port.width <= 1:
        return

    identity = bool(
        re.search(
            rf"\bassign\s+{re.escape(output_port.name)}\s*=\s*"
            rf"{re.escape(input_port.name)}\s*;",
            source,
        )
        or re.search(
            rf"\b{re.escape(output_port.name)}\s*\[\s*([A-Za-z_]\w*)\s*\]"
            rf"\s*(?:=|<=)\s*{re.escape(input_port.name)}\s*\[\s*\1\s*\]",
            source,
        )
    )
    assignment = re.search(
        rf"\bassign\s+{re.escape(output_port.name)}\s*=\s*\{{(?P<body>.*?)\}}\s*;",
        source,
        flags=re.DOTALL,
    )
    if assignment:
        indices = [
            int(index)
            for index in re.findall(
                rf"\b{re.escape(input_port.name)}\s*\[\s*(\d+)\s*\]",
                assignment.group("body"),
            )
        ]
        identity = identity or indices == list(
            range(input_port.width - 1, -1, -1)
        )
    if identity:
        result.issues.append(
            CheckIssue(
                "warning",
                "semantic_identity_for_required_permutation",
                "A wording heuristic suggests a non-identity mapping, while the detected "
                "candidate mapping is identity. Confirm the actual public source/destination "
                "relation and an executable distinguishing input; this hint alone is not a defect.",
            )
        )


def _infer_loop_indices(source: str, position: int, variable: str) -> set[int] | None:
    loop_pattern = re.compile(
        rf"\bfor\s*\(\s*(?:(?:int|integer|genvar)\s+)?{re.escape(variable)}\s*=\s*(\d+)\s*;"
        rf"\s*{re.escape(variable)}\s*(<|<=)\s*(\d+)",
        re.IGNORECASE,
    )
    candidates = [match for match in loop_pattern.finditer(source, 0, position)]
    if not candidates:
        return None
    match = candidates[-1]
    start = int(match.group(1))
    end = int(match.group(3)) + (1 if match.group(2) == "<=" else 0)
    if end < start or end - start > 4096:
        return None
    return set(range(start, end))


def _check_array_dataflow(source: str, result: StaticCheckResult) -> None:
    declaration_pattern = re.compile(
        r"\b(?:logic|wire|reg)\b\s*(?:signed\s+|unsigned\s+)?"
        r"(?:\[[^\]]+\]\s*)?(?P<name>[A-Za-z_]\w*)\s*"
        r"\[\s*(?P<left>\d+)\s*:\s*(?P<right>\d+)\s*\]\s*;"
    )
    for declaration in declaration_pattern.finditer(source):
        name = declaration.group("name")
        left = int(declaration.group("left"))
        right = int(declaration.group("right"))
        declared = set(range(min(left, right), max(left, right) + 1))
        if len(declared) > 4096:
            continue
        reference_pattern = re.compile(rf"\b{re.escape(name)}\s*\[\s*([^\]]+)\s*\]")
        driven: set[int] = set()
        constant_reads: set[int] = set()
        dynamic_read = False
        unknown_dynamic_drive = False
        for reference in reference_pattern.finditer(source):
            if declaration.start() <= reference.start() < declaration.end():
                continue
            index_text = reference.group(1).strip()
            tail = source[reference.end() : reference.end() + 8]
            is_assignment = bool(
                re.match(r"\s*(?:<=|(?<![+\-*/%&|^])=(?!=)|[+\-*/%&|^]=)", tail)
            )
            if is_assignment:
                if re.fullmatch(r"\d+", index_text):
                    driven.add(int(index_text))
                elif re.fullmatch(r"[A-Za-z_]\w*", index_text):
                    inferred = _infer_loop_indices(source, reference.start(), index_text)
                    if inferred is None:
                        unknown_dynamic_drive = True
                    else:
                        driven.update(inferred)
                else:
                    unknown_dynamic_drive = True
            elif re.fullmatch(r"\d+", index_text):
                constant_reads.add(int(index_text))
            else:
                dynamic_read = True

        if not unknown_dynamic_drive:
            undriven_reads = {index for index in constant_reads if index not in driven}
            for index in sorted(undriven_reads):
                result.issues.append(
                    CheckIssue(
                        "error",
                        "undriven_array_element",
                        f"Array element {name}[{index}] is read but has no detected driver.",
                    )
                )
        if driven and not dynamic_read:
            dead = (driven & declared) - constant_reads
            if dead:
                result.issues.append(
                    CheckIssue(
                        "warning",
                        "dead_array_elements",
                        f"Array element(s) {name}[{_format_indices(dead)}] are assigned but no path to a read was detected.",
                    )
                )


def _check_scalar_dataflow(
    source: str,
    result: StaticCheckResult,
    expected_ports: list[PortContract],
) -> None:
    assigned = _assignment_names(source)
    for port in expected_ports:
        if port.direction != "output" or port.name in assigned:
            continue
        connected_to_instance = bool(
            re.search(
                rf"\.\s*[A-Za-z_]\w*\s*\(\s*{re.escape(port.name)}\s*\)",
                source,
            )
        )
        primitive_drive = bool(
            re.search(
                rf"\b(?:and|or|xor|xnor|nand|nor|not|buf)\s*\(\s*{re.escape(port.name)}\b",
                source,
                re.IGNORECASE,
            )
        )
        if not connected_to_instance and not primitive_drive:
            result.issues.append(
                CheckIssue(
                    "error",
                    "undriven_output",
                    f"Output {port.name!r} has no detected assignment or structural driver.",
                )
            )

    scalar_declaration = re.compile(
        r"\b(?:logic|wire|reg)\b\s*(?:signed\s+|unsigned\s+)?"
        r"(?:\[[^\]]+\]\s*)?(?P<name>[A-Za-z_]\w*)\s*;"
    )
    port_names = {port.name for port in expected_ports}
    for declaration in scalar_declaration.finditer(source):
        name = declaration.group("name")
        if name in port_names or name in assigned:
            continue
        occurrences = list(re.finditer(rf"\b{re.escape(name)}\b", source))
        if len(occurrences) > 1:
            result.issues.append(
                CheckIssue(
                    "warning",
                    "possibly_undriven_signal",
                    f"Signal {name!r} is referenced but no direct assignment was detected.",
                )
            )


def _check_semantic_ir_conformance(
    source: str,
    semantic_ir: dict | None,
    result: StaticCheckResult,
) -> None:
    """Check only low-risk source properties promised by validated semantic IR.

    State names are intentionally not matched to implementation identifiers:
    enum encodings and local names are implementation choices.  The check is
    limited to public-port use and an explicit zero-latency output ownership
    promise, which can be established without a reference implementation.
    """

    if not semantic_ir:
        return
    input_items = semantic_ir.get("inputs")
    if isinstance(input_items, list):
        for item in input_items:
            if not isinstance(item, dict) or item.get("role") not in {
                "event",
                "control",
                "qualifier",
            }:
                continue
            signal = item.get("signal")
            if not isinstance(signal, str):
                continue
            header_match = re.search(r"\bmodule\b[\s\S]*?\)\s*;", source)
            body = source[header_match.end() :] if header_match else source
            if not re.search(rf"\b{re.escape(signal)}\b", body):
                result.issues.append(
                    CheckIssue(
                        "error",
                        "semantic_ir_control_input_unused",
                        f"Validated semantic control input {signal!r} is absent from the RTL behavior.",
                    )
                )

    output_items = semantic_ir.get("outputs")
    if not isinstance(output_items, list):
        return
    continuous_targets = {
        name
        for _start, _end, lhs in _continuous_assignments(source)
        for name, _selection in _lhs_targets(lhs)
    }
    combinational_targets: set[str] = set()
    sequential_targets: set[str] = set()
    for header, body in _procedural_block_records(source):
        targets = {name for name, _selection in _procedural_targets(body)}
        if re.search(r"always_comb|@\s*\(\s*\*\s*\)|@\s*\*", header, re.I):
            combinational_targets.update(targets)
        elif re.search(r"always_ff|\b(?:pos|neg)edge\b", header, re.I):
            sequential_targets.update(targets)
    for item in output_items:
        if not isinstance(item, dict):
            continue
        signal = item.get("signal")
        kind = item.get("kind")
        latency = item.get("latency_cycles")
        if (
            not isinstance(signal, str)
            or kind not in {"state_decode", "combinational"}
            or latency != 0
        ):
            continue
        if signal in sequential_targets and signal not in (
            continuous_targets | combinational_targets
        ):
            result.issues.append(
                CheckIssue(
                    "error",
                    "semantic_ir_output_latency_mismatch",
                    f"Output {signal!r} is promised as zero-latency {kind} logic by the validated semantic IR, but it is assigned only in clocked logic.",
                )
            )


def _check_local_nba_dependencies(source: str, result: StaticCheckResult) -> None:
    """Diagnose branch-local compute temporaries, not legitimate pipeline regs."""
    for header, body in _procedural_block_records(source):
        if not re.search(r"\b(?:posedge|negedge)\b", header):
            continue
        for declaration in re.finditer(r"\b(?:reg|logic|bit)\s+(?:signed\s+)?(?:\[[^]]+\]\s*)?([A-Za-z_]\w*)\s*;", body):
            # Only a variable introduced inside a nested branch. Module-level
            # and outer-block pipeline storage is intentionally not rejected.
            depth = sum(1 if t[0] == "begin" else -1
                        for t in re.finditer(r"\bbegin\b|\bend\b", body[:declaration.start()]))
            if depth <= 0:
                continue
            name = declaration[1]
            scope_end = len(body)
            nesting = depth
            for token in re.finditer(r"\bbegin\b|\bend\b", body[declaration.end():]):
                nesting += 1 if token[0] == "begin" else -1
                if nesting < depth:
                    scope_end = declaration.end() + token.start()
                    break
            assignments = list(re.finditer(r"\b([A-Za-z_]\w*)\s*(?:\[[^]]+\]\s*)?(<=|=(?!=))\s*([^;]+);", body[declaration.end():scope_end]))
            writes = [a for a in assignments if a[1] == name and a[2] == "<="]
            if not writes:
                continue
            reads = [a for a in assignments if a.start() > writes[0].start()
                     and re.search(rf"\b{re.escape(name)}\b", a[3])]
            if reads:
                result.issues.append(CheckIssue(
                    "error", "branch_local_nonblocking_read_before_commit",
                    f"Branch-local variable {name!r} is scheduled with <= and then read by "
                    f"assignment to {reads[0][1]!r} in the same clock activation. The read uses its "
                    "old value, not the scheduled result. Compute temporary values with blocking "
                    "assignments before one register commit, or explicitly implement and initialize "
                    "intentional pipeline storage outside the branch. Do not replace all register <= assignments."
                ))


SKID_REGISTER = re.compile(r"\bskid_(?:data|valid|full|busy)\b")
NON_SKID_BACKPRESSURE = re.compile(
    r"\b(?:m_ready|m_valid|main_valid|main_ready|out_ready|dout_valid)\b")


def skid_buffer_ready_issues(source: str, prompt: str) -> list["CheckIssue"]:
    """A skid buffer must accept input whenever its skid register is free.

    The input-side ready of a skid buffer may only depend on whether the skid
    register is occupied. Gating it with downstream readiness or main-stage
    occupancy drops a beat once both stages are full -- the failure mode observed
    on a verified CVDP task (2 of 21 samples wrong). Only fires when the
    candidate really implements a skid register, so unrelated designs are untouched.
    """
    if not SKID_REGISTER.search(source):
        return []
    issues: list[CheckIssue] = []
    for match in re.finditer(r"\bassign\s+([A-Za-z_]\w*)\s*=\s*([^;]+);", source):
        name, expression = match.group(1), match.group(2)
        if not re.search(r"(?:^|_)(?:s_)?ready$", name, re.IGNORECASE):
            continue
        if re.search(r"skid_", expression):
            continue
        if NON_SKID_BACKPRESSURE.search(expression):
            issues.append(CheckIssue(
                "error", "skid_ready_gated_by_downstream",
                f"{name} is gated by downstream/main-stage signals "
                f"(`{expression.strip()}`). A skid buffer must accept whenever its "
                f"skid register is free: use `assign {name} = !skid_valid;` "
                "(or the skid-full equivalent)."))
    return issues


def port_usage_issues(source: str) -> list["CheckIssue"]:
    """Only fires on inputs that never appear in the body.

    高精度优先：只查"输入端口名在模块体内一次都没出现"这一种情况。
    输出悬空、generate 内使用、宏拼接等一律不判，避免误报。
    """
    header = re.search(r"module\s+(\w+)\s*(?:#\s*\([^;]*?\)\s*)?\((.*?)\)\s*;", source, re.S)
    if not header:
        return []
    body = source[header.end():]
    body = re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S)
    if not body.strip():
        return []
    issues = []
    for decl in re.split(r",(?![^\[]*\])", header.group(2)):
        m = re.search(r"\binput\b\s*(?:wire|logic|reg)?\s*(?:\[[^\]]*\]\s*)?([A-Za-z_]\w*)", decl)
        if not m:
            continue
        name = m.group(1)
        if not re.search(r"\b%s\b" % re.escape(name), body):
            issues.append(CheckIssue(
                "warning", "input_port_unused",
                f"input `{name}` is declared but never used in the module body; "
                "either the design ignores it (possible latch/behavior error) or "
                "the port list is wrong."))
    return issues


def check_candidate(
    source: str,
    prompt: str,
    design_top: str,
    *,
    semantic_ir: dict | None = None,
    check_reset_contract: bool = False,
    accepted_plan: dict | None = None,
    public_interface_conflicts: list[dict] | None = None,
) -> StaticCheckResult:
    clean_source = COMMENT.sub("", source)
    expected_ports = extract_port_contract(prompt)
    # In a repair task the embedded module is explicitly the *faulty* object.
    # Its port names are still useful for catching accidental renames, but its
    # directions and widths cannot be treated as authoritative: the interface
    # itself may be the bug (as in a scalar output on a vector mux).
    embedded_buggy_contract = bool(
        expected_ports and not prompt_port_shape_is_authoritative(prompt)
    )
    modules = MODULE_DECLARATION.findall(clean_source)
    result = StaticCheckResult(
        design_top=design_top,
        expected_ports=expected_ports,
        declared_modules=modules,
    )
    result.frontend = analyze_interface(source, design_top)
    # Native diagnostics retain their source location and severity. Slang and
    # AMD need not accept identical constructs: even native errors are advisory
    # here, then AMD compile/elaboration establishes repair authority. In
    # particular legal SV OOB reads (X-valued) are not proof of a spec violation.
    for diagnostic in result.frontend.get('diagnostics', [])[:32]:
        result.issues.append(CheckIssue('warning', 'frontend_diagnostic',
            f"pyslang {diagnostic['code']} (native "
            f"{'error' if diagnostic['error'] else 'warning'}; AMD confirmation required): "
            + diagnostic.get('message', diagnostic['code'])))
    from fpga_agent.spec_conflicts import interface_conflicts
    result.specification_conflicts = interface_conflicts(
        {'interface_conflicts': public_interface_conflicts or []}, prompt, expected_ports)
    from fpga_agent.generation import rtl_completeness_issues
    result.issues.extend(CheckIssue('error','incomplete_implementation',message)
                         for message in rtl_completeness_issues(source,design_top))
    # Check constant enum encodings only. Unsupported constant expressions are
    # left to Vivado; no state meanings or transitions are generated here.
    for enum in re.finditer(r'\benum\s+(?:(?:logic|bit|reg)\s+)?\[\s*(\d+)\s*:\s*(\d+)\s*\]\s*\{([^{}]+)\}',clean_source,re.S):
        width=abs(int(enum[1])-int(enum[2]))+1
        seen={};next_value=0
        for item in enum[3].split(','):
            entry=re.fullmatch(r"\s*([A-Za-z_]\w*)(?:\s*=\s*(\d+|\d+'[sS]?[bBoOdDhH][0-9a-fA-F_]+))?\s*",item)
            if not entry:break
            literal=entry[2]
            try:
                if literal and "'" in literal:
                    size,digits=literal.split("'");digits=digits.lstrip('sS')
                    number=int(digits[1:].replace('_',''),{'b':2,'o':8,'d':10,'h':16}[digits[0].lower()])
                    if number>=2**int(size):
                        result.issues.append(CheckIssue('error','enum_encoding_overflow',f'Enum {entry[1]} value {literal} is truncated by its literal width.'))
                else:number=int(literal) if literal else next_value
            except ValueError:break
            if number>=2**width:
                result.issues.append(CheckIssue('error','enum_encoding_overflow',f'Enum {entry[1]} value {number} does not fit its {width}-bit type.'))
            if number in seen:
                result.issues.append(CheckIssue('error','enum_duplicate_encoding',f'Enum {entry[1]} repeats encoding {number} already used by {seen[number]}.'))
            seen[number]=entry[1];next_value=number+1
    result.issues.extend(literal_width_issues(clean_source))
    result.issues.extend(reset_port_issues(clean_source))
    result.issues.extend(skid_buffer_ready_issues(clean_source, prompt))
    result.issues.extend(port_usage_issues(clean_source))
    case_widths = result.frontend.get("signal_widths") if result.frontend.get("status") == "parsed" else None
    result.issues.extend(
        case_coverage_issues(clean_source, case_widths or declared_signal_widths(clean_source))
    )
    # A replication is a complete concatenation item. A following comma
    # requires an enclosing concatenation, not a sibling inside its braces.
    # Narrow literal-count recognition avoids guessing arbitrary expressions.
    syntax_source = re.sub(r'"(?:\\.|[^"\\])*"', '""', clean_source)
    for match in re.finditer(r"\{\s*\d+\s*\{[^{}]*\}\s*,", syntax_source):
        result.issues.append(CheckIssue(
            "error", "mixed_replication_concatenation",
            "Malformed replication/concatenation at line "
            + str(syntax_source.count("\n", 0, match.start()) + 1)
            + ": a replication item needs its own outer braces before the sibling comma. "
            "Syntax example: {{N{fill}}, payload}, not {N{fill}, payload}. "
            "Derive N, fill and payload width/direction from the public specification; "
            "this diagnostic does not prescribe their values.",
        ))
    if not source.strip():
        result.issues.append(CheckIssue("error", "empty", "Candidate RTL is empty."))
        record("check_candidate", rc=1, issue_codes=["empty"])
        return result
    if "```" in source:
        result.issues.append(
            CheckIssue("error", "markdown_fence", "Candidate still contains a Markdown fence.")
        )
    top_count = sum(name == design_top for name in modules)
    if top_count == 0:
        result.issues.append(
            CheckIssue("error", "missing_top", f"Missing module {design_top}.")
        )
    elif top_count > 1:
        result.issues.append(
            CheckIssue("error", "duplicate_top", f"Module {design_top} is declared more than once.")
        )
    forbidden = sorted({name for name in modules if name in {"tb", "RefModule"}})
    if forbidden:
        result.issues.append(
            CheckIssue(
                "error",
                "forbidden_evaluator_module",
                "Candidate declares evaluator-only module(s): " + ", ".join(forbidden),
            )
        )

    header = _top_module_header(clean_source, design_top)
    declared_contracts: dict[str, tuple[str | None, int | None, str | None]] = {}
    if header is not None:
        native_ports = (result.frontend["ports"] if result.frontend["status"] == "parsed" else None)
        result.candidate_ports = ([p["name"] for p in native_ports] if native_ports is not None
                                  else _header_port_names(header))
        candidate_signedness = ({p["name"]: p["signed"] for p in native_ports}
                                if native_ports is not None else _header_signedness(header))
        if expected_ports:
            expected_names = {port.name for port in expected_ports}
            actual_names = set(result.candidate_ports)
            for name in sorted(expected_names - actual_names):
                result.issues.append(
                    CheckIssue("error", "missing_port", f"Expected port {name!r} is missing.")
                )
            for name in sorted(actual_names - expected_names):
                result.issues.append(
                    CheckIssue("error", "extra_port", f"Unexpected port {name!r} is declared.")
                )
            declared_contracts = ({p["name"]: (p["direction"], p["width"], p["packed_range"])
                                   for p in native_ports} if native_ports is not None
                                  else _header_port_contracts(header))
            # Generic unverified-interface state protects only actual direction
            # disagreements; it must not disable ordinary checking elsewhere.
            result.specification_conflicts = [c for c in result.specification_conflicts
                if c.get('kind') != 'public_interface_unverified'
                or (c['port'] in declared_contracts
                    and declared_contracts[c['port']][0] != c['declared_direction'])]
            for expected in expected_ports:
                if (PORT_BULLET.search(prompt) and expected.width > 1
                        and re.search(rf"\b{re.escape(expected.name)}\s*\[", header)):
                    result.issues.append(CheckIssue(
                        "error", "unpacked_port_for_bit_vector",
                        f"Port {expected.name!r} is specified as a {expected.width}-bit "
                        "vector but declares an unpacked dimension after its name. "
                        "Preserve the public bit-vector interface with a packed range before the name.",
                    ))
                declared = declared_contracts.get(expected.name)
                if declared is None:
                    continue
                direction, width, range_text = declared
                if (
                    not embedded_buggy_contract
                    and direction is not None
                    and direction != expected.direction
                ):
                    disputed = any(c['port'] == expected.name for c in result.specification_conflicts)
                    result.issues.append(
                        CheckIssue(
                            "warning" if disputed else "error",
                            "port_direction_mismatch",
                            (f"Port {expected.name!r}: candidate direction {direction} differs from "
                             f"declared {expected.direction}, but the public interface is unresolved. "
                             "Do not delete behavior or infer permission to rewrite this API."
                             if disputed else f"Port {expected.name!r} must be {expected.direction}, not {direction}."),
                        )
                    )
                if range_text is not None and ":" not in range_text:
                    result.issues.append(
                        CheckIssue(
                            "error",
                            "invalid_port_range",
                            f"Port {expected.name!r} uses invalid packed range {range_text}; "
                            f"the public contract requires {expected.width} bit(s).",
                        )
                    )
                elif (
                    not embedded_buggy_contract
                    and expected.width_known
                    and width is not None
                    and width != expected.width
                ):
                    result.issues.append(
                        CheckIssue(
                            "error",
                            "port_width_mismatch",
                            f"Port {expected.name!r} is {width} bit(s), but the public "
                            f"contract requires {expected.width}.",
                        )
                    )
                if not embedded_buggy_contract and expected.packed_range:
                    expected_bounds = re.fullmatch(r"\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]", expected.packed_range)
                    actual_bounds = re.fullmatch(r"\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]", range_text or "")
                    if expected_bounds and actual_bounds and tuple(map(int, expected_bounds.groups())) != tuple(map(int, actual_bounds.groups())):
                        result.issues.append(CheckIssue("error", "port_index_range_mismatch",
                            f"Port {expected.name!r} must preserve public indices {expected.packed_range}, not {range_text}; equal width does not preserve bit indices."))
                    elif not expected.width_known:
                        result.issues.append(CheckIssue("warning", "port_range_unresolved",
                            f"Port {expected.name!r} has public range {expected.packed_range}; width and equivalence are unresolved, not assumed scalar."))
                if (not embedded_buggy_contract and expected.signed is not None
                        and expected.name in candidate_signedness
                        and candidate_signedness[expected.name] != expected.signed):
                    result.issues.append(CheckIssue("error", "port_signedness_mismatch",
                        f"Port {expected.name!r} must preserve public signedness ({expected.signed})."))
        else:
            result.issues.append(
                CheckIssue(
                    "warning",
                    "contract_unparsed",
                    "No public bullet-form or embedded ANSI port contract was parsed; Vivado remains authoritative.",
                )
            )

    if re.search(r"\b(?:force|release)\b", clean_source):
        result.issues.append(
            CheckIssue("warning", "nonsynth_force", "force/release is not synthesizable.")
        )
    if re.search(r"(?m)(?:^|[;])\s*#\s*(?:\d+|\()", clean_source):
        result.issues.append(
            CheckIssue("warning", "delay_control", "Delay control may be ignored by synthesis.")
        )
    if re.search(r"\binitial\b", clean_source):
        result.issues.append(
            CheckIssue("warning", "initial_block", "Initial blocks need synthesis review.")
        )
    if re.search(
        r"always\s*@\s*\(\s*\*\s*\)\s*begin\s*"
        r"[A-Za-z_]\w*\s*(?:=|<=)\s*(?:\d+\s*'\s*[bdhoBDHO]\s*[0-9a-fA-F_xXzZ]+|\d+)\s*;\s*end",
        clean_source,
        flags=re.DOTALL,
    ):
        result.issues.append(
            CheckIssue(
                "warning",
                "constant_only_event_block",
                "A constant-only always @(*) block can have an empty sensitivity set and never execute in simulation.",
            )
        )
    for match in re.finditer(
        r"\balways\s+begin\b(?P<body>.*?)\bend\b",
        clean_source,
        flags=re.DOTALL,
    ):
        body = match.group("body")
        if not re.search(r"@|#|\bwait\b", body):
            result.issues.append(
                CheckIssue(
                    "error",
                    "zero_delay_always_loop",
                    "An always-begin loop has no event, delay, or wait control and can lock simulation at time zero.",
                )
            )
            break
    _check_array_dataflow(clean_source, result)
    _check_scalar_dataflow(clean_source, result, expected_ports)
    for _module_name, module_source in _module_scopes(clean_source):
        _check_driver_conflicts(module_source, result)
        _check_multiple_procedural_drivers(module_source, result)
    top_source = next(
        (module_source for module_name, module_source in _module_scopes(clean_source)
         if module_name == design_top),
        clean_source,
    )
    _check_procedural_output_storage(top_source, header, result)
    _check_unused_behavioral_inputs(
        clean_source, prompt, design_top, expected_ports, result
    )
    _check_incomplete_procedural_statements(clean_source, result)
    _check_unreset_sequential_outputs(clean_source, expected_ports, result)
    if check_reset_contract:
        _check_explicit_async_reset(top_source, prompt, result)
        _check_local_nba_dependencies(top_source, result)
    _check_loop_index_bounds(clean_source, result, declared_contracts)
    _check_procedural_structure(clean_source, result)
    _check_ansi_port_redeclarations(
        clean_source, result, design_top, declared_contracts
    )
    if all(p.canonical_indexing for p in expected_ports):
        _check_required_nonidentity_mapping(clean_source, prompt, result, expected_ports)
    _check_semantic_ir_conformance(clean_source, semantic_ir, result)
    if accepted_plan:
        # Reuse the conservative ownership check; no equation interpretation or
        # internal register-name matching is needed for an output timing promise.
        outputs = accepted_plan.get("outputs", [])
        if isinstance(outputs, list):
            _check_semantic_ir_conformance(clean_source, {"outputs": [
                {"signal": row.get("name"), "kind": "combinational", "latency_cycles": 0}
                for row in outputs if isinstance(row, dict)
                and row.get("timing") == "combinational"
            ]}, result)
    if result.passed and not result.specification_conflicts:
        from fpga_agent.design_contract import extract_design_contract
        from fpga_agent.public_state_logic import audit_literal_next_state
        result.state_relation_audit = audit_literal_next_state(
            source, extract_design_contract(prompt, design_top=design_top), prompt)
        if result.state_relation_audit.get('status') == 'conflict':
            result.issues.append(CheckIssue('error', 'public_next_state_conflict',
                                           result.state_relation_audit['message']))
    # Labelled port templates ("Input ports:" / "Output ports:") are the only
    # interface statement some specifications make. When the dashed-list
    # contract produced nothing, hold the candidate to that template: a module
    # that drops a declared port cannot elaborate against any harness.
    if not result.expected_ports:
        from fpga_agent.spec_interface import interface_mismatches
        for message in interface_mismatches(prompt, source):
            result.issues.append(
                CheckIssue("error", "declared_interface_mismatch", message)
            )
    record(
        "check_candidate",
        rc=0 if result.passed else 1,
        issue_codes=[issue.code for issue in result.issues],
    )
    return result
