from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from fpga_agent.trace import record


@dataclass(frozen=True)
class KnowledgeEntry:
    entry_id: str
    category: str
    stage: str
    patterns: list[str]
    summary: str
    guidance: list[str]


class VivadoKnowledgeBase:
    def __init__(self, entries: list[KnowledgeEntry]) -> None:
        self.entries = entries

    @classmethod
    def from_json(cls, path: Path) -> "VivadoKnowledgeBase":
        raw_entries = json.loads(path.read_text(encoding="utf-8"))
        return cls([KnowledgeEntry(**entry) for entry in raw_entries])

    def retrieve(
        self, *, category: str, diagnostics: list[str], limit: int = 3
    ) -> list[KnowledgeEntry]:
        text = "\n".join(diagnostics)
        scored: list[tuple[int, KnowledgeEntry]] = []
        for entry in self.entries:
            matches = sum(
                1 for pattern in entry.patterns if re.search(pattern, text, re.IGNORECASE)
            )
            if not matches:
                continue
            score = matches + (2 if entry.category == category else 0)
            scored.append((score, entry))
        scored.sort(key=lambda item: (-item[0], item[1].entry_id))
        selected = [entry for _, entry in scored[:limit]]
        record(
            "knowledge_retrieve", rc=0, category=category,
            entry_ids=[entry.entry_id for entry in selected],
        )
        return selected
