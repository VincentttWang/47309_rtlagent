"""句 → 信号归属（纯规则，不调模型）。

这是 M2 的第一步，也是"完整性审计"的基础：
    - 哪些信号在题面里从没被提到  → 它的行为可能根本没描述，是风险点
    - 哪些句子没挂到任何信号      → 可能是背景铺垫，也可能是被漏掉的关键约束

注意：单字母端口（a/b/q/r/x/y/z）在英文散文里会大面积误匹配冠词和其他单词，
所以这类归属一律标成 weak，不与多字母端口的归属等价看待。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field


@dataclass
class Attribution:
    sentence_id: int
    kind: str
    text: str
    signals: list[str] = field(default_factory=list)
    confidence: str = "strong"   # strong | weak（单字母端口的匹配不可靠）

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SignalCoverage:
    name: str
    direction: str
    width: int
    sentences: list[int] = field(default_factory=list)
    confidence: str = "strong"

    @property
    def mentioned(self) -> bool:
        return bool(self.sentences)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AttributionReport:
    attributions: list[Attribution] = field(default_factory=list)
    signals: list[SignalCoverage] = field(default_factory=list)
    unbound_sentences: list[int] = field(default_factory=list)
    unmentioned_signals: list[str] = field(default_factory=list)
    weak_signals: list[str] = field(default_factory=list)
    # 关键指标只看被驱动信号（输出）：输入时钟/复位本来就不需要行为描述
    output_total: int = 0
    output_mentioned: int = 0
    input_total: int = 0
    input_mentioned: int = 0
    unmentioned_outputs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _patterns_for(name: str) -> list[re.Pattern]:
    """端口名 + 常见同义写法。

    散文几乎不会写端口名本身（题面说 "positive edge of the clock"，端口却叫 clk），
    所以对时钟/复位这类结构性信号要补别名，否则归属率会低到没有参考价值。
    """

    raw = [name]
    if re.fullmatch(r"(?:i_)?clk|clock|aclk|clk_in", name, re.IGNORECASE):
        raw.append("clock")
    if re.search(r"reset|rst|clr|clear", name, re.IGNORECASE):
        raw += ["reset", "rst", "clear"]
    elif re.fullmatch(r"a?r|ar", name, re.IGNORECASE):
        raw.append("reset")  # 单字母 r / ar 在本数据集里就是复位
    if re.fullmatch(r"en|ena|enabled?", name, re.IGNORECASE):
        raw.append("enable")
    seen: set[str] = set()
    patterns: list[re.Pattern] = []
    for token in raw:
        if token.lower() in seen:
            continue
        seen.add(token.lower())
        patterns.append(
            re.compile(rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])", re.IGNORECASE)
        )
    return patterns


def attribute(sentences: list, ports: list, *, include_tables: bool = False) -> AttributionReport:
    """把句子挂到端口上。tables 默认不参与判定（表格内容另走结构化解析）。"""

    report = AttributionReport()
    coverage = {
        p.name: SignalCoverage(
            name=p.name,
            direction=p.direction,
            width=p.width,
            confidence="weak" if len(p.name) == 1 else "strong",
        )
        for p in ports
    }
    patterns = {name: _patterns_for(name) for name in coverage}

    for sentence in sentences:
        if sentence.kind == "port":
            continue
        if sentence.kind == "table" and not include_tables:
            continue
        hits = [
            name
            for name, pats in patterns.items()
            if any(pat.search(sentence.text) for pat in pats)
        ]
        # 只有靠别名命中的单字母端口，可信度仍然低
        weak = any(coverage[name].confidence == "weak" for name in hits)
        item = Attribution(
            sentence_id=sentence.id,
            kind=sentence.kind,
            text=sentence.text,
            signals=hits,
            confidence="weak" if weak else "strong",
        )
        report.attributions.append(item)
        for name in hits:
            coverage[name].sentences.append(sentence.id)
        if not hits and sentence.kind == "text":
            report.unbound_sentences.append(sentence.id)

    report.signals = list(coverage.values())
    report.unmentioned_signals = [s.name for s in report.signals if not s.mentioned]
    report.weak_signals = [s.name for s in report.signals if s.confidence == "weak"]

    outputs = [s for s in report.signals if s.direction == "output"]
    inputs = [s for s in report.signals if s.direction != "output"]
    report.output_total = len(outputs)
    report.output_mentioned = sum(1 for s in outputs if s.mentioned)
    report.input_total = len(inputs)
    report.input_mentioned = sum(1 for s in inputs if s.mentioned)
    report.unmentioned_outputs = [s.name for s in outputs if not s.mentioned]
    return report
