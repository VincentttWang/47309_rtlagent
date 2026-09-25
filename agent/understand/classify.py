"""题型分类：语义优先，结构兜底。

设计原则（重要）：
    分类必须由题面里**显式出现的语义词**决定，不能由表格结构解析结果决定。
    结构正则很脆——题目格式稍有变化就解析失败；而 "Karnaugh map"、
    "simulation waveforms"、"state machine" 这类词是题目自带的稳定信号。
    所以结构解析只用于**提取证据**：成功了就用，失败了只降级（degraded），
    绝不改变分类结论。最坏情况是"少一份结构化证据"，而不是"整题判错"。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field


# (主类型, 子类型, 语义正则)。顺序 = 优先级，最具体的电路语义在前。
SEMANTIC_RULES: tuple[tuple[str, str | None, str], ...] = (
    ("fsm", None, r"\bfinite[- ]state\b|\bstate machines?\b|\bfsm\b|\bmealy\b|\bmoore\b"),
    ("table_defined", "kmap", r"\bkarnaugh\b|\bk-?maps?\b"),
    ("table_defined", "truth", r"\btruth tables?\b"),
    ("waveform", None, r"\bsimulation waveforms?\b|\bwaveforms?\b|\bread the simulation\b"),
)

SEQUENTIAL_PATTERN = re.compile(
    r"\b(?:posedge|negedge|positive edge|negative edge|clocked|clock edge|"
    r"reset|sequential logic|flip-?flop)\b",
    re.IGNORECASE,
)

# 结构信号：只在语义词未命中时才用来分类，且置信度低于语义命中
STRUCTURE_TO_PRIMARY = {
    "state_transition": "fsm",
    "state_diagram": "fsm",
    "kmap": "table_defined",
    "truth": "table_defined",
    "lookup": "table_defined",
    "waveform": "waveform",
}

SUBTYPE_RULES: tuple[tuple[str, str], ...] = (
    ("counter", r"\b(?:counter|count(?:s|ing)?|countdown|timer|clock divider)\b"),
    ("shift", r"\b(?:shift(?:er|ing)?|rotate|rotator|barrel)\b"),
    ("lfsr", r"\b(?:lfsr|linear feedback|galois|taps)\b"),
    ("popcount", r"\b(?:population count|popcount|number of 1|count the number of)\b"),
    ("mux", r"\b(?:multiplexer|mux|selector|select)\b"),
    ("priority", r"\b(?:priority|encoder|arbiter|first one|leading)\b"),
    ("decoder", r"\b(?:decoder|decode|demux|one-hot)\b"),
    ("arith", r"\b(?:add(?:er|ition)?|subtract|multiply|arithmetic|signed|overflow|carry)\b"),
    ("memory", r"\b(?:memory|ram|rom|register file|storage)\b"),
    ("edge_detect", r"\b(?:edge detect|rising edge|falling edge|pedge|negedge detect)\b"),
    ("protocol", r"\b(?:protocol|handshake|serial|ps2|hdlc|uart|spi|i2c|valid/ready)\b"),
    ("cellular", r"\b(?:cellular automaton|rule\s*(?:90|110)|conway|game of life)\b"),
    ("predictor", r"\b(?:branch predictor|gshare|branch history|mispredict)\b"),
    ("boundary", r"\b(?:overflow|wrap|saturat|boundary|last cycle|terminal count)\b"),
    ("bugfix", r"\b(?:bug|fix|incorrect|broken|repair|debug the)\b"),
    ("wide_vector", r"\(\s*(?:1\d\d|2\d\d|[3-9]\d\d)\s*bits?\s*\)|\b\d{3}\s*bits?\b"),
    ("latch", r"\b(?:latch|latches)\b"),
)


# 阅读负担阈值，按实测分位数校准（156 题：句数 p50=5 p75=9 p90=12，
# 散文字符数 p75≈700 p90≈1000，条件词 p75=4 p90=5）。
# 注意：只统计**散文**部分——表格是结构化的，不构成阅读负担，
# 否则波形题会因为一堆 "0ns 0 0 0" 被误判成"长文本"。
TEXT_MEDIUM_SENTENCES = 6
TEXT_LONG_SENTENCES = 14
TEXT_LONG_CHARS = 1000
LOGIC_MODERATE_CONDITIONS = 4
LOGIC_COMPLEX_CONDITIONS = 9

CONDITION_PATTERN = re.compile(
    r"\b(?:if|when|unless|otherwise|else|case|except|provided|depending)\b",
    re.IGNORECASE,
)


@dataclass
class ReadingLoad:
    """阅读负担：与电路类型正交的维度，决定要不要走多层下钻。

    同样一道 fsm 题，3 句的和 40 句的该用完全不同的读法。
    """

    n_sentences: int = 0        # 散文句数（不含表格）
    n_prose_chars: int = 0      # 散文字符数（不含表格）
    n_total_chars: int = 0
    n_conditions: int = 0
    n_tables: int = 0
    text_scale: str = "short"      # short | medium | long
    logic_scale: str = "simple"    # simple | moderate | complex
    effort: str = "low"            # low | medium | high = 是否触发下钻
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Classification:
    primary: str = "combinational"
    confidence: str = "low"          # high=语义词命中 | medium=结构或时序特征 | low=兜底
    basis: str = "fallback"          # semantic | structure | timing | fallback
    keywords: list[str] = field(default_factory=list)
    subtypes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    table_kinds: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def classify(prompt: str, table_kinds: list[str] | None = None) -> Classification:
    table_kinds = list(table_kinds or [])
    result = Classification(table_kinds=table_kinds)

    # 1) 语义词优先：这是最稳的信号
    for primary, subtype, pattern in SEMANTIC_RULES:
        match = re.search(pattern, prompt, re.IGNORECASE)
        if match:
            result.primary = primary
            result.confidence = "high"
            result.basis = "semantic"
            result.keywords.append(match.group(0))
            if subtype and subtype not in result.subtypes:
                result.subtypes.append(subtype)
            break

    # 2) 语义未命中才用结构，且置信度较低
    if result.basis == "fallback":
        for kind in table_kinds:
            primary = STRUCTURE_TO_PRIMARY.get(kind)
            if primary:
                result.primary = primary
                result.confidence = "medium"
                result.basis = "structure"
                break

    # 3) 再兜底：时钟/复位特征
    if result.basis == "fallback" and SEQUENTIAL_PATTERN.search(prompt):
        result.primary = "sequential"
        result.confidence = "medium"
        result.basis = "timing"

    # 4) 一致性检查：语义说有某类表，结构却没解析出来 —— 是解析失败，不是分类错。
    #    只对"题面承诺有表"的类型告警；FSM 题常靠文字描述状态、本就没有表，不告警。
    if result.basis == "semantic":
        expected = {
            "table_defined": {"kmap", "truth", "lookup"},
            "waveform": {"waveform"},
        }.get(result.primary, set())
        if expected and not (expected & set(table_kinds)):
            result.warnings.append(
                f"题面出现 {result.keywords} 但未解析出对应表格结构（{sorted(expected)}），"
                "分类保持语义结论，证据缺失待下钻"
            )

    for name, pattern in SUBTYPE_RULES:
        if re.search(pattern, prompt, re.IGNORECASE):
            if name not in result.subtypes:
                result.subtypes.append(name)

    return result


def assess_load(
    prompt: str,
    *,
    n_sentences: int,
    n_prose_chars: int,
    n_tables: int = 0,
    n_subtypes: int = 0,
) -> ReadingLoad:
    """评估阅读负担。纯计量，不做判断——避免又变成脆弱的规则匹配。"""

    load = ReadingLoad(
        n_sentences=n_sentences,
        n_prose_chars=n_prose_chars,
        n_total_chars=len(prompt),
        n_conditions=len(CONDITION_PATTERN.findall(prompt)),
        n_tables=n_tables,
    )

    if n_sentences > TEXT_LONG_SENTENCES or n_prose_chars > TEXT_LONG_CHARS:
        load.text_scale = "long"
        load.reasons.append(f"散文 {n_sentences} 句 / {n_prose_chars} 字符")
    elif n_sentences > TEXT_MEDIUM_SENTENCES:
        load.text_scale = "medium"

    if load.n_conditions > LOGIC_COMPLEX_CONDITIONS:
        load.logic_scale = "complex"
        load.reasons.append(f"条件词 {load.n_conditions} 处")
    elif load.n_conditions > LOGIC_MODERATE_CONDITIONS:
        load.logic_scale = "moderate"

    if load.text_scale == "long" or load.logic_scale == "complex":
        load.effort = "high"
    elif load.text_scale == "medium" or load.logic_scale == "moderate":
        load.effort = "medium"

    if n_subtypes >= 3:
        load.reasons.append(f"交织特性 {n_subtypes} 个")
        if load.effort == "low":
            load.effort = "medium"

    return load
