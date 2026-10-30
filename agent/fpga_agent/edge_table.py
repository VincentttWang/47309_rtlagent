"""从题面的显式状态转移表确定性生成 one-hot FSM 的次态/输出逻辑。

只在题面同时满足以下条件时启用（否则返回 None，调用方回退到模型）：
  * 有 `state` 输入端口
  * 有 `*_next` 输出端口
  * 能解析出 one-hot 编码顺序
  * 能解析出 >= 3 条转移边
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

EDGE = re.compile(r"^\s*(\w+)\s*\(([^)]*)\)\s*--(.+?)-->\s*(\w+)\s*$", re.M)
PORT = re.compile(r"^\s*-\s*(input|output)\s+(\w+)(?:\s*\((\d+)\s*bits?\))?", re.M)
ENC_NAMES = re.compile(r"one-hot encoding is used:\s*\(([^)]+)\)", re.I)
ENC_PAIRS = re.compile(r"([0-9]+'[bB][01_]+)\s*\(\s*(\w+)\s*\)")


@dataclass(frozen=True)
class Fsm:
    ports: tuple[tuple[str, str, int], ...]
    index: dict[str, int]
    edges: tuple[tuple[str, str, str, str], ...]   # (src, dst, cond, out-annotations)
    width: int


def _port_width(raw: str | None) -> int:
    return int(raw) if raw else 1


def extract(prompt: str) -> Fsm | None:
    ports = tuple((d, n, _port_width(w)) for d, n, w in PORT.findall(prompt))
    if not ports:
        return None
    names: list[str] = []
    m = ENC_NAMES.search(prompt)
    if m:
        names = [s.strip() for s in m.group(1).split(",") if s.strip()]
    if not names:
        pairs = ENC_PAIRS.findall(prompt)
        if len(pairs) >= 3:
            ordered = sorted(pairs, key=lambda p: int(p[0].split("'")[1].strip("bB").replace("_", ""), 2))
            names = [p[1] for p in ordered]
    if len(names) < 3:
        return None
    index = {n: i for i, n in enumerate(names)}

    edges = []
    for src, outs, cond, dst in EDGE.findall(prompt):
        if src in index and dst in index:
            edges.append((src, dst, cond.strip(), outs.strip()))
    if len(edges) < 3:
        return None

    has_state = any(n == "state" for _, n, _ in ports)
    has_next = any(n.endswith("_next") for d, n, _ in ports if d == "output")
    if not (has_state and has_next):
        return None
    width = next((w for _, n, w in ports if n == "state"), len(names))
    return Fsm(ports, index, tuple(edges), width)


def _cond(text: str, signals: set[str]) -> str | None:
    if "always" in text.lower():
        return "1'b1"
    terms = []
    for part in re.split(r"[,&]| and ", text):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\w+)\s*=\s*([01])", part)
        if m:
            sig, val = m.group(1), m.group(2)
            if sig not in signals:
                return None if val == "1" else "1'b0"
            terms.append(sig if val == "1" else "~" + sig)
        elif re.fullmatch(r"[01]", part):
            terms.append("1'b1" if part == "1" else "1'b0")
        else:
            return None          # 不认识的写法交给模型
    if not terms:
        return "1'b1"
    if "1'b0" in terms:
        return "1'b0"
    return " & ".join(t for t in terms if t != "1'b1") or "1'b1"


def generate(fsm: Fsm, top: str = "TopModule") -> str | None:
    inputs = {n for d, n, _ in fsm.ports if d == "input"}
    outputs = [n for d, n, _ in fsm.ports if d == "output"]
    decl = []
    for d, n, w in fsm.ports:
        rng = "[%d:0] " % (w - 1) if w > 1 else ""
        decl.append("  %-6s %s%s" % (d, rng, n))

    body, used = [], set()
    for out in outputs:
        m = re.fullmatch(r"(\w+)_next", out)
        if not m:
            continue
        target = m.group(1)
        terms = []
        for src, dst, cond, _ in fsm.edges:
            if dst != target:
                continue
            c = _cond(cond, inputs)
            if c is None:
                return None
            if c == "1'b0":
                continue
            bits = "state[%d]" % fsm.index[src]
            terms.append(bits if c == "1'b1" else "%s & %s" % (bits, c))
        if terms:
            body.append("  assign %s = %s;" % (out, " | ".join(terms)))
            used.add(out)

    moore: dict[str, set[str]] = {}
    for src, dst_unused, cond_unused, outs in fsm.edges:
        for name in re.findall(r"(\w+)\s*=\s*1", outs):
            moore.setdefault(name, set()).add(src)
    for out in outputs:
        if out in used or out.endswith("_next") or out not in moore:
            continue
        srcs = sorted(moore[out], key=lambda s: fsm.index[s])
        body.append("  assign %s = %s;" % (out, " | ".join("state[%d]" % fsm.index[s] for s in srcs)))
        used.add(out)

    missing = [o for o in outputs if o not in used]
    if missing:
        return None             # 有输出没生成 -> 不完整，交给模型
    return "module %s (\n%s\n);\n%s\nendmodule\n" % (top, ",\n".join(decl), "\n".join(body))


def try_generate(prompt: str, top: str = "TopModule") -> str | None:
    fsm = extract(prompt)
    if fsm is None:
        return None
    return generate(fsm, top)
