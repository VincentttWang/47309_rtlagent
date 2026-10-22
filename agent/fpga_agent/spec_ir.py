"""Structured public-spec facts: the exact points where this task deviates
from the familiar member of its family.

Why this exists
---------------
The 2026-10-22 mutant benchmark showed the agent losing its whole gain on tasks
that differ from a well-known task by a single semantic flip (NOR->XNOR, reset
active-low->high, reset value 0->1, comparison inverted, next-state retargeted).
The reading often captured the new clause, yet generation and repair fell back
to the remembered design.

Prose has nowhere to mark "this sentence overrides the pattern you remember".
This module extracts those points as structured records with the literal quote
attached, so the generator sees them as constraints rather than prose, and so a
machine can check the result against them afterwards.

Authority
---------
Everything here is literal: every override carries the exact substring it came
from. Extraction never infers behaviour that is not written in the prompt.
An unrecognised prompt yields no override, which callers must read as "nothing
to enforce", never as "equivalent to the familiar task".
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

__all__ = [
    "GRADE_MODEL",
    "GRADE_PARSED",
    "GRADE_VERIFIED",
    "ExprFact",
    "FsmFact",
    "Override",
    "PortFact",
    "SpecIR",
    "TableFact",
    "TransitionFact",
    "build_spec_ir",
    "extract_overrides",
    "render",
    "render_overrides",
    "lint_against_overrides",
]

# Three grades, strongest first. The grade decides what a record may drive:
# only ``machine-verified`` may reject a design or a plan; the other two are
# hints that must be shown but cannot vote. See docs/refactor_plan_20261022.md 3.5.
GRADE_VERIFIED = "machine-verified"
GRADE_PARSED = "machine-parsed"
GRADE_MODEL = "model-extracted"

# Gate descriptions. The RTL pattern is the operator the gate implies; used only
# for an advisory lint, never to accept or reject a design.
_GATES: tuple[tuple[str, str, str], ...] = (
    ("xnor", r"\bxnor\b", r"~?\^"),
    ("nand", r"\bnand\b", r"~\s*&"),
    ("nor", r"\bnor\b", r"~\s*\|"),
    ("xor", r"(?<!x)\bxor\b", r"\^"),
    ("and", r"\band gate\b", r"&"),
    ("or gate", r"\bor gate\b", r"\|"),
    ("not", r"\bnot gate\b", r"~"),
    ("buffer", r"\bbuffer gate\b", r"="),
)

_RESET_POLARITY = re.compile(
    r"active[-\s]?(?P<level>high|low)"
    r"|(?P<signal>\w*reset\w*)\s+is\s+(?:an?\s+)?(?P<level2>high|low)\b",
    re.I,
)
_RESET_VALUE = re.compile(
    r"(?:initiali[sz]es?|reset(?:s|ting)?)\b[^.\n]{0,60}?\bto\s+(?P<value>\d|state\s+\w+)",
    re.I,
)
_COMPARE = re.compile(
    r"(?P<phrase>less than or equal|greater than or equal|less than|greater than"
    r"|when\s+the\s+current\s+\w+\s+is\s+(?:less|greater))",
    re.I,
)
_NEXT_STATE = re.compile(
    r"next[- ]?state\s+(?:becomes|is)\s+(?P<target>[^,.\n]+)"
    r"|becomes\s+the\s+(?P<complement>complement)\s+of",
    re.I,
)
_INCREMENT = re.compile(
    r"(?P<op>one\s+more\s+than|one\s+less\s+than|\+\s*1'?b?1\b|-\s*1'?b?1\b)", re.I
)
# "When <signal> is low, <output> is set to 1" - the input level that triggers
# the branch. Distinct from reset polarity, which _RESET_POLARITY covers.
_CONDITION_LEVEL = re.compile(
    r"when\s+(?P<signal>\w+)\s+is\s+(?P<level>low|high)\b", re.I
)

_SENTENCE_SPLIT = re.compile(r"(?<=[.\n])\s+")


@dataclass(frozen=True)
class Override:
    """One literal deviation point, quoted from the public prompt."""

    kind: str
    value: str
    quote: str
    # Advisory lint only: the RTL construct this override implies.
    required_rtl: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PortFact:
    """One interface signal, taken from the audited design contract."""

    name: str
    direction: str
    width: int | None = None
    grade: str = GRADE_VERIFIED
    source: str = "contract"

    def node_id(self) -> str:
        return f"port:{self.name}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class TableFact:
    """One literal table from the prompt, rows kept in prompt order.

    Row ids are what coverage labels attach to later: a table row that no
    test touches is an uncovered node, and an uncovered node may not be
    reported as ``passed``.
    """

    kind: str
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    grade: str = GRADE_VERIFIED
    source: str = "table"
    stateful: bool = False

    def row_ids(self) -> tuple[str, ...]:
        return tuple(f"table:{self.kind}:row{index}" for index in range(len(self.rows)))

    def node_id(self) -> str:
        return f"table:{self.kind}"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "columns": list(self.columns),
                "rows": [list(row) for row in self.rows], "grade": self.grade,
                "source": self.source, "stateful": self.stateful,
                "row_ids": list(self.row_ids())}


@dataclass(frozen=True)
class TransitionFact:
    """One state transition: ``from`` on ``condition`` goes to ``to``."""

    from_state: str
    condition: str
    to_state: str
    output: str | None = None
    grade: str = GRADE_VERIFIED

    def node_id(self) -> str:
        return f"fsm:{self.from_state}->{self.to_state}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class FsmFact:
    """State set plus transitions, as written in the prompt."""

    kind: str = "state_diagram"
    states: tuple[str, ...] = ()
    transitions: tuple[TransitionFact, ...] = ()
    output_style: str = "unknown"
    grade: str = GRADE_VERIFIED
    source: str = "fsm"

    def node_ids(self) -> tuple[str, ...]:
        return tuple(item.node_id() for item in self.transitions)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "states": list(self.states),
                "transitions": [item.to_dict() for item in self.transitions],
                "output_style": self.output_style, "grade": self.grade,
                "source": self.source}


@dataclass(frozen=True)
class ExprFact:
    """A derived operator constraint (operator, comparison, direction)."""

    kind: str
    expression: str
    quote: str
    grade: str = GRADE_PARSED
    source: str = "regex"

    def node_id(self) -> str:
        return f"expr:{self.kind}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SpecIR:
    overrides: tuple[Override, ...] = ()
    # Literal behavioural statements ("X is set to Y", "the control branch is
    # selected when Z is low"). Quoted verbatim so they can be re-checked.
    facts: tuple[Override, ...] = ()
    # Structured sections. Empty when the source did not pass its own gate:
    # an unverified read contributes nothing here, exactly as it contributes
    # nothing to the prompt.
    ports: tuple[PortFact, ...] = ()
    tables: tuple[TableFact, ...] = ()
    fsm: FsmFact | None = None
    exprs: tuple[ExprFact, ...] = ()
    quotes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"overrides": [item.to_dict() for item in self.overrides],
                "facts": [item.to_dict() for item in self.facts],
                "ports": [item.to_dict() for item in self.ports],
                "tables": [item.to_dict() for item in self.tables],
                "fsm": self.fsm.to_dict() if self.fsm else None,
                "exprs": [item.to_dict() for item in self.exprs],
                "quotes": dict(self.quotes)}

    def node_ids(self) -> tuple[str, ...]:
        """Every addressable fact, in a stable order (coverage attaches here)."""
        ids: list[str] = [item.node_id() for item in self.ports]
        for table in self.tables:
            ids.extend(table.row_ids())
        if self.fsm:
            ids.extend(self.fsm.node_ids())
        ids.extend(item.node_id() for item in self.exprs)
        ids.extend(f"override:{item.kind}" for item in self.overrides)
        return tuple(ids)

    def get(self, kind: str) -> Override | None:
        for item in self.overrides:
            if item.kind == kind:
                return item
        return None


_FACT_PATTERNS: tuple[tuple[str, str], ...] = (
    ("assignment", r"\b(?:is|are)\s+set\s+to\b"),
    ("control_branch", r"control\s+branch\s+is\s+selected\s+when\b"),
    ("control_branch", r"control\s+branch\s+sets\b"),
    ("selection", r"when\s+\w+\s*=\s*\d+\s*,?\s*choose\s+\w+"),
    ("selection", r"choose\s+\w+\s+when\s+\w+\s*=\s*\d+"),
    ("selection", r"\bchoose\s+\w+(?:\s*,\s*\w+)*\s+when\s+sel\b"),
    ("decode", r"decoded\s+from\s+the\s+(?:bitwise\s+)?complement\b"),
    ("condition", r"\bis\s+(?:high|low)\s+when\b|\bwhen\s+\w+\s+is\s+(?:high|low)\b"),
    ("operator", r"bitwise-(?:xor|or|and|not)\b|\bcomplement\s+of\b"),
    ("increment", r"\bone\s+(?:more|less)\s+than\b"),
)

_FACT_LIMIT = 14


def _sentences(prompt: str) -> list[str]:
    """Split into sentences, rejoining lines that continue a sentence.

    VerilogEval prompts hard-wrap mid-sentence ("... When sel=0, choose b. When
    \\nsel=1, choose a."), so a naive line split loses the second half. Table
    rows and bullet items start their own block and are never merged.
    """
    blocks: list[str] = []
    buffer = ""
    for raw in prompt.splitlines():
        line = raw.strip()
        if not line:
            if buffer:
                blocks.append(buffer)
                buffer = ""
            continue
        if re.match(r"^[|+\-\d]", line) or line.startswith(("*", "#")):
            if buffer:
                blocks.append(buffer)
                buffer = ""
            blocks.append(line)
            continue
        buffer = f"{buffer} {line}".strip() if buffer else line
        if re.search(r"[.!?]\s*$", line):
            blocks.append(buffer)
            buffer = ""
    if buffer:
        blocks.append(buffer)
    sentences: list[str] = []
    for block in blocks:
        for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z(\"'])", block):
            piece = piece.strip()
            if piece:
                sentences.append(piece)
    return sentences


def _quote(prompt: str, pattern: re.Pattern[str]) -> str | None:
    for sentence in _sentences(prompt):
        if pattern.search(sentence):
            return sentence
    return None


def extract_overrides(prompt: str) -> tuple[Override, ...]:
    """Pull literal deviation points out of a public prompt.

    Recognised families: logic gate name, reset polarity, reset/init value,
    comparison direction, next-state target, increment/decrement. Anything else
    yields nothing - by design, not by oversight.
    """
    found: list[Override] = []
    seen: set[str] = set()

    def add(kind: str, value: str, quote: str | None, required_rtl: str = "", note: str = "") -> None:
        if kind in seen or not quote:
            return
        seen.add(kind)
        found.append(Override(kind=kind, value=value, quote=quote.strip(),
                              required_rtl=required_rtl, note=note))

    lowered = prompt.lower()
    for name, word, rtl in _GATES:
        if not re.search(word, lowered):
            continue
        # Only treat it as the task's function when the prompt names a gate.
        if "gate" not in lowered and name not in ("xnor", "nand", "nor", "xor"):
            continue
        add("logic_gate", name, _quote(prompt, re.compile(word, re.I)), rtl)
        break

    polarity = _RESET_POLARITY.search(prompt)
    if polarity:
        level = (polarity.group("level") or polarity.group("level2") or "").lower()
        if level:
            add("reset_polarity", level, _quote(prompt, re.compile(r"reset\w*", re.I)),
                note=f"reset branch is taken when the reset signal is {level}")

    value = _RESET_VALUE.search(prompt)
    if value:
        add("reset_value", value.group("value").strip(),
            _quote(prompt, re.compile(re.escape(value.group("value")), re.I)))

    compare = _COMPARE.search(prompt)
    if compare:
        add("compare_direction", compare.group("phrase").strip(),
            _quote(prompt, _COMPARE))

    nxt = _NEXT_STATE.search(prompt)
    if nxt:
        target = (nxt.group("target") or nxt.group("complement") or "").strip()
        add("next_state", target, _quote(prompt, _NEXT_STATE))

    inc = _INCREMENT.search(prompt)
    if inc:
        add("increment", inc.group("op").strip(), _quote(prompt, _INCREMENT),
            r"\+")

    cond = _CONDITION_LEVEL.search(prompt)
    if cond:
        add("condition_level", f"{cond.group('signal')} is {cond.group('level').lower()}",
            _quote(prompt, _CONDITION_LEVEL),
            note="the branch is taken at this input level")

    return tuple(found)


def extract_facts(prompt: str) -> tuple[Override, ...]:
    """Literal behavioural statements, in prompt order, deduplicated.

    These are not inferred: each one is a sentence that states an assignment,
    a control branch, a selection or a condition. The point is to surface them
    as a checklist, so a familiar-family prior cannot silently replace them.
    """
    facts: list[Override] = []
    seen: set[str] = set()
    for sentence in _sentences(prompt):
        for kind, pattern in _FACT_PATTERNS:
            if not re.search(pattern, sentence, re.I):
                continue
            key = re.sub(r"\s+", " ", sentence).strip().lower()
            if key in seen:
                break
            seen.add(key)
            facts.append(Override(kind=f"fact:{kind}", value=kind, quote=sentence.strip()))
            break
        if len(facts) >= _FACT_LIMIT:
            break
    return tuple(facts)


def _table_facts(tool_context, grade: str) -> tuple[TableFact, ...]:
    """Literal rows from the audited rule reader, one record per table."""
    facts: list[TableFact] = []
    for table in getattr(tool_context, "tables", None) or ():
        kind = str(getattr(table, "kind", "") or "")
        rows = getattr(table, "rows", None) or ()
        if kind in ("", "unknown") or not rows:
            continue
        facts.append(TableFact(
            kind=kind,
            columns=tuple(str(cell) for cell in getattr(table, "columns", ()) or ()),
            rows=tuple(tuple(str(cell) for cell in row) for row in rows),
            grade=grade,
            stateful=bool(getattr(table, "stateful", False))))
    return tuple(facts)


def _fsm_fact(tool_context, grade: str) -> FsmFact | None:
    """State set and transitions, from the structure the reader derived."""
    structure = (getattr(tool_context, "artifacts", None) or {}).get("_fsm_full") or {}
    if not isinstance(structure, dict):
        return None
    transitions: list[TransitionFact] = []
    for item in structure.get("transitions") or ():
        if not isinstance(item, dict) or not item.get("from") or not item.get("to"):
            continue
        transitions.append(TransitionFact(
            from_state=str(item["from"]),
            condition=str(item.get("input") or ""),
            to_state=str(item["to"]),
            output=item.get("output"),
            grade=grade))
    if not transitions:
        return None
    return FsmFact(
        kind=str(structure.get("kind") or "state_diagram"),
        states=tuple(str(state) for state in structure.get("states") or ()),
        transitions=tuple(transitions),
        output_style=str(structure.get("output_style") or "unknown"),
        grade=grade)


def _port_facts(contract) -> tuple[PortFact, ...]:
    facts: list[PortFact] = []
    for port in getattr(contract, "ports", None) or ():
        width = getattr(port, "width", None)
        known = bool(getattr(port, "width_known", True))
        facts.append(PortFact(
            name=str(getattr(port, "name", "")),
            direction=str(getattr(port, "direction", "")),
            width=int(width) if known and isinstance(width, int) and width > 0 else None))
    return tuple(facts)


def _expr_facts(overrides: tuple[Override, ...]) -> tuple[ExprFact, ...]:
    """Operator constraints: the part of an override an expression can carry."""
    return tuple(ExprFact(kind=item.kind, expression=item.value, quote=item.quote)
                 for item in overrides if item.required_rtl)


def build_spec_ir(prompt: str, *, contract=None, tool_context=None,
                  verified: bool = False) -> SpecIR:
    """Build the IR.

    ``tool_context`` is the rule reader's context. Its tables and FSM are only
    kept when ``verified`` is true, i.e. when that read passed its own audit:
    an unverified read contributes nothing here, exactly as it contributes
    nothing to the prompt. Rejected reads must not reach generation through
    this door either.
    """
    overrides = extract_overrides(prompt)
    facts = extract_facts(prompt)
    grade = GRADE_VERIFIED if verified else GRADE_PARSED
    tables = _table_facts(tool_context, grade) if verified else ()
    fsm = _fsm_fact(tool_context, grade) if verified else None
    quotes = {item.kind: item.quote for item in overrides}
    return SpecIR(overrides=overrides, facts=facts, ports=_port_facts(contract),
                  tables=tables, fsm=fsm, exprs=_expr_facts(overrides), quotes=quotes)


_HEADER = (
    "PUBLIC OVERRIDES (literal quotes from this prompt).",
    "These state the behaviour of THIS task. Similar-looking familiar tasks",
    "differ here; implement the quotes, not the remembered design.",
)


def _override_lines(ir: SpecIR) -> list[str]:
    return [f'- {item.kind} = {item.value}: "{item.quote}"'
            + (f"  [{item.note}]" if item.note else "")
            for item in ir.overrides]


def _statement_lines(ir: SpecIR) -> list[str]:
    if not ir.facts:
        return []
    return (["", "PUBLIC STATEMENTS (literal, one per line; each must hold):"]
            + [f'- "{item.quote}"' for item in ir.facts])


def _table_lines(ir: SpecIR, max_rows: int) -> list[str]:
    if not ir.tables:
        return []
    lines = ["", "PUBLIC TABLES (verbatim rows from this prompt; each row must hold):"]
    for table in ir.tables:
        header = f"[{table.kind} | {table.grade} | {len(table.rows)} rows]"
        if table.columns:
            header += " columns: " + ", ".join(table.columns)
        lines.append(header)
        shown = table.rows[:max_rows]
        for row in shown:
            lines.append("  " + " | ".join(row))
        if len(table.rows) > len(shown):
            lines.append(f"  ... {len(table.rows) - len(shown)} more rows in spec_ir.json")
    return lines


def _fsm_lines(ir: SpecIR) -> list[str]:
    fsm = ir.fsm
    if fsm is None:
        return []
    lines = ["", f"PUBLIC STATE MACHINE (verbatim | {fsm.grade}): "
                 f"states {', '.join(fsm.states)}; output style {fsm.output_style}"]
    for item in fsm.transitions:
        line = f"  {item.from_state} -> {item.to_state}"
        if item.condition:
            line += f" when {item.condition}"
        if item.output:
            line += f"  (output {item.output})"
        lines.append(line)
    return lines


def render_overrides(ir: SpecIR) -> str:
    """Prompt section listing every literal deviation point and statement."""
    if not ir.overrides and not ir.facts:
        return ""
    lines = list(_HEADER) if ir.overrides else []
    return "\n".join(lines + _override_lines(ir) + _statement_lines(ir))


def render(ir: SpecIR, *, include_tables: bool = True,
           max_table_rows: int = 16) -> str:
    """Full IR block: overrides, literal tables, state machine, statements.

    Tables and the state machine go after the overrides because they carry the
    source rows the derived prose contract was reduced from; a minimisation
    error shows up here instead of staying hidden behind an equation.
    """
    lines = list(_HEADER) if ir.overrides else []
    lines += _override_lines(ir)
    if include_tables:
        lines += _table_lines(ir, max_table_rows)
    lines += _fsm_lines(ir)
    lines += _statement_lines(ir)
    if not lines:
        return ""
    return "\n".join(lines)


def _normalise(source: str) -> str:
    text = re.sub(r"//[^\n]*", " ", source)
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"\s+", " ", text)


def lint_against_overrides(source: str, ir: SpecIR) -> list[str]:
    """Advisory findings: does the RTL contain a construct for each override?

    Only overrides that name a concrete operator are checked; polarity, value
    and next-state overrides are quote-only, because a regex cannot tell which
    signal a branch is gated on without a full parse.
    """
    findings: list[str] = []
    text = _normalise(source)
    for item in ir.overrides:
        if not item.required_rtl:
            continue
        if not re.search(item.required_rtl, text):
            findings.append(
                f"override {item.kind}={item.value} has no matching construct "
                f"(expected /{item.required_rtl}/): {item.quote}")
    return findings
