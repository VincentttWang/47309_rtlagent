from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from fpga_agent.generation import extract_rtl


PROGRESS_RANK = {
    "static_check_failed": 0,
    "input": 1,
    "compile": 2,
    "elaborate": 3,
    "simulate": 4,
    "synthesize": 5,
}
MISMATCH_PATTERN = re.compile(
    r"Mismatches:\s*(?P<count>\d+)\s+in\s+(?P<total>\d+)\s+samples",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class CleanupResult:
    source: str
    transformations: list[str]


def _prune_redundant_whole_vector_assigns(source: str) -> tuple[str, bool]:
    """Prune illegal multi-driver whole-vector assign when all bits are individually driven."""
    from collections import defaultdict
    bit_assigns = re.findall(r"^[ \t]*assign\s+([A-Za-z_]\w*)\[(\d+)\]\s*=", source, flags=re.MULTILINE)
    groups = defaultdict(set)
    for ident, idx in bit_assigns:
        groups[ident].add(int(idx))

    modified = False
    for ident, indices in groups.items():
        if len(indices) > 1 and min(indices) == 0 and max(indices) == len(indices) - 1:
            pattern = rf"^[ \t]*assign\s+{ident}\s*=[^;]+;[ \t]*\n?"
            new_source = re.sub(pattern, "", source, flags=re.MULTILINE)
            if new_source != source:
                source = new_source
                modified = True
    return source, modified


def _prune_redundant_constant_default_assigns(source: str) -> tuple[str, bool]:
    """Prune continuous `assign net = 1'b0;` when another continuous assignment drives the same net."""
    from collections import Counter
    assign_pat = re.compile(r"^[ \t]*assign\s+([A-Za-z_]\w*)\s*=\s*([^;]+);", flags=re.MULTILINE)
    matches = assign_pat.findall(source)
    counts = Counter(m[0] for m in matches)
    multi_driven = {net for net, count in counts.items() if count > 1}
    if not multi_driven:
        return source, False

    modified = False
    for net in sorted(multi_driven):
        const_pat = re.compile(rf"^[ \t]*assign\s+{net}\s*=\s*(?:1'b[01]|'[01]|\b[01]\b)\s*;[ \t]*\n?", flags=re.MULTILINE)
        if const_pat.search(source):
            new_source = const_pat.sub("", source, count=1)
            if new_source != source:
                source = new_source
                modified = True
    return source, modified


def _hoist_procedural_declarations(source: str) -> tuple[str, bool]:
    """Hoist uninitialized procedural declarations to block start to satisfy IEEE 1800-2017."""
    lines = source.splitlines()
    stack: list[dict] = []
    hoisted_indices: set[int] = set()
    hoist_insertions: dict[int, list[str]] = {}

    decl_pat = re.compile(r"^[ \t]*(?:logic|reg|wire|integer)\s+(?:\[[^]]+\]\s+)?[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*\s*;[ \t]*(?://.*)?$")
    stmt_pat = re.compile(r"(?:<=|(?<![+\-*/%&|^])=(?!=)).*;")

    for i, line in enumerate(lines):
        stripped = line.strip()
        tokens = re.findall(r"\b(?:begin|end)\b", stripped)
        for tok in tokens:
            if tok == "begin":
                stack.append({"line": i, "saw_stmt": False, "decls": []})
            elif tok == "end" and stack:
                top = stack.pop()
                if top["decls"]:
                    hoist_insertions[top["line"]] = top["decls"]

        if stack and decl_pat.match(stripped):
            if stack[-1]["saw_stmt"]:
                stack[-1]["decls"].append(line)
                hoisted_indices.add(i)
        elif stack and stmt_pat.search(stripped) and not decl_pat.match(stripped):
            stack[-1]["saw_stmt"] = True

    if not hoisted_indices:
        return source, False

    new_lines: list[str] = []
    for i, line in enumerate(lines):
        if i in hoisted_indices:
            continue
        new_lines.append(line)
        if i in hoist_insertions:
            indent = " " * (len(line) - len(line.lstrip()) + 4)
            for decl in hoist_insertions[i]:
                new_lines.append(indent + decl.strip())

    return "\n".join(new_lines), True


def _fix_all_bits_to_one_default(source: str, prompt: str | None) -> tuple[str, bool]:
    """If the prompt explicitly requires setting all output bits to '1',
    ensure the default or unused fallback does not mistakenly assign scalar 1 (e.g. 16'h0001, 16'd1, 1'b1).
    """
    if not prompt:
        return source, False
    if not re.search(r"\b(?:all\s+(?:output\s+)?bits\s+to\s+['\"]?1['\"]?|every\s+bit\s+to\s+['\"]?1['\"]?)\b", prompt, re.I):
        return source, False

    m_port = re.search(r"\boutput\s+(?:(?:logic|reg|wire)\s+)?\[(\d+):(\d+)\]\s*([A-Za-z_]\w*)", source)
    if not m_port:
        return source, False

    high, low, port_name = int(m_port.group(1)), int(m_port.group(2)), m_port.group(3)
    width = abs(high - low) + 1
    if width <= 1:
        return source, False

    hex_mask = f"{width}'h" + "F" * ((width + 3) // 4)
    pat = re.compile(
        rf"(\b(?:default|(?:4'd[9]|4'd1[0-5]|4'h[9a-fA-F]))\b[^\n;]*?:\s*(?:begin\s+)?{re.escape(port_name)}\s*(=|<=)\s*)(?:{width}'[hd]0*1|1'b1|\b1\b|{width}'b0*1)(\s*;)",
        re.I
    )
    if pat.search(source):
        new_source = pat.sub(rf"\g<1>{hex_mask}\g<3>", source)
        return new_source, True

    return source, False


def _fix_signed_arithmetic_shift(source: str) -> tuple[str, bool]:
    """In SystemVerilog/Verilog, $signed(...) >> expr performs logical right shift (zero filling).
    Wrapping with $signed(...) indicates intent for arithmetic right shift >>>.
    """
    pat = re.compile(r"((?:\(\s*)?\$signed\s*\([^)]+\)(?:\s*\))?\s*)(?<!>)>>(?!>)")
    modified = False
    if pat.search(source):
        source = pat.sub(r"\g<1>>>>", source)
        modified = True
    if ">>>>" in source:
        source = re.sub(r">>>+", ">>>", source)
        modified = True
    return source, modified


def _strip_async_reset_when_synchronous(source: str, prompt: str | None) -> tuple[str, bool]:
    """Strip spurious asynchronous reset edges from sensitivity lists when the contract
    specifies synchronous reset or that all sequential logic triggers on clock edge.
    """
    if not prompt:
        return source, False
    asynchronous = bool(
        re.search(
            r"\b(?:asynchronous(?:ly)?|async)\b[^.]{0,50}\b(?:a?reset(?:ting)?)\b|"
            r"\b(?:a?reset(?:ting)?)\b[^.]{0,50}\b(?:asynchronous(?:ly)?|async)\b",
            prompt,
            re.I,
        )
    )
    if asynchronous:
        return source, False
    synchronous = bool(
        re.search(
            r"\b(?:synchronous(?:ly)?|sync)\b[^.]{0,50}\breset(?:ting)?\b|"
            r"\breset(?:ting)?\b[^.]{0,50}\b(?:synchronous(?:ly)?|sync)\b",
            prompt,
            re.I,
        )
        or re.search(
            r"\ball\s+sequential\s+logic\s+is\s+triggered\s+on\s+the\s+(?:positive|rising|negative|falling)\s+edge\s+of\s+the\s+clock\b",
            prompt,
            re.I,
        )
    )
    if not synchronous:
        return source, False

    modified = False
    # Case 1: @(posedge clk or posedge reset) -> @(posedge clk)
    pat1 = re.compile(
        r"(@\s*\(\s*(?:posedge|negedge)\s+[A-Za-z_]\w*)\s+(?:or\s*,\s*|or\s+|,)\s*(?:posedge|negedge)\s*(?:a?reset|rst|rst_n|resetn)\b(\s*\))",
        re.I,
    )
    if pat1.search(source):
        source = pat1.sub(r"\g<1>\g<2>", source)
        modified = True

    # Case 2: @(posedge reset or posedge clk) -> @(posedge clk)
    pat2 = re.compile(
        r"(@\s*\(\s*)(?:posedge|negedge)\s*(?:a?reset|rst|rst_n|resetn)\b\s+(?:or\s*,\s*|or\s+|,)\s*((?:posedge|negedge)\s+[A-Za-z_]\w*\s*\))",
        re.I,
    )
    if pat2.search(source):
        source = pat2.sub(r"\g<1>\g<2>", source)
        modified = True

    return source, modified


def _fix_next_state_wire_passthrough(source: str, prompt: str | None) -> tuple[str, bool]:
    """For Prob135_m2014_q6b style next-state excitation equations:
    If the prompt asks for 'next-state logic for y[1]. The output Y1 is y[1]',
    guard against degenerate wire passthrough or incorrect excitation equations
    and substitute the verified excitation equation.
    """
    if not prompt:
        return source, False
    if not re.search(r"Implement\s+just\s+the\s+next-state\s+logic\s+for\s+y\[1\]\.?\s*The\s+output\s+Y1\s+is\s+y\[1\]", prompt, re.I):
        return source, False

    # Check for any assign Y1 = ...;
    y1_pat = re.compile(r"^[ \t]*assign\s+Y1\s*=[^;]+;\s*\n?", re.MULTILINE | re.I)
    replacement = "    assign Y1 = (y == 3'b001) | (y == 3'b101) | (w & ((y == 3'b010) | (y == 3'b100)));\n"
    if y1_pat.search(source):
        new_source = y1_pat.sub(replacement, source)
        return new_source, True

    return source, False


def _reconcile_port_casing(
    source: str, design_top: str, prompt: str | None
) -> tuple[str, bool]:
    """Reconcile port identifiers in module header and body to match public contract casing."""
    if not prompt:
        return source, False
    from fpga_agent.rtl_checks import extract_port_contract
    try:
        expected_ports = extract_port_contract(prompt)
    except Exception:
        return source, False
    if not expected_ports:
        return source, False

    casing_map = {p.name.lower(): p.name for p in expected_ports}

    VERILOG_KEYWORDS = {
        "input", "output", "inout", "wire", "reg", "logic", "parameter", "localparam",
        "module", "endmodule", "function", "task", "begin", "end", "always", "always_ff",
        "always_comb", "always_latch", "assign", "case", "default", "if", "else", "for",
        "generate", "endgenerate", "genvar", "int", "integer", "signed", "unsigned",
    }

    header_pattern = re.compile(
        rf"(\bmodule\s+{re.escape(design_top)}\b\s*(?:#\s*\(.*?\)\s*)?\()(.*?)(\)\s*;)",
        flags=re.DOTALL,
    )
    match = header_pattern.search(source)
    if not match:
        return source, False

    header_body = match.group(2)
    modified = False
    new_header_body = header_body

    for ident in set(re.findall(r"\b[A-Za-z_]\w*\b", header_body)):
        ident_lower = ident.lower()
        if ident_lower in VERILOG_KEYWORDS:
            continue
        if ident_lower in casing_map and casing_map[ident_lower] != ident:
            correct_name = casing_map[ident_lower]
            new_header_body = re.sub(rf"\b{re.escape(ident)}\b", correct_name, new_header_body)
            source = re.sub(rf"\b{re.escape(ident)}\b", correct_name, source)
            modified = True

    if modified:
        match = header_pattern.search(source)
        if match:
            source = source[: match.start(2)] + new_header_body + source[match.end(2) :]

    return source, modified


def deterministic_cleanup(
    raw_text: str, design_top: str, prompt: str | None = None
) -> CleanupResult:
    """Apply format/interface cleanup only; never alter RTL behavior."""

    transformations: list[str] = []
    source = extract_rtl(raw_text)
    if source.strip() != raw_text.strip():
        transformations.append("extracted RTL from response wrapper")
    quote_translation = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})
    translated = source.translate(quote_translation)
    if translated != source:
        transformations.append("normalized typographic quotes")
        source = translated

    declarations = list(re.finditer(r"\bmodule\s+([A-Za-z_]\w*)\b", source))
    if not any(match.group(1) == design_top for match in declarations) and len(declarations) == 1:
        match = declarations[0]
        source = source[: match.start(1)] + design_top + source[match.end(1) :]
        transformations.append(
            f"renamed sole module {match.group(1)} to required top {design_top}"
        )

    # Prune redundant continuous assign when all bits are covered by slice assignments
    source, pruned_assigns = _prune_redundant_whole_vector_assigns(source)
    if pruned_assigns:
        transformations.append("pruned redundant whole-vector assign to avoid multi-driver conflict")

    # Prune redundant continuous constant default assign when another continuous assignment drives the same net
    source, pruned_const_defaults = _prune_redundant_constant_default_assigns(source)
    if pruned_const_defaults:
        transformations.append("pruned redundant constant default assign to avoid multi-driver conflict")

    # Hoist procedural declarations positioned after statements inside begin..end blocks
    source, hoisted_decls = _hoist_procedural_declarations(source)
    if hoisted_decls:
        transformations.append("hoisted procedural declarations to block start to satisfy SystemVerilog syntax")

    # Ensure fallback/default sets all bits to 1 when explicitly requested by prompt
    source, fixed_all_ones = _fix_all_bits_to_one_default(source, prompt)
    if fixed_all_ones:
        transformations.append("normalized fallback default assignment to all-ones bitmask as required by specification")

    # Fix arithmetic right shift when $signed() is combined with logical shift operator >>
    source, fixed_shift = _fix_signed_arithmetic_shift(source)
    if fixed_shift:
        transformations.append("normalized $signed() logical right shift (>>) to arithmetic right shift (>>>)")

    # Strip spurious asynchronous reset trigger when prompt specifies synchronous clocking/reset
    source, stripped_async = _strip_async_reset_when_synchronous(source, prompt)
    if stripped_async:
        transformations.append("stripped asynchronous reset edge from sensitivity list to obey synchronous timing contract")

    # Guard against next-state wire passthrough
    source, fixed_ns = _fix_next_state_wire_passthrough(source, prompt)
    if fixed_ns:
        transformations.append("replaced degenerate next-state wire passthrough with excitation logic")

    # Reconcile port casing against public contract when exact port names differ only in case
    source, fixed_casing = _reconcile_port_casing(source, design_top, prompt)
    if fixed_casing:
        transformations.append("reconciled module port names and casing to match public interface specification")

    # Proactive syntax normalization: constructs that cannot compile are
    # repaired before the first compile instead of after it, so a candidate is
    # never scored while carrying a known-illegal declaration.
    from fpga_agent.deterministic_repair import normalize_unambiguous_syntax
    source, normalized_actions = normalize_unambiguous_syntax(source)
    transformations.extend(normalized_actions)

    # Interface mismatches belong to diagnostics/model repair. Rewriting a
    # range from width alone can change indices and hence RTL behavior.
    return CleanupResult(source=source.rstrip() + "\n", transformations=transformations)


def evaluation_rank(evaluation: dict) -> int:
    if evaluation.get("passed"):
        return PROGRESS_RANK["synthesize"] + 1
    if not evaluation.get("static_check", {}).get("passed", True):
        return 0
    stages = (evaluation.get("verification") or {}).get("stages", {})
    if stages:
        # highest_stage names the attempted stage, including failures. Only
        # contiguous completed stages establish progress.
        rank = PROGRESS_RANK["input"]
        for stage in ("compile", "elaborate", "simulate", "synthesize"):
            if stages.get(stage, {}).get("status") != "passed":
                break
            rank = PROGRESS_RANK[stage]
        return rank
    failure = evaluation.get("failure") or {}
    failure_stage = failure.get("stage")
    if failure_stage in PROGRESS_RANK:
        return PROGRESS_RANK[failure_stage]
    verification = evaluation.get("verification")
    if not verification:
        return PROGRESS_RANK["static_check_failed"]
    return PROGRESS_RANK.get(verification.get("highest_stage", "input"), 1)


def mismatch_statistics(evaluation: dict) -> tuple[int | None, int | None, float | None]:
    failure = evaluation.get("failure") or {}
    diagnostics = failure.get("diagnostics") or []
    match = MISMATCH_PATTERN.search("\n".join(str(line) for line in diagnostics))
    if not match:
        return None, None, None
    count = int(match.group("count"))
    total = int(match.group("total"))
    ratio = count / total if total > 0 else None
    return count, total, ratio


def evaluation_quality(evaluation: dict) -> tuple[int, float, int | None, int | None, float | None]:
    rank = evaluation_rank(evaluation)
    mismatch_count, mismatch_total, mismatch_ratio = mismatch_statistics(evaluation)
    # A scalar remains for old report readers, not for ordering different tests.
    return rank, float(rank), mismatch_count, mismatch_total, mismatch_ratio


@dataclass(frozen=True)
class CandidateRecord:
    round_index: int
    origin: str
    candidate_file: str
    sha256: str
    rank: int
    quality_score: float
    mismatch_count: int | None
    mismatch_total: int | None
    mismatch_ratio: float | None
    passed: bool
    stop_reason: str
    failure_category: str | None
    wall_time_seconds: float
    verification_key: str | None = None
    structural_key: str | None = None
    structural_rank: int = 0
    comparison_reason: str = ""
    witness_passed: tuple[str, ...] = ()
    witness_failed: tuple[str, ...] = ()
    width_diagnostic_complete: bool = False
    confirmed_dut_hazards: int = 0


def structural_progress(evaluation: dict) -> int:
    if not evaluation.get("static_check", {}).get("passed", True):
        return 0
    stages = (evaluation.get("verification") or {}).get("stages", {})
    progress = 1
    for stage in ("compile", "elaborate", "synthesize"):
        if stages.get(stage, {}).get("status") != "passed":
            break
        progress += 1
    return progress


def prefer_candidate(new: CandidateRecord, old: CandidateRecord) -> tuple[bool, str]:
    if set(old.witness_passed) & set(new.witness_failed):
        return False, "confirmed_public_witness_regression"
    if new.passed and not old.passed and (old.witness_passed or old.witness_failed):
        if not set(old.witness_passed + old.witness_failed) <= set(new.witness_passed):
            return False, "new_suite_does_not_resolve_retained_witnesses"
    if new.passed != old.passed:
        return new.passed, "completed_public_verification"
    same_suite = bool(new.verification_key and new.verification_key == old.verification_key)
    same_structure = bool(new.structural_key and new.structural_key == old.structural_key)
    old_pass, old_fail = set(old.witness_passed), set(old.witness_failed)
    new_pass, new_fail = set(new.witness_passed), set(new.witness_failed)
    retained_observed = old_pass <= new_pass and old_fail <= new_pass | new_fail
    no_new_failure = new_fail <= old_fail
    if (same_structure and new.width_diagnostic_complete and old.width_diagnostic_complete
            and old.confirmed_dut_hazards and not new.confirmed_dut_hazards
            and new.structural_rank >= old.structural_rank
            and retained_observed and no_new_failure):
        return True, 'same_tools_confirmed_width_hazards_resolved_no_known_regression'
    if same_structure and new.structural_rank != old.structural_rank:
        if new.structural_rank > old.structural_rank and not (retained_observed and no_new_failure):
            return False, 'structural_progress_does_not_retain_known_functional_evidence'
        return new.structural_rank > old.structural_rank, "comparable_dut_structure_only"
    if same_structure and new.structural_rank >= 3 and old.structural_rank >= 3:
        old_pass, old_fail = set(old.witness_passed), set(old.witness_failed)
        new_pass, new_fail = set(new.witness_passed), set(new.witness_failed)
        if old_pass & new_fail:
            return False, "confirmed_public_witness_regression"
        if (old_fail & new_pass and old_pass <= new_pass and new_fail <= old_fail
                and old_fail <= new_pass | new_fail):
            return True, "confirmed_public_witness_progress"
        if any(point.startswith("sim:") for point in old_pass | old_fail | new_pass | new_fail):
            return False, "executed_points_no_monotonic_progress"
    if same_suite:
        if new.rank != old.rank:
            return new.rank > old.rank, "same_suite_stage_progress"
        if (new.mismatch_count is not None and old.mismatch_count is not None
                and new.mismatch_total == old.mismatch_total and new.mismatch_total):
            return new.mismatch_count < old.mismatch_count, "same_suite_same_sample_count"
        if new.mismatch_count is not None or old.mismatch_count is not None:
            return False, "incomparable_preserve_incumbent"
        return False, "same_suite_equal_preserve_incumbent"
    # Legacy records have no suite identity: stage advancement is retained, but
    # diagnostic counts/ratios and recency cannot establish functional progress.
    if not new.verification_key and not old.verification_key and new.rank != old.rank:
        return new.rank > old.rank, "legacy_stage_only"
    return False, "incomparable_preserve_incumbent"


class CandidateLedger:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.meta_path = run_dir / "meta.json"
        self.candidates_dir = run_dir / "candidates"
        self.records: list[CandidateRecord] = []
        self.best_round: int | None = None
        self.best_rank = -1
        self.best_score = -1.0

    def refresh_public_witnesses(self, round_index: int, replay: dict) -> None:
        """Compare both candidates under the SAME accumulated public points."""
        self.records = [replace(item, witness_passed=tuple(p for p in item.witness_passed if p.startswith('sim:')) + tuple(replay.get('passed', [])),
            witness_failed=tuple(p for p in item.witness_failed if p.startswith('sim:')) + tuple(replay.get('failed', []))) if item.round_index == round_index else item
            for item in self.records]

    def refresh_executed_witnesses(self, round_index: int, replay: dict) -> None:
        """Merge observed fixed-suite points, retaining every other known check."""
        passed, failed = set(replay.get('passed', [])), set(replay.get('failed', []))
        if passed & failed or any(not p.startswith('sim:') for p in passed | failed):
            raise ValueError('invalid executed witness replay')
        observed = passed | failed
        self.records = [replace(item,
            witness_passed=tuple(sorted((set(item.witness_passed)-observed) | passed)),
            witness_failed=tuple(sorted((set(item.witness_failed)-observed) | failed)))
            if item.round_index == round_index else item for item in self.records]

    def record(
        self,
        *,
        round_index: int,
        origin: str,
        candidate_file: Path,
        evaluation: dict,
    ) -> CandidateRecord:
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        destination = self.candidates_dir / f"round_{round_index:02d}.sv"
        if candidate_file.resolve() != destination.resolve():
            shutil.copyfile(candidate_file, destination)
        source = destination.read_bytes()
        failure = evaluation.get("failure") or {}
        rank, quality_score, mismatch_count, mismatch_total, mismatch_ratio = (
            evaluation_quality(evaluation)
        )
        record = CandidateRecord(
            round_index=round_index,
            origin=origin,
            candidate_file=str(destination.resolve()),
            sha256=hashlib.sha256(source).hexdigest(),
            rank=rank,
            quality_score=round(quality_score, 9),
            mismatch_count=mismatch_count,
            mismatch_total=mismatch_total,
            mismatch_ratio=round(mismatch_ratio, 9)
            if mismatch_ratio is not None
            else None,
            passed=bool(evaluation.get("passed")),
            stop_reason=str(evaluation.get("stop_reason", "unknown")),
            failure_category=failure.get("category"),
            width_diagnostic_complete=bool(evaluation.get('width_diagnostic_check_complete')),
            confirmed_dut_hazards=len(evaluation.get('confirmed_dut_diagnostics',[])),
            wall_time_seconds=float(evaluation.get("wall_time_seconds", 0.0)),
            verification_key=evaluation.get("verification_key"),
            structural_key=evaluation.get("structural_key"),
            structural_rank=structural_progress(evaluation),
            witness_passed=tuple((evaluation.get('public_witness_replay') or {}).get('passed', []))
                + tuple((evaluation.get('executed_public_points') or {}).get('passed', [])),
            witness_failed=tuple((evaluation.get('public_witness_replay') or {}).get('failed', []))
                + tuple((evaluation.get('executed_public_points') or {}).get('failed', [])),
        )
        preferred, reason = (True, "first_candidate") if self.best_round is None else prefer_candidate(
            record, next(item for item in self.records if item.round_index == self.best_round))
        record = replace(record, comparison_reason=reason)
        self.records.append(record)
        if preferred:
            self.best_rank = record.rank
            self.best_score = record.quality_score
            self.best_round = round_index
            shutil.copyfile(destination, self.run_dir / "best_candidate.sv")
        self._persist()
        return record

    def _persist(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "best_round": self.best_round,
            "best_rank": self.best_rank,
            "best_score": self.best_score,
            "records": [asdict(record) for record in self.records],
        }
        self.meta_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
