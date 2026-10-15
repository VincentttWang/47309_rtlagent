from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from fpga_agent.generation import extract_rtl
from fpga_agent.rtl_checks import (
    extract_port_contract,
    prompt_port_shape_is_authoritative,
)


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


def _normalize_public_port_widths(
    source: str, prompt: str, design_top: str
) -> tuple[str, list[str]]:
    """Make ANSI-style top-level port widths match the public specification."""

    if not prompt_port_shape_is_authoritative(prompt):
        return source, []
    contract = extract_port_contract(prompt)
    if not contract:
        return source, []
    header_pattern = re.compile(
        rf"\bmodule\s+{re.escape(design_top)}\b\s*(?:#\s*\(.*?\)\s*)?"
        r"\((.*?)\)\s*;",
        flags=re.DOTALL,
    )
    header_match = header_pattern.search(source)
    if header_match is None:
        return source, []

    header = header_match.group(1)
    transformations: list[str] = []
    for port in contract:
        declaration = re.compile(
            rf"(?P<prefix>\b{re.escape(port.direction)}\b"
            r"(?:\s+(?:wire|reg|logic|signed|unsigned|var))*\s*)"
            r"(?P<range>\[[^\]]+\]\s*)?"
            rf"(?P<name>\b{re.escape(port.name)}\b)",
            flags=re.IGNORECASE,
        )
        expected_range = "" if port.width == 1 else f"[{port.width - 1}:0] "

        def replace(match: re.Match[str]) -> str:
            current_range = match.group("range") or ""
            if re.sub(r"\s+", "", current_range) == re.sub(
                r"\s+", "", expected_range
            ):
                return match.group(0)
            transformations.append(
                f"normalized public port {port.name} to {port.width} bit(s)"
            )
            return match.group("prefix") + expected_range + match.group("name")

        header, count = declaration.subn(replace, header, count=1)
        if count == 0:
            continue

    if not transformations:
        return source, []
    normalized = (
        source[: header_match.start(1)] + header + source[header_match.end(1) :]
    )
    return normalized, transformations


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
    if prompt:
        source, width_transformations = _normalize_public_port_widths(
            source, prompt, design_top
        )
        transformations.extend(width_transformations)
    return CleanupResult(source=source.rstrip() + "\n", transformations=transformations)


def evaluation_rank(evaluation: dict) -> int:
    if evaluation.get("passed"):
        return PROGRESS_RANK["synthesize"] + 1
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
    if evaluation.get("passed"):
        return rank, float(rank), mismatch_count, mismatch_total, mismatch_ratio
    if mismatch_ratio is not None:
        bonus = (1.0 - min(1.0, mismatch_ratio)) * 0.99
    else:
        failure = evaluation.get("failure") or {}
        diagnostic_count = len(failure.get("diagnostics") or [])
        bonus = max(0.0, 0.09 - min(diagnostic_count, 9) * 0.01)
    return rank, rank + bonus, mismatch_count, mismatch_total, mismatch_ratio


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


class CandidateLedger:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.meta_path = run_dir / "meta.json"
        self.candidates_dir = run_dir / "candidates"
        self.records: list[CandidateRecord] = []
        self.best_round: int | None = None
        self.best_rank = -1
        self.best_score = -1.0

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
            wall_time_seconds=float(evaluation.get("wall_time_seconds", 0.0)),
        )
        self.records.append(record)
        # On an exact verification tie, keep the newer candidate. Repairing an
        # older equal-scoring version can repeatedly rediscover an edit that the
        # latest candidate already contains.
        if record.quality_score >= self.best_score:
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
