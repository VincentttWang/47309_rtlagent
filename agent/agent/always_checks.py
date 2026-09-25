"""always 块的时序纪律检查（零 token）。

规则集参考 `examples/FPGA-Agent` 的 `RTLParserAgent`（多智能体 FPGA 调试助手，
MIT）：时序块里的阻塞赋值、组合块里的非阻塞赋值、时序逻辑无复位。
**代码自写**，只取规则思路——它的解析器要求 `always ... @(...) begin` 形态，
`always_comb` / `always_ff` 没有敏感列表，直接匹配不到（实测在 `always_comb`
产物上解析出 0 个 always 块），而我们模型的输出大量使用 SV 风格。

与 `rtl_checks.py` 的分工：
  `rtl_checks`    驱动冲突 / 端口契约 / 程序块结构 / 数据流 / 循环边界
  本模块           时序纪律 —— 赋值算子用法、复位存在性、**复位风格与契约是否一致**

最后一条是本模块独有的：契约审计只能保证契约自身自洽，产物是否按契约实现
（题面要求同步复位、代码却把复位沿写进敏感列表）此前无人把关，实测
Prob121 正是这样丢分的。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 数据

@dataclass
class DisciplineIssue:
    severity: str            # error | warning | info
    code: str
    message: str
    line: int = 0

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "line": self.line,
        }


@dataclass
class AlwaysBlock:
    line: int
    kind: str                       # seq | comb | latch
    sensitivity: str                # 原样（always_comb 为空）
    clock_edges: list[str] = field(default_factory=list)
    reset_edges: list[str] = field(default_factory=list)
    body: str = ""
    targets: list[tuple[str, str, int]] = field(default_factory=list)   # (信号, 算子, 行号)


# ---------------------------------------------------------------- 解析

_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_ALWAYS_HEAD = re.compile(r"\balways(?:_ff|_comb|_latch)?\b")
_EDGE = re.compile(r"\b(?:posedge|negedge)\s+(\w+)", re.I)
_RESET_NAME = re.compile(r"(?:^|_)(?:a?resetn?|rst(?:_n)?|arst(?:_n)?)(?:_|$)", re.I)
# 块内赋值语句：行首 LHS，允许位选/部分选，算子只认 <= 与 =（排除 == != >= <=）
_ASSIGN = re.compile(r"(\w+)\s*(?:\[[^\]]*\])?\s*(<=|=(?!=))")
_ASSIGN_KEYWORD = re.compile(r"^\s*(?:if|else|for|while|case|casez|casex|end|begin|"
                             r"always|assign|initial|repeat|forever)\b")
# 语句开头是类型关键字 → 这是声明（可能带初值 `reg x = ...;`），不是赋值语句
_DECL_STATEMENT = re.compile(
    r"^\s*(?:automatic\s+|static\s+)?(?:reg|logic|wire|bit|int|integer|byte|shortint|"
    r"longint|time|real|string|signed|unsigned)\b"
)

# 模块级声明：ANSI 头里的 output/input/inout + 体内的 reg/logic/wire
# 声明关键字：每出现一次，其后到下一个关键字（或 ; ) 换行）之间的标识符就是被声明名。
# 不能用一个贪婪正则去吞（第一版就是这么错的）：`input clk, input [7:0] d, output reg [7:0] q`
# 里第一个 input 会把整行都吞掉，q 被误认成输入端口，后续所有目标过滤都跟着错。
_DECL_KW = re.compile(r"\b(input|output|inout|reg|logic|wire|bit)\b")
_TYPE_WORDS = {
    "input", "output", "inout", "reg", "logic", "wire", "bit",
    "signed", "unsigned", "integer", "genvar", "parameter", "localparam",
}


def _strip_comments(source: str) -> str:
    return _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), source)


def _line_of(source: str, index: int) -> int:
    return source.count("\n", 0, index) + 1


def _declared_names(source: str) -> tuple[set[str], set[str]]:
    """返回 (全部模块级信号名, 输入端口名)。输入端口不可能是赋值目标。"""

    names: set[str] = set()
    inputs: set[str] = set()
    marks = list(_DECL_KW.finditer(source))
    for idx, mark in enumerate(marks):
        stop = marks[idx + 1].start() if idx + 1 < len(marks) else len(source)
        blob = re.split(r"[;\n)=]", source[mark.end():stop])[0]
        words = [w for w in re.findall(r"[A-Za-z_]\w*", blob) if w not in _TYPE_WORDS]
        for name in words:
            names.add(name)
            if mark.group(1) in ("input", "inout"):
                inputs.add(name)
    return names, inputs


def _block_body(source: str, pos: int) -> tuple[str, int]:
    """从 pos 起取 always 块体：begin...end（配对计数）或单条语句到分号。"""

    i = pos
    while i < len(source) and source[i].isspace():
        i += 1
    if not source.startswith("begin", i):
        end = source.find(";", i)
        return (source[i:end + 1] if end >= 0 else source[i:]), i
    depth = 0
    j = i
    while j < len(source):
        word = re.match(r"[A-Za-z_]\w*", source[j:])
        if word:
            token = word.group(0)
            if token == "begin":
                depth += 1
            elif token == "end":
                depth -= 1
                if depth == 0:
                    return source[i:j + 4], i
            j += len(token)
        else:
            j += 1
    return source[i:], i


def _statement_targets(
    body: str, body_line: int, input_ports: set[str] | None = None,
) -> list[tuple[str, str, int]]:
    """按语句取 (信号, 算子, 行号)。

    要点（都是踩过的坑）：
      - `begin` / `end` 先摘掉：否则 `begin\\n q = d;` 整段被当成关键字语句丢掉；
      - 括号未闭合的位置视为**表达式上下文**，跳过 —— 否则 `if (a <= b)` 里的
        比较会被当成对 `a` 的非阻塞赋值，组合块里就是一条误报；
      - 输入端口不可能是赋值目标，直接排除（比较表达式的另一半来源）。
    """

    cleaned = re.sub(r"\b(?:begin|end)\b", " ", body)
    out: list[tuple[str, str, int]] = []
    offset = 0
    for segment in cleaned.split(";"):
        segment_line = body_line + body.count("\n", 0, offset)
        offset += len(segment) + 1
        if not segment.strip() or _DECL_STATEMENT.match(segment):
            continue
        for match in re.finditer(r"(\w+)\s*(?:\[[^\]]*\])?\s*(<=|=(?!=))", segment):
            prefix = segment[: match.end()]
            if prefix.count("(") > prefix.count(")"):
                continue                      # 表达式上下文（比较运算）
            name = match.group(1)
            if input_ports and name in input_ports:
                continue
            out.append(
                (name, match.group(2),
                 segment_line + segment.count("\n", 0, match.start()))
            )
            break                             # 每条语句只认第一个赋值
    return out


def parse_always_blocks(source: str) -> list[AlwaysBlock]:
    text = _strip_comments(source)
    _, input_ports = _declared_names(text)
    blocks: list[AlwaysBlock] = []
    for match in _ALWAYS_HEAD.finditer(text):
        header = match.group(0)
        pos = match.end()
        # 可选敏感列表
        sensitivity = ""
        probe = pos
        while probe < len(text) and text[probe].isspace():
            probe += 1
        if probe < len(text) and text[probe] == "@":
            probe += 1
            while probe < len(text) and text[probe].isspace():
                probe += 1
            if probe < len(text) and text[probe] == "(":
                depth = 0
                k = probe
                while k < len(text):
                    if text[k] == "(":
                        depth += 1
                    elif text[k] == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                sensitivity = text[probe + 1:k]
                pos = k + 1
        body, body_at = _block_body(text, pos)
        edges = _EDGE.findall(sensitivity)
        reset_edges = [sig for sig in edges if _RESET_NAME.search(sig)]
        clock_edges = [sig for sig in edges if sig not in reset_edges]
        if header.startswith("always_latch"):
            kind = "latch"
        elif header.startswith("always_comb") or (
            edges == [] and ("*" in sensitivity or sensitivity.strip() == "")
        ):
            kind = "comb"
        elif edges:
            kind = "seq"
        else:
            kind = "comb"
        blocks.append(
            AlwaysBlock(
                line=_line_of(text, match.start()),
                kind=kind,
                sensitivity=" ".join(sensitivity.split()),
                clock_edges=clock_edges,
                reset_edges=reset_edges,
                body=body,
                targets=_statement_targets(body, _line_of(text, body_at), input_ports),
            )
        )
    return blocks


# ---------------------------------------------------------------- 检查

def as_check_issues(issues: list["DisciplineIssue"]) -> list:
    """转成 `rtl_checks.CheckIssue`，让两类检查合成一份清单（severity/code/message 同形）。"""

    from .rtl_checks import CheckIssue

    return [
        CheckIssue(severity=i.severity, code=i.code, message=i.message) for i in issues
    ]


def check_always_discipline(
    source: str,
    contract_resets: list[dict] | None = None,
) -> list[DisciplineIssue]:
    """检查时序纪律。contract_resets 为契约里声明的复位（见 pipeline.contract_resets）。"""

    issues: list[DisciplineIssue] = []
    blocks = parse_always_blocks(source)
    declared, _ = _declared_names(_strip_comments(source))

    # 边沿信号的角色以**契约声明的复位端口名**为准：名字启发式会漏
    # （Prob049 的复位端口叫 `ar`，只按名字会被归成时钟，异步契约就判不过 → 误报）
    contract_ports = {
        (d.get("port") or "").strip().lower()
        for d in (contract_resets or []) if (d.get("port") or "").strip()
    }
    for block in blocks:
        if not contract_ports:
            break
        edges = block.clock_edges + block.reset_edges
        as_reset = [sig for sig in edges if sig.lower() in contract_ports]
        if as_reset:
            block.reset_edges = sorted(set(block.reset_edges) | set(as_reset))
            block.clock_edges = [sig for sig in edges if sig not in as_reset]

    # 1/2 赋值算子纪律：只对"模块级信号"报警，块内临时变量（未在模块级声明）不算
    for block in blocks:
        for name, op, line in block.targets:
            if name not in declared:
                continue          # 块内临时变量/循环变量：合法用法
            if block.kind == "seq" and op == "=":
                issues.append(DisciplineIssue(
                    "warning", "seq_blocking_assignment",
                    f"第 {line} 行：时序块（{block.sensitivity or 'always_ff'}）里用阻塞赋值"
                    f"驱动模块级信号 {name}；时钟逻辑应使用非阻塞赋值 <=",
                    line,
                ))
            elif block.kind == "comb" and op == "<=":
                issues.append(DisciplineIssue(
                    "warning", "comb_nonblocking_assignment",
                    f"第 {line} 行：组合块里用非阻塞赋值驱动 {name}；组合逻辑应使用阻塞赋值 =",
                    line,
                ))

    # 3 复位风格 vs 契约：题面要求同步，代码不得把复位沿写进敏感列表；反之亦然
    seen: set[tuple[str, int, str]] = set()
    for decl in contract_resets or []:
        port = (decl.get("port") or "").strip()
        kind = (decl.get("kind") or "").strip().lower()
        signal = (decl.get("signal") or "").strip()
        if not port or kind not in ("sync", "async"):
            continue
        # 该信号由哪个时序块驱动
        for block in blocks:
            if block.kind != "seq" or not block.targets:
                continue
            if signal and all(name != signal for name, _, _ in block.targets):
                continue
            key = (port.lower(), block.line, kind)
            if key in seen:
                continue
            seen.add(key)
            has_reset_edge = any(sig.lower() == port.lower() for sig in block.reset_edges)
            body_mentions = re.search(rf"\b{re.escape(port)}\b", block.body, re.I) is not None
            if kind == "sync" and has_reset_edge:
                issues.append(DisciplineIssue(
                    "error", "reset_style_mismatch",
                    f"第 {block.line} 行：契约声明 {port} 为同步复位，但敏感列表里出现了它的边沿"
                    f"（{block.sensitivity}）——同步复位不得进敏感列表",
                    block.line,
                ))
            if kind == "async" and not has_reset_edge:
                issues.append(DisciplineIssue(
                    "error", "reset_style_mismatch",
                    f"第 {block.line} 行：契约声明 {port} 为异步复位，但敏感列表里没有它的边沿"
                    f"（{block.sensitivity}）——异步复位必须进敏感列表",
                    block.line,
                ))
            if not body_mentions:
                issues.append(DisciplineIssue(
                    "error", "missing_reset_handling",
                    f"第 {block.line} 行：契约声明 {signal or '该寄存器'} 由 {port} 复位，"
                    f"但该时序块体内没有使用 {port}",
                    block.line,
                ))

    # 4 时序逻辑既无复位端口、也无 initial 初始化：上电值未确定，
    #   官方测试台从 time 0 就比对，这类缺口通常在复位期就失配（Prob034）
    has_seq = any(b.kind == "seq" for b in blocks)
    if has_seq:
        # "设计里有复位"的三路证据：契约声明的复位端口名 / 名字像复位的端口 /
        # 任一时序块带两个边沿（时钟 + 复位沿）。只靠名字会漏（Prob049 的 ar）。
        named_like_reset = any(_RESET_NAME.search(name) for name in declared)
        edge_reset = any(len(b.clock_edges) + len(b.reset_edges) > 1 for b in blocks)
        has_initial = re.search(r"\binitial\b", _strip_comments(source)) is not None
        design_has_reset = bool(contract_ports) or named_like_reset or edge_reset
        if not design_has_reset and not has_initial:
            line = next(b.line for b in blocks if b.kind == "seq")
            issues.append(DisciplineIssue(
                "info", "sequential_without_reset_or_init",
                f"第 {line} 行：时序逻辑既无复位端口也无 initial 初始化，上电值不确定"
                f"（若题目要求确定的上电值，需补 initial 或复位）",
                line,
            ))

    return issues
