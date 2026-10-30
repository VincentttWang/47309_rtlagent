"""把题面里的真值表 / 卡诺图确定性地转成组合逻辑（SOP）。

只在能完整覆盖全部输入输出时启用；任何解析不确定都返回 None，调用方回退模型。
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

PORT = re.compile(r"^\s*-\s*(input|output)\s+(\w+)(?:\s*\((\d+)\s*bits?\))?", re.M)
TT_HEADER = re.compile(r"^\s*(\w+)\s*(\|\s*\w+\s*)+$")
TT_ROW = re.compile(r"^\s*([01xX])(\s*\|\s*[01xX])+\s*$")
KM_HEAD = re.compile(r"^\s*(\w{1,4})\s+((?:[01]{1,4}\s+)+[01]{1,4})\s*$")
KM_ROW = re.compile(r"^\s*([01]{1,4})\s*\|(.*)\|\s*$")


@dataclass(frozen=True)
class Table:
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    rows: tuple[tuple[int, tuple[int, ...]], ...]   # (input index, per-output bits)


def _ports(prompt):
    return [(d, n, int(w) if w else 1) for d, n, w in PORT.findall(prompt)]


def _from_truth_table(prompt, ports):
    lines = prompt.splitlines()
    for i, line in enumerate(lines):
        if not TT_HEADER.match(line) or "|" not in line:
            continue
        names = [s.strip() for s in line.split("|")]
        rows, j = [], i + 1
        while j < len(lines) and TT_ROW.match(lines[j]):
            vals = [s.strip() for s in lines[j].split("|")]
            if len(vals) != len(names):
                break
            rows.append(vals)
            j += 1
        if len(rows) < 4:
            continue
        outs = [n for d, n, _ in ports if d == "output" and n in names]
        ins = [n for d, n, _ in ports if d == "input" and n in names]
        if not outs or len(ins) + len(outs) != len(names):
            continue
        idx = {n: k for k, n in enumerate(ins)}
        rec = []
        for vals in rows:
            bit = 0
            for n, v in zip(ins, vals[:len(ins)]):
                if v in "xX":
                    bit = -1
                    break
                bit = (bit << 1) | int(v)
            if bit < 0:
                continue
            outs_bits = tuple(1 if vals[len(ins) + k].strip() == "1" else 0 for k in range(len(outs)))
            rec.append((bit, outs_bits))
        if len({b for b, _ in rec}) == len(rec) and len(rec) >= 4:
            return Table(tuple(ins), tuple(outs), tuple(rec))
    return None


def _gray_to_int(label: str) -> int:
    """K-map 行列标号本身就是输入位的取值序列（已按 Gray 排列），直接按二进制解释。"""
    return int(label, 2)


def _from_kmap(prompt, ports):
    lines = prompt.splitlines()
    ins = [n for d, n, w in ports if d == "input" and w == 1]
    outs = [n for d, n, w in ports if d == "output" and w == 1]
    if not outs or not (2 <= len(ins) <= 4):
        return None
    for i, line in enumerate(lines):
        m = KM_HEAD.match(line)
        if not m or i == 0:
            continue
        row_vars = m.group(1)
        col_labels = m.group(2).split()
        col_vars = lines[i - 1].strip()
        if not col_vars.isalpha() or len(col_vars) + len(row_vars) != len(ins):
            continue
        if set(row_vars) | set(col_vars) != set(ins):
            continue
        cells, j = [], i + 1
        while j < len(lines) and KM_ROW.match(lines[j]):
            cells.append(KM_ROW.match(lines[j]).groups())
            j += 1
        if len(cells) != (1 << len(row_vars)):
            continue
        rows = []
        ok = True
        for row_label, body in cells:
            vals = [c.strip() for c in body.split("|") if c.strip()]
            if len(vals) != len(col_labels):
                ok = False
                break
            for col_label, v in zip(col_labels, vals):
                if v not in "01":
                    continue
                bits = {}
                for k, ch in enumerate(col_vars):
                    bits[ch] = int(col_label[k])
                for k, ch in enumerate(row_vars):
                    bits[ch] = int(row_label[k])
                idx = 0
                for n in ins:
                    idx = (idx << 1) | bits[n]
                rows.append((idx, (1 if v == "1" else 0,)))
        if ok and len(rows) >= 4:
            return Table(tuple(ins), tuple(outs), tuple(rows))
    return None


def extract(prompt: str) -> Table | None:
    ports = _ports(prompt)
    if not ports:
        return None
    return _from_truth_table(prompt, ports) or _from_kmap(prompt, ports)


def _term(bits: int, names: tuple[str, ...]) -> str:
    lits = []
    for k, n in enumerate(names):
        shift = len(names) - 1 - k
        lits.append(n if (bits >> shift) & 1 else "~" + n)
    return " & ".join(lits)


def generate(table: Table, top: str = "TopModule", ports=None) -> str | None:
    if not table.outputs:
        return None
    decl = []
    for name in table.inputs:
        decl.append("  input  %s" % name)
    for name in table.outputs:
        decl.append("  output %s" % name)
    body = []
    for k, out in enumerate(table.outputs):
        terms = [_term(b, table.inputs) for b, bits in table.rows if bits[k]]
        body.append("  assign %s = %s;" % (out, " | ".join(terms) if terms else "1'b0"))
    return "module %s (\n%s\n);\n%s\nendmodule\n" % (top, ",\n".join(decl), "\n".join(body))


def try_generate(prompt: str, top: str = "TopModule") -> str | None:
    t = extract(prompt)
    if t is None:
        return None
    return generate(t, top)
