"""七维 tag 抽取与中文汇报渲染。

底层 tag 值一律英文（可机读、可入库、跨语言稳定），
汇报层通过 ZH_* 字典翻译成中文，两者不混用。

维度之间互不替代：
    circuit_type  这是什么电路
    primitives    用到哪些功能部件
    spec_forms    题目用什么方式描述行为（决定怎么读）
    constraints   题目对实现方式的硬性要求（决定怎么写）
    timing        时序细节（边沿/复位/使能）
    pitfalls      已知易错点
    reading_load  阅读负担（决定要不要下钻）
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field


# ---------------------------------------------------------------- 中文对照表

ZH_DIMENSION = {
    "circuit_type": "电路类型",
    "primitives": "功能原语",
    "spec_forms": "描述形式",
    "constraints": "实现约束",
    "timing": "时序语义",
    "pitfalls": "易错点",
    "reading_load": "阅读负担",
}

ZH_TAG: dict[str, str] = {
    # 电路类型
    "fsm": "状态机", "table_defined": "表格定义", "waveform": "波形推导",
    "sequential": "时序逻辑", "combinational": "组合逻辑",
    # 功能原语
    "gate": "门电路", "mux": "多路选择器", "encoder": "编码器", "decoder": "译码器",
    "adder": "加减法器", "comparator": "比较器", "counter": "计数器",
    "shift": "移位器", "register": "寄存器/触发器", "latch": "锁存器",
    "memory": "存储器", "reduction": "归约运算", "lfsr": "线性反馈移位寄存器",
    "edge_detect": "边沿检测", "cellular": "元胞自动机", "bitwise": "位级/邻居位运算",
    "constant": "常量输出",
    # 描述形式
    "prose": "自然语言叙述", "boolean_expr": "布尔表达式", "truth_conditions": "真值条件枚举",
    "state_table": "状态转移表", "state_diagram": "状态图（ASCII 箭头）",
    "waveform_table": "波形时序表", "kmap": "卡诺图", "lookup_table": "符号映射表",
    "truth_table": "真值表",
    "schematic_text": "电路连接文字描述",
    # 实现约束
    "always_block": "必须用 always 块", "assign_stmt": "必须用 assign 语句",
    "one_hot": "必须用独热编码", "structural": "必须结构化描述",
    "multi_style": "要求多种实现方式对比", "case_stmt": "指定用 case/if-else 链",
    "state_assigned_table": "指定用状态赋值表",
    # 时序语义
    "edge_pos": "上升沿", "edge_neg": "下降沿",
    "reset_async": "异步复位", "reset_sync": "同步复位",
    "reset_value_nonzero": "复位值为非零", "enable": "带使能", "load": "带载入",
    # 易错点
    "bit_order": "位序/字节序反转", "priority": "优先级语义",
    "default_case": "未覆盖分支的默认输出", "partial_write": "部分位写入",
    "width": "位宽扩展/截断",
}


# ---------------------------------------------------------------- 规则表

PRIMITIVE_RULES: tuple[tuple[str, str], ...] = (
    ("gate", r"\b(?:and|or|not|nor|nand|xor|xnor)\s+gate\b|\b(?:and|or|not|nor|nand|xor|xnor)gate\b"),
    ("mux", r"\b(?:multiplexer|mux)\b"),
    ("encoder", r"\b(?:priority encoder|encoder)\b"),
    ("decoder", r"\b(?:decoder|demux|decode)\b"),  # 注意：不再吃 one-hot（那是编码风格）
    ("adder", r"\b(?:adders?|full adder|half adder|subtractor|subtract|add/sub)\b"),
    ("comparator", r"\b(?:comparison|comparators?|minimum|maximum|magnitude)\b"),
    ("counter", r"\b(?:counter|countdown|timer)\b"),
    ("shift", r"\b(?:shift register|shifter|barrel shift|rotate|rotator)\b"),
    ("register", r"\b(?:flip-?flops?|registers?)\b"),
    ("latch", r"\blatch(?:es)?\b"),
    ("memory", r"\b(?:memory|ram|rom|register file)\b"),
    ("reduction", r"\b(?:reduction|parity|popcount|population count|number of 1)\b"),
    ("lfsr", r"\blfsr\b|\blinear feedback\b"),
    ("fsm", r"\b(?:state machine|finite[- ]state)\b"),
    ("edge_detect", r"\bchanges? from\b|\bedge detect\w*\b|\bdetect\w* (?:an? )?edge\b"
                    r"|\brising edge\b|\bfalling edge\b"),
    # 不含 neighbour：gatesv 系列题面有 "its neighbour to the left"，会被误判成元胞自动机，
    # neighbour 语义归 bitwise。改用 Game of Life 专属术语兜底（Prob144 题面只写 "grid of cells"）
    ("cellular", r"\b(?:cellular automaton|game of life|conway|rule\s+(?:90|110))\b"
                 r"|\b(?:alive|dead)\b|two-dimensional grid of cells"),
    ("bitwise", r"\bbitwise\b|\bneighbou?r\b|\beach bit of\b"),
    ("constant", r"\balways outputs? a (?:low|high|1|0)\b|\bconstant\b"),
)

# reset 的同步/异步必须与 reset 共现，否则 "synchronous load" 会被误判成同步复位
# 两点必须注意：
#   1) (?<![a-z]) —— 否则 "asynchronous" 里的子串 "synchronous" 会让异步复位被同时判成同步复位；
#   2) 窗口用 [^.] 而不是 [^.\n] —— 题面在 "synchronous" 与 "reset" 之间常常硬换行，
#      不允许换行会漏判（Prob041/107/154 就是这么漏的）。
RESET_SYNC_PATTERN = re.compile(
    r"(?<![a-z])(?:synchronous|sync)\b[^.]{0,40}\bresets?\b"
    r"|\bresets?\b[^.]{0,40}(?<![a-z])(?:synchronous|sync)\b",
    re.IGNORECASE,
)
RESET_ASYNC_PATTERN = re.compile(
    r"\bareset\b|\basynchronous\b(?:[^.]{0,40}\bresets?\b)?"
    r"|\bresets?\b[^.]{0,40}\basynchronous\b",
    re.IGNORECASE,
)

STATE_DIAGRAM = re.compile(r"^\s*\S+\s*(?:\([^)]*\))?\s*-{2,}[^>]*->", re.MULTILINE)
BOOLEAN_EXPR = re.compile(r"\bboolean function\b|\blogic expression\b|\bz\s*=\s*[^.]*[&|^~]")
# 要求 when 之后近距离内出现**数字列表**——如 "logic-1 when 2, 7, or 15 appears"。
# 旧版匹配任何 "asserts ... when" / "logic-1 when"，把 Prob080（"asserts an output
# signal when the count becomes 0"，计数器）与 Prob129（"logic-1 when the '101'
# sequence is detected"，Mealy FSM）都误标成了真值条件枚举。
TRUTH_CONDITIONS = re.compile(
    r"\b(?:logic-?1|logic-?0|logical [01])\s+when\s+[\d\s,or]{2,60}"
    r"|\bwhen\s+[\d\s,or]{2,60}?\s+(?:appears?|is present|are present)\b"
)
SCHEMATIC_TEXT = re.compile(r"\bgoes? to\b|\bconnected to\b|\bfed (?:in)?to\b|\bbubble\b|\bwired? to\b")

CONSTRAINT_RULES: tuple[tuple[str, str], ...] = (
    ("one_hot", r"one[- ]hot"),
    ("multi_style", r"\b(?:two|three|four|several) (?:different )?ways\b|\bin three\b"),
    ("always_block", r"using an always block|combinational always block|clocked always block|using always"),
    ("assign_stmt", r"using an assign statement|assign statement|with an assign\b"),
    ("structural", r"using full adders?|with full adders?|using (?:and|or|nand|nor|xor|not) gates"
                   r"|instantiate|built from|using gates|with gates"),
    ("case_stmt", r"case statement|if-?else-?if|using a case\b"),
    ("state_assigned_table", r"state-?assigned table"),
)

RESET_VALUE = re.compile(r"\breset(?:s|ted|ing)?\s+to\s+([0-9a-fA-FxX']{1,12})")

# 题面固定套话，会污染关键词统计（"unless otherwise specified" 里的 otherwise
# 会让 152/156 道题都被打上"未覆盖分支默认输出"）。匹配前先剔除。
BOILERPLATE = re.compile(
    r"unless\s+otherwise\s+specified"          # 题面里常跨行：unless otherwise\nspecified
    r"|all\s+input\s+and\s+output\s+ports\s+are\s+one\s+bit"
    r"|otherwise\s+specified",
    re.IGNORECASE,
)

PITFALL_RULES: tuple[tuple[str, str], ...] = (
    ("bit_order", r"\brevers\w*\b|\bbyte order\b|\bbit order\b|\bbyte swap\b|\bswaps?\b"),
    ("priority", r"\bpriority\b|\bhighest\b|\blowest\b|\bfirst (?:one|bit|high)\b|\bleading\b|\btrailing\b"),
    ("default_case", r"\botherwise\b|\bunused\b|\banything else\b|\bdefault\b|\bset all outputs\b"),
    ("partial_write", r"\bbyte-?enable\b|\bparts? of\b|\bindividual bits\b|\bonly modify\b|\bpartial\b"),
    ("width", r"\boverflow bit\b|\bsign[- ]extend\w*\b|\bzero[- ]extend\w*\b|\btruncat\w*\b|\bwider\b"),
)


# ---------------------------------------------------------------- 抽取

@dataclass
class Tags:
    circuit_type: str = "combinational"
    primitives: list[str] = field(default_factory=list)
    spec_forms: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    timing: list[str] = field(default_factory=list)
    pitfalls: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# 复位有效电平。题面通常三种写法：明说 active low/high、信号名带 n 后缀、或
# HDLBits 惯用的"positive edge triggered areset"（按上升沿触发即高电平有效）。
_ACTIVE_LOW = re.compile(r"active[\s-]*low|\blow[\s-]*active\b", re.IGNORECASE)
_ACTIVE_HIGH = re.compile(r"active[\s-]*high|\bhigh[\s-]*active\b", re.IGNORECASE)
_LOW_NAME = re.compile(r"\b(?:n_?reset|reset_?n|rst_?n|n_?rst|aresetn|resetb)\b", re.IGNORECASE)
# 必须把边沿与被复位的信号绑在一起，否则 "positive edge of the clock" 会误命中
_EDGE_RESET = re.compile(
    r"(?:positive|rising)\s+edge[^.\n]{0,40}\b(?:a?reset\w*|rst\w*)\b"
    r"|\b(?:a?reset\w*|rst\w*)\b[^.\n]{0,40}(?:positive|rising)\s+edge",
    re.IGNORECASE,
)


def spec_reset_level(prompt: str) -> str:
    """从题面推断复位有效电平，返回 'high' / 'low' / 'none'。

    审计的复位电平检查以此为准，而不是以契约自己（可能缺省）的声明为准。
    """

    if _ACTIVE_LOW.search(prompt):
        return "low"
    if _ACTIVE_HIGH.search(prompt):
        return "high"
    if _LOW_NAME.search(prompt):
        return "low"
    if _EDGE_RESET.search(prompt):
        return "high"
    return "none"


def extract_tags(
    prompt: str,
    *,
    circuit_type: str,
    table_kinds: list[str] | None = None,
    ports: list | None = None,
) -> Tags:
    table_kinds = list(table_kinds or [])
    ports = list(ports or [])
    tags = Tags(circuit_type=circuit_type)

    for name, pattern in PRIMITIVE_RULES:
        if re.search(pattern, prompt, re.IGNORECASE):
            tags.primitives.append(name)

    # ---- 描述形式：优先用解析出来的表格类型，正则只作兜底
    for kind, form in (
        ("state_transition", "state_table"),
        ("state_diagram", "state_diagram"),
        ("waveform", "waveform_table"),
        ("kmap", "kmap"),
        ("truth", "truth_table"),
        ("lookup", "lookup_table"),
    ):
        if kind in table_kinds:
            tags.spec_forms.append(form)
    if STATE_DIAGRAM.search(prompt) and "state_diagram" not in tags.spec_forms:
        tags.spec_forms.append("state_diagram")
    if BOOLEAN_EXPR.search(prompt):
        tags.spec_forms.append("boolean_expr")
    if TRUTH_CONDITIONS.search(prompt):
        tags.spec_forms.append("truth_conditions")
    if SCHEMATIC_TEXT.search(prompt):
        tags.spec_forms.append("schematic_text")
    if not tags.spec_forms:
        tags.spec_forms.append("prose")

    # ---- 实现约束
    for name, pattern in CONSTRAINT_RULES:
        if re.search(pattern, prompt, re.IGNORECASE):
            tags.constraints.append(name)

    # ---- 时序语义
    if re.search(r"\bposedge\b|\bpositive edge\b", prompt, re.IGNORECASE):
        tags.timing.append("edge_pos")
    if re.search(r"\bnegedge\b|\bnegative edge\b", prompt, re.IGNORECASE):
        tags.timing.append("edge_neg")
    if RESET_ASYNC_PATTERN.search(prompt):
        tags.timing.append("reset_async")
    if RESET_SYNC_PATTERN.search(prompt):
        tags.timing.append("reset_sync")
    reset_match = RESET_VALUE.search(prompt)
    if reset_match and reset_match.group(1).strip("'") not in {"0", "0x0", "00"}:
        tags.timing.append("reset_value_nonzero")
    if re.search(r"\benable\b|\bbyte-?enable\b|\ben\b(?=\s*input)", prompt, re.IGNORECASE):
        tags.timing.append("enable")
    if re.search(r"\bload\b", prompt, re.IGNORECASE):
        tags.timing.append("load")

    # ---- 易错点（在剔除固定套话的文本上匹配，避免 "unless otherwise specified" 污染）
    clean = BOILERPLATE.sub(" ", prompt)
    for name, pattern in PITFALL_RULES:
        if re.search(pattern, clean, re.IGNORECASE):
            tags.pitfalls.append(name)

    return tags


# ---------------------------------------------------------------- 中文渲染

def zh(dimension: str, tag: str) -> str:
    """把英文 tag 渲染成中文；缺映射时回退英文，避免静默丢标签。"""

    return ZH_TAG.get(tag, tag)


def render_report_zh(
    records: list[dict],
    *,
    examples: int = 3,
) -> str:
    """把带 tags 的记录汇总成中文汇报。"""

    counters: dict[str, Counter] = defaultdict(Counter)
    samples: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    def note(dimension: str, tag: str, task_id: str) -> None:
        counters[dimension][tag] += 1
        if len(samples[dimension][tag]) < examples:
            samples[dimension][tag].append(task_id)

    for rec in records:
        tags = rec.get("tags") or {}
        task_id = rec["task_id"]
        note("circuit_type", tags.get("circuit_type", "unknown"), task_id)
        for dim in ("primitives", "spec_forms", "constraints", "timing", "pitfalls"):
            for tag in tags.get(dim, []):
                note(dim, tag, task_id)
        load = rec.get("load") or {}
        if load.get("effort"):
            note("reading_load", load["effort"], task_id)

    total = len(records)
    lines: list[str] = [f"# 题目 Tag 类型汇报（{total} 题）", ""]

    order = ["circuit_type", "primitives", "spec_forms", "constraints", "timing", "pitfalls", "reading_load"]
    for dim in order:
        lines.append(f"## {ZH_DIMENSION[dim]}（{dim}）")
        lines.append("")
        if not counters[dim]:
            lines.append("（无）")
            lines.append("")
            continue
        lines.append("| 中文标签 | 英文 tag | 题数 | 占比 | 示例题号 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for tag, count in counters[dim].most_common():
            pct = f"{count / total * 100:.1f}%"
            eg = ", ".join(samples[dim][tag])
            lines.append(f"| {zh(dim, tag)} | `{tag}` | {count} | {pct} | {eg} |")
        lines.append("")

    lines.append("## 附：中文 ↔ 英文对照字典")
    lines.append("")
    lines.append("| 英文 tag | 中文 |")
    lines.append("| --- | --- |")
    for key, value in ZH_TAG.items():
        lines.append(f"| `{key}` | {value} |")
    lines.append("")
    return "\n".join(lines)
