"""候选 RTL 的确定性静态检查（零 token，移植自队友实现 YH_Wang）。

检查项（error/warning 两级）：空产物 / Markdown 围栏 / 顶层模块缺失或重复 /
禁用的评测器模块名 / 端口契约与题面不符 / 多驱动冲突 / 过程块结构 /
ANSI 端口重声明 / 数据流一致性 / 循环边界等 11 类。
接入点：写码步落盘之后、Vivado/iverilog 校验之前——这类错误不必等
编译失败才发现，提前拦截可以同时省墙钟与修复 token。

来源：examples/YH_Wang/src/fpga_agent/rtl_checks.py（Apache-2.0，队友实现），
评审材料按 PROVENANCE 惯例注明。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path


PORT_BULLET = re.compile(
    r"^[ \t]*-[ \t]*(input|output|inout)[ \t]+([A-Za-z_]\w*)[ \t]*,?"
    r"(?:[ \t]*\([ \t]*(\d+)[ \t]+bits?[ \t]*\))?",
    flags=re.IGNORECASE | re.MULTILINE,
)
PROMPT_TOP_MODULE_HEADER = re.compile(
    r"\bmodule\s+TopModule\b\s*(?:#\s*\(.*?\)\s*)?"
    r"\((?P<header>.*?)\)\s*;",
    flags=re.IGNORECASE | re.DOTALL,
)
MODULE_DECLARATION = re.compile(r"\bmodule\s+([A-Za-z_]\w*)\b")
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", flags=re.DOTALL)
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


def extract_port_contract(prompt: str) -> list[PortContract]:
    ports: list[PortContract] = []
    for match in PORT_BULLET.finditer(prompt):
        ports.append(
            PortContract(
                direction=match.group(1).lower(),
                name=match.group(2),
                width=int(match.group(3) or 1),
            )
        )
    if ports:
        return ports

    # Bug-fix prompts often embed the public interface in an ANSI module header
    # instead of repeating it as bullet points.  This parses only that public
    # header; it does not inspect any evaluator or reference artifact.
    embedded_header = PROMPT_TOP_MODULE_HEADER.search(prompt)
    if not embedded_header:
        return ports
    embedded_contracts = _header_port_contracts(embedded_header.group("header"))
    return [
        PortContract(direction=direction, name=name, width=width or 1)
        for name, (direction, width, _range_text) in embedded_contracts.items()
        if direction is not None
    ]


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


def _procedural_blocks(source: str) -> list[str]:
    """Return bodies of simple always-family procedural blocks."""

    blocks: list[str] = []
    starter = re.compile(
        r"\b(?:always_comb|always_ff|always_latch|always\s*@\s*\([^)]*\))",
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
                blocks.append(source[cursor : semicolon + 1])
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
        blocks.append(source[body_start:body_end])
    return blocks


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
            if re.search(r"\bbegin\b|\bend\b", prefix):
                continue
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
    for name, (direction, _width, _range_text) in declared_contracts.items():
        if direction is None:
            continue
        redeclaration = re.search(
            rf"(?m)^\s*(?:wire|reg|logic|bit)\b[^;\n]*\b{re.escape(name)}\b[^;\n]*;",
            body,
        )
        if redeclaration:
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
                "error",
                "semantic_identity_for_required_permutation",
                "The public specification requires a non-identity bit/element mapping, "
                "but the candidate preserves every detected source index. Re-derive "
                "destination-to-source endpoint mappings before coding.",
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


def check_candidate(source: str, prompt: str, design_top: str) -> StaticCheckResult:
    clean_source = COMMENT.sub("", source)
    expected_ports = extract_port_contract(prompt)
    modules = MODULE_DECLARATION.findall(clean_source)
    result = StaticCheckResult(
        design_top=design_top,
        expected_ports=expected_ports,
        declared_modules=modules,
    )
    if not source.strip():
        result.issues.append(CheckIssue("error", "empty", "Candidate RTL is empty."))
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
        result.candidate_ports = _header_port_names(header)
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
            declared_contracts = _header_port_contracts(header)
            for expected in expected_ports:
                declared = declared_contracts.get(expected.name)
                if declared is None:
                    continue
                direction, width, range_text = declared
                if direction is not None and direction != expected.direction:
                    result.issues.append(
                        CheckIssue(
                            "error",
                            "port_direction_mismatch",
                            f"Port {expected.name!r} must be {expected.direction}, not {direction}.",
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
                elif width is not None and width != expected.width:
                    result.issues.append(
                        CheckIssue(
                            "error",
                            "port_width_mismatch",
                            f"Port {expected.name!r} is {width} bit(s), but the public "
                            f"contract requires {expected.width}.",
                        )
                    )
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
    _check_driver_conflicts(clean_source, result)
    _check_multiple_procedural_drivers(clean_source, result)
    _check_procedural_output_storage(clean_source, header, result)
    _check_loop_index_bounds(clean_source, result, declared_contracts)
    _check_procedural_structure(clean_source, result)
    _check_ansi_port_redeclarations(
        clean_source, result, design_top, declared_contracts
    )
    _check_required_nonidentity_mapping(
        clean_source, prompt, result, expected_ports
    )
    return result
