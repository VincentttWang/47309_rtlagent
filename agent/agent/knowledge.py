"""Vivado 错误知识库（移植自队友实现 YH_Wang）。

11 条已知错误模式：命中工具链日志后把 guidance 拼进修复提示，
让模型第一轮就带着正确修法改，而不是对着原始报错猜。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

KB_PATH = Path(__file__).resolve().parent.parent / "knowledge" / "vivado_errors.json"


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
            score = 2 if entry.category == category else 0
            score += sum(
                1 for pattern in entry.patterns if re.search(pattern, text, re.IGNORECASE)
            )
            if score:
                scored.append((score, entry))
        scored.sort(key=lambda item: (-item[0], item[1].entry_id))
        return [entry for _, entry in scored[:limit]]


_DEFAULT: VivadoKnowledgeBase | None = None


def default_kb() -> VivadoKnowledgeBase:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = VivadoKnowledgeBase.from_json(KB_PATH)
    return _DEFAULT


def retrieve_guidance(diagnostics: list[str], category: str = "") -> list[str]:
    """按诊断文本查知识库，返回命中的 guidance 列表（去重，最多 3 条）。"""
    out: list[str] = []
    for entry in default_kb().retrieve(category=category, diagnostics=diagnostics):
        out.append(entry.summary)
        out.extend(entry.guidance)
    return out
