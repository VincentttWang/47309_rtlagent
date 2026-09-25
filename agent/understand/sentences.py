"""题面句级切片与编号。

把 `_prompt.txt` 切成可引用的句单元，编号后供 contract 的 evidence 字段引用。
表格块整体算一句，避免 100 行波形被切成 100 句而稀释引用权重。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass


PORT_BULLET = re.compile(
    r"^\s*[-*]\s*(input|output|inout)\s+([A-Za-z_]\w*)\s*(?:\(\s*(\d+)\s*bits?\s*\))?",
    re.IGNORECASE,
)
# 改错题把端口写在缩进的 ANSI 头里，没有 bullet。
# 必须容忍 "output reg [7:0] out" 这类修饰符组合（位宽可出现在 reg 前后）。
ANSI_QUALIFIERS = r"(?:(?:wire|reg|logic|bit|var|signed|unsigned)\s+)*"
PORT_ANSI = re.compile(
    rf"^\s*(input|output|inout)\s+{ANSI_QUALIFIERS}"
    rf"(?:\[(?P<msb>[^\]:]+)\s*:\s*(?P<lsb>[^\]]+)\]\s*)?"
    rf"{ANSI_QUALIFIERS}(?P<name>[A-Za-z_]\w*)\s*[,;]?\s*$",
    re.IGNORECASE,
)
ANSI_HEADER = re.compile(r"^\s*module\s+[A-Za-z_]\w*", re.IGNORECASE)
# 时间列必须带单位，否则卡诺图的行标签 "00" 会被误判成时刻
TIME_ROW = re.compile(r"^\s*\d+\s*(?:ns|ps|us|ms|s)\s+\S+", re.IGNORECASE)
# 状态图行：A (0) --1--> B / A --x=0 (z=0)--> A / OFF (out=0) --j=0--> OFF
STATE_DIAGRAM_ROW = re.compile(
    r"^\s*[A-Za-z_]\w*\s*(?:\([^)]*\))?\s*-{2,}[^>]*->\s*\S", re.MULTILINE
)
BINARY_ROW = re.compile(r"^\s*[01xXzZ]+(?:\s+[01xXzZ]+)+\s*$")
PIPE_ROW = re.compile(r"\|")
BINARY_CONTENT = re.compile(r"[01xXzZ]")

VALID_KINDS = ("header", "port", "table", "text")


@dataclass
class Sentence:
    id: int
    kind: str
    text: str
    start_line: int
    end_line: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PortDecl:
    name: str
    direction: str
    width: int
    source_line: int

    def to_dict(self) -> dict:
        return asdict(self)


def is_table_row(line: str) -> bool:
    """判断一行是否属于 ASCII 表格（波形时序表 / kmap / 真值表 / 转移表）。"""

    s = line.strip()
    if not s:
        return False
    if PIPE_ROW.search(s) and BINARY_CONTENT.search(s):
        return True
    if TIME_ROW.match(s):
        return True
    if BINARY_ROW.match(s):
        return True
    if STATE_DIAGRAM_ROW.match(line):
        return True
    return False


def _split_prose(paragraph: str) -> list[str]:
    """把一个散文段落按句号/分号切成句。"""

    parts = re.split(r"(?<=[.;])\s+", paragraph.strip())
    return [p.strip() for p in parts if p.strip()]


def _absorb_table_headers(lines: list[str], kinds: list[str]) -> None:
    """把表格块前面紧邻的表头行并入表格，最多两行且必须是"不像完整句子"的短行。"""

    for idx, kind in enumerate(kinds):
        if kind != "table":
            continue
        if idx > 0 and kinds[idx - 1] == "table":
            continue  # 只处理每个表格块的首行
        absorbed = 0
        cursor = idx - 1
        while cursor >= 0 and absorbed < 2:
            if kinds[cursor] != "text":
                break
            stripped = lines[cursor].strip()
            if not stripped or stripped.endswith(".") or len(stripped.split()) > 10:
                break
            kinds[cursor] = "table"
            absorbed += 1
            cursor -= 1


def slice_prompt(text: str) -> tuple[list[Sentence], list[PortDecl]]:
    """切片题面。返回 (句列表, 端口声明列表)。"""

    lines = text.splitlines()
    has_bullet_ports = any(PORT_BULLET.match(line) for line in lines)
    kinds: list[str] = []
    ports: list[PortDecl] = []

    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            kinds.append("blank")
            continue
        port_match = PORT_BULLET.match(raw)
        # 有 bullet 端口时就不再从 ANSI 头抽：题面里可能嵌入示例代码（如 Prob104 的
        # full_module），否则会把示例模块的端口也算进来
        ansi_match = (
            PORT_ANSI.match(raw)
            if (not port_match and not has_bullet_ports)
            else None
        )
        if port_match:
            kinds.append("port")
            ports.append(
                PortDecl(
                    name=port_match.group(2),
                    direction=port_match.group(1).lower(),
                    width=int(port_match.group(3) or 1),
                    source_line=idx,
                )
            )
            continue
        if ansi_match:
            kinds.append("port")
            msb, lsb = ansi_match.group("msb"), ansi_match.group("lsb")
            width = 1
            if msb and lsb and msb.strip().isdigit() and lsb.strip().isdigit():
                width = abs(int(msb) - int(lsb)) + 1
            ports.append(
                PortDecl(
                    name=ansi_match.group("name"),
                    direction=ansi_match.group(1).lower(),
                    width=width,
                    source_line=idx,
                )
            )
            continue
        if ANSI_HEADER.match(raw):
            kinds.append("header")
            continue
        if is_table_row(stripped):
            kinds.append("table")
            continue
        kinds.append("text")

    _absorb_table_headers(lines, kinds)

    sentences: list[Sentence] = []
    idx = 0
    total = len(lines)
    while idx < total:
        if kinds[idx] == "blank":
            idx += 1
            continue

        if kinds[idx] == "port":
            start = idx
            while idx < total and kinds[idx] == "port":
                idx += 1
            block = "\n".join(lines[start:idx]).strip()
            sentences.append(
                Sentence(len(sentences), "port", block, start, idx - 1)
            )
            continue

        if kinds[idx] == "table":
            start = idx
            # 向前吸收表头（紧邻的非空 text 行，如 "time a b q"）
            while idx < total and (kinds[idx] == "table" or kinds[idx] == "text"):
                if kinds[idx] == "table":
                    idx += 1
                    continue
                # 只允许吸收一次表头：若后面还有 table 行则继续，否则停止
                if idx + 1 < total and kinds[idx + 1] == "table":
                    idx += 1
                    continue
                break
            block = "\n".join(lines[start:idx]).strip()
            sentences.append(
                Sentence(len(sentences), "table", block, start, idx - 1)
            )
            continue

        if kinds[idx] == "header":
            start = idx
            while idx < total and kinds[idx] == "header":
                idx += 1
            block = "\n".join(lines[start:idx]).strip()
            sentences.append(
                Sentence(len(sentences), "header", block, start, idx - 1)
            )
            continue

        # text：连续非空非特殊行成一个段，段内再切句
        start = idx
        while idx < total and kinds[idx] == "text":
            idx += 1
        paragraph = " ".join(line.strip() for line in lines[start:idx])
        for piece in _split_prose(paragraph):
            sentences.append(
                Sentence(len(sentences), "text", piece, start, idx - 1)
            )

    return sentences, ports
