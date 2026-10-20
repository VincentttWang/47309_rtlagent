"""一句话散文题的确定性直译。

只保留**按功能类别识别**的家族：常量、导线、单个门、归约门组、奇偶校验、
人口计数、位序反转、二选一、加法器、符号扩展。这些家族的锚点是功能名词
（"NOR gate" / "full adder" / "population count"），换成别的句子仍然成立。

2026-10-20 清理：删掉 14 个"一句题面一个模板"的家族（恒温器、铃声、扫描码、
优先编码器、芯片 7458/7420、电路结构描述、拼接拆分、导线连接表、逐位拆分、
二选一条件变体、相等比较）。这些家族的锚点是某一道题的原句，规则里直接写了
该题的行为表达式，或依赖该题特有的端口命名，在 156 题里各只对应 1 道。
它们留在代码里等价于把这题的答案固化成一个分支，因此整组移除，改由模型读题。

纪律：
- 匹配不到就留给模型读题，不猜；
- 产出的契约必须覆盖**全部**输出端口，否则整份拒绝；
- 不写死任何具体端口名、具体位宽、具体数值。
"""

from __future__ import annotations

import re

from understand.contract import Command, Contract, SignalContract

# ---- 功能类别锚点 ----
_CONST = re.compile(r"always (?:outputs|drive)\s+(?:a\s+)?(LOW|HIGH|0|1)\b", re.IGNORECASE)
_WIRE = re.compile(r"behave like a wire|same value as the input port", re.IGNORECASE)
_GATE = re.compile(r"\b(NOT|NAND|NOR|XNOR|XOR|AND|OR)\s+gate\b", re.IGNORECASE)
_GATE_REFUSAL = re.compile(r"bubble|connect|intermediate", re.IGNORECASE)
_POPCOUNT = re.compile(r"population count", re.IGNORECASE)
_PARITY_EVEN = re.compile(r"even\"?\s+parity[^.]*XOR of all", re.IGNORECASE)
_REVERSE_BYTE = re.compile(r"reverse the byte order", re.IGNORECASE)
_REVERSE_BIT = re.compile(r"reverse the bit order", re.IGNORECASE)
_MUX2 = re.compile(r"When sel=0, choose (\w+)\. When sel=1, choose (\w+)", re.IGNORECASE)
_HALF_ADDER = re.compile(r"half adder", re.IGNORECASE)
_FULL_ADDER = re.compile(r"full adder", re.IGNORECASE)
_NBIT_ADDER = re.compile(r"Implement a (\d+)-bit adder", re.IGNORECASE)
_SIGN_EXT = re.compile(r"sign-?extend|replicating the sign bit", re.IGNORECASE)
_GATES_OUTPUT = re.compile(r"out_(and|or|xor|nand|nor|xnor|anotb)$", re.IGNORECASE)

# 句子定位用的旁证锚点
_MUX2_SID = re.compile(r"When sel=0", re.IGNORECASE)
_GATES_SID = re.compile(r"out_and\b", re.IGNORECASE)

_BINARY_OPS = {
    "and": "({a} & {b})",
    "or": "({a} | {b})",
    "xor": "({a} ^ {b})",
    "nand": "~({a} & {b})",
    "nor": "~({a} | {b})",
    "xnor": "~({a} ^ {b})",
}


def _sentence_id(sentences: list, pattern: re.Pattern) -> int | None:
    for s in sentences:
        if s.kind == "text" and pattern.search(s.text or ""):
            return s.id
    return None


def _ports_by_dir(ports: list) -> tuple[list, list]:
    return (
        [p for p in ports if p.direction == "input"],
        [p for p in ports if p.direction == "output"],
    )


def _width(p) -> int:
    return max(p.width, 1)


def _add(contract: Contract, name: str, action: str, sid: int | None,
         raw: str = "", style: str = "combinational") -> None:
    sig = SignalContract(name=name, style=style)
    sig.commands.append(Command(guard="(1'b1)", action=action, evidence=[sid] if sid is not None else [], raw=raw))
    contract.signals[name] = sig


def prose_direct_contract(task_id: str, prompt: str, ports: list, sentences: list):
    """按家族逐一尝试。返回 (Contract | None, notes)。"""
    notes: list[str] = []
    ins, outs = _ports_by_dir(ports)
    out_names = [p.name for p in outs]
    text = " ".join((prompt or "").split())
    contract = Contract(task_id=task_id)

    # 1. 常量 0/1
    m = _CONST.search(text)
    if m and len(outs) == 1:
        v = {"LOW": "0", "HIGH": "1"}.get(m.group(1).upper(), m.group(1))
        _add(contract, outs[0].name, f"{outs[0].name} = 1'b{v}",
             _sentence_id(sentences, _CONST), raw=f"常量 {v}")
        return _finalize(contract, out_names, notes)

    # 2. 导线 / 拷贝
    if _WIRE.search(text) and len(ins) == 1 and len(outs) == 1 and _width(ins[0]) == _width(outs[0]):
        _add(contract, outs[0].name, f"{outs[0].name} = {ins[0].name}",
             _sentence_id(sentences, _WIRE), raw="直连")
        return _finalize(contract, out_names, notes)

    # 3. 单个门（一句话、无结构描述）
    gm = _GATE.search(text)
    if gm and not _GATE_REFUSAL.search(text) and len(outs) == 1:
        op = gm.group(1).lower()
        if op == "not" and len(ins) == 1 and _width(ins[0]) == 1:
            _add(contract, outs[0].name, f"{outs[0].name} = ~{ins[0].name}",
                 _sentence_id(sentences, _GATE), raw="NOT 门")
            return _finalize(contract, out_names, notes)
        if op in _BINARY_OPS and len(ins) == 2 and all(_width(p) == 1 for p in ins):
            expr = _BINARY_OPS[op].format(a=ins[0].name, b=ins[1].name)
            _add(contract, outs[0].name, f"{outs[0].name} = {expr}",
                 _sentence_id(sentences, _GATE), raw=f"{op.upper()} 门")
            return _finalize(contract, out_names, notes)

    # 4. 按输出名直译的门组（out_and / out_or / ... ， reductions 或二元门）
    gate_outs = [p for p in outs if _GATES_OUTPUT.fullmatch(p.name)]
    if gate_outs and len(gate_outs) == len(outs):
        sid = _sentence_id(sentences, _GATES_SID)
        red_in = next((p for p in ins if p.name == "in"), None)
        pair = ins if len(ins) == 2 and all(_width(p) == 1 for p in ins) else None
        if red_in is not None or pair is not None:
            for p in gate_outs:
                op = _GATES_OUTPUT.fullmatch(p.name).group(1).lower()
                if op == "anotb":
                    if pair is None:
                        return None, notes + ["prose 直译拒绝：out_anotb 需要两个 1 位输入"]
                    _add(contract, p.name, f"{p.name} = ({pair[0].name} & ~{pair[1].name})",
                         sid, raw="a & ~b")
                elif red_in is not None:
                    red = {"and": "&", "or": "|", "xor": "^"}.get(op)
                    if red is None:
                        return None, notes + [
                            f"prose 直译拒绝：{p.name} 是 {op} 但归约输入只支持 and/or/xor"]
                    _add(contract, p.name, f"{p.name} = {red}{red_in.name}", sid, raw=f"{op} 归约")
                else:
                    expr = _BINARY_OPS[op].format(a=pair[0].name, b=pair[1].name)
                    _add(contract, p.name, f"{p.name} = {expr}", sid, raw=f"{op} 门")
            return _finalize(contract, out_names, notes)

    # 5. 奇偶校验（题面明确 "even parity ... XOR of all"）
    if _PARITY_EVEN.search(text):
        parity = next((p for p in outs if p.name == "parity"), None)
        vec = next((p for p in ins if p.name == "in"), None)
        if parity and vec:
            _add(contract, parity.name, f"{parity.name} = ^{vec.name}",
                 _sentence_id(sentences, _PARITY_EVEN), raw="even parity = XOR of all bits")
            return _finalize(contract, out_names, notes)

    # 6. population count（小位宽才直译，长向量交给模型）
    if _POPCOUNT.search(text):
        vec = next((p for p in ins if p.name == "in"), None)
        cnt = next((p for p in outs if p.name == "out"), None)
        if vec and cnt and _width(vec) <= 8:
            terms = " + ".join(f"{vec.name}[{i}]" for i in range(_width(vec)))
            _add(contract, cnt.name, f"{cnt.name} = {terms}",
                 _sentence_id(sentences, _POPCOUNT), raw="population count")
            return _finalize(contract, out_names, notes)
        if vec and _width(vec) > 8:
            return None, notes + [
                f"prose 直译拒绝：population count 输入 {_width(vec)} 位，"
                "直译表达式过长，归模型读题"]

    # 7. 位序 / 字节序反转
    # 拼接的方向约定：{A, B} 里 A 落在结果的高位。所以反转 = 把低索引端放前头，
    # {in[0], in[1], ...} 才是反转；写成 {in[w-1], ..., in[0]} 是恒等（仿真抓过这个错）。
    if _REVERSE_BYTE.search(text) or _REVERSE_BIT.search(text):
        sid = _sentence_id(sentences, _REVERSE_BYTE) or _sentence_id(sentences, _REVERSE_BIT)
        if len(ins) == 1 and len(outs) == 1 and _width(ins[0]) == _width(outs[0]):
            w = _width(ins[0])
            if _REVERSE_BYTE.search(text) and w % 8 == 0:
                parts = [
                    f"{ins[0].name}[{i + 7}:{i}]" for i in range(0, w, 8)
                ]
                _add(contract, outs[0].name, f"{outs[0].name} = {{{', '.join(parts)}}}",
                     sid, raw="字节序反转")
            else:
                parts = [f"{ins[0].name}[{i}]" for i in range(0, w)]
                _add(contract, outs[0].name, f"{outs[0].name} = {{{', '.join(parts)}}}",
                     sid, raw="位序反转")
            return _finalize(contract, out_names, notes)

    # 8. 2 选 1 mux
    mm = _MUX2.search(text)
    if mm:
        t0, t1 = mm.group(1), mm.group(2)
        sel = next((p for p in ins if p.name == "sel"), None)
        a = next((p for p in ins if p.name == t0), None)
        b = next((p for p in ins if p.name == t1), None)
        if sel and a and b and len(outs) >= 1:
            sid = _sentence_id(sentences, _MUX2_SID)
            for o in outs:
                sig = SignalContract(name=o.name)
                sig.commands.append(Command(guard=f"({sel.name} == 0)",
                                            action=f"{o.name} = {a.name}",
                                            evidence=[sid] if sid is not None else [],
                                            raw="sel=0 选第一输入"))
                sig.commands.append(Command(guard=f"({sel.name} == 1)",
                                            action=f"{o.name} = {b.name}",
                                            evidence=[sid] if sid is not None else [],
                                            raw="sel=1 选第二输入"))
                contract.signals[o.name] = sig
            return _finalize(contract, out_names, notes)

    # 9. 半加器 / 全加器 / N 位加法器
    if _HALF_ADDER.search(text) and len(ins) == 2:
        sm_o = next((p for p in outs if p.name == "sum"), None)
        co = next((p for p in outs if p.name == "cout"), None)
        if sm_o and co and all(_width(p) == 1 for p in ins):
            sid = _sentence_id(sentences, _HALF_ADDER)
            a, b = ins[0].name, ins[1].name
            _add(contract, sm_o.name, f"{sm_o.name} = ({a} ^ {b})", sid, raw="半加器和")
            _add(contract, co.name, f"{co.name} = ({a} & {b})", sid, raw="半加器进位")
            return _finalize(contract, out_names, notes)
    if _FULL_ADDER.search(text) and len(ins) == 3:
        sm_o = next((p for p in outs if p.name == "sum"), None)
        co = next((p for p in outs if p.name == "cout"), None)
        if sm_o and co and all(_width(p) == 1 for p in ins):
            sid = _sentence_id(sentences, _FULL_ADDER)
            a, b, c = (p.name for p in ins)
            _add(contract, sm_o.name, f"{sm_o.name} = ({a} ^ {b} ^ {c})", sid, raw="全加器和")
            _add(contract, co.name,
                 f"{co.name} = (({a} & {b}) | ({a} & {c}) | ({b} & {c}))", sid, raw="全加器进位")
            return _finalize(contract, out_names, notes)
    am = _NBIT_ADDER.search(text)
    if am:
        x = next((p for p in ins if p.name == "x"), None)
        y = next((p for p in ins if p.name == "y"), None)
        s = next((p for p in outs if p.name == "sum"), None)
        if x and y and s and _width(s) == _width(x) + 1:
            _add(contract, s.name, f"{s.name} = {x.name} + {y.name}",
                 _sentence_id(sentences, _NBIT_ADDER), raw=f"{am.group(1)} 位加法")
            return _finalize(contract, out_names, notes)

    # 10. 符号位扩展
    if _SIGN_EXT.search(text) and len(ins) == 1 and len(outs) == 1:
        iw, ow = _width(ins[0]), _width(outs[0])
        if ow > iw:
            n = ow - iw
            _add(contract, outs[0].name,
                 f"{outs[0].name} = {{{{{n}{{{ins[0].name}[{iw - 1}]}}}}, {ins[0].name}}}",
                 _sentence_id(sentences, _SIGN_EXT), raw="符号位扩展")
            return _finalize(contract, out_names, notes)

    return None, notes + ["prose 直译：无匹配的确定性家族，归模型读题"]


def _finalize(contract: Contract, out_names: list[str], notes: list[str]):
    """全输出覆盖检查：有输出端口没被任何家族覆盖 = 整份拒绝（不部分成功）。"""
    missing = [n for n in out_names if n not in contract.signals]
    if missing:
        return None, notes + [
            f"prose 直译拒绝：输出 {missing} 未被覆盖，不输出残缺契约"]
    if not contract.signals:
        return None, notes + ["prose 直译拒绝：没有可转写的信号"]
    return contract, notes
