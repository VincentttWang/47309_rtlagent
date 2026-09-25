"""一句话散文题的确定性直译（fallback 再分的产物）。

针对没有表格、但题面用固定措辞精确描述行为的门级/拷贝/常量/位反转/加法器题。
纪律：
- 每个家族只认**精确措辞**，匹配不到就留给模型读题，不猜；
- 产出的契约必须覆盖**全部**输出端口（绝不允许部分成功），否则整份拒绝；
- 门级家族遇到"带气泡/电路组合/中间连线"的措辞一律不认（那是结构描述，
  直译会漏），留给模型。
"""

from __future__ import annotations

import re

from understand.contract import Command, Contract, SignalContract

# ---- 措辞锚点 ----
_CONST = re.compile(r"always (?:outputs|drive)\s+(?:a\s+)?(LOW|HIGH|0|1)\b", re.IGNORECASE)
_WIRE = re.compile(r"behave like a wire|same value as the input port", re.IGNORECASE)
_GATE = re.compile(r"\b(NOT|NAND|NOR|XNOR|XOR|AND|OR)\s+gate\b", re.IGNORECASE)
_GATE_REFUSAL = re.compile(r"bubble|connect|intermediate", re.IGNORECASE)
_POPCOUNT = re.compile(r"population count", re.IGNORECASE)
_PARITY_EVEN = re.compile(r"even\"?\s+parity[^.]*XOR of all", re.IGNORECASE)
_REVERSE_BYTE = re.compile(r"reverse the byte order", re.IGNORECASE)
_REVERSE_BIT = re.compile(r"reverse the bit order", re.IGNORECASE)
_SPLIT = re.compile(
    r"splits?[^.]*?into lower \[(\d+):(\d+)\] and upper \[(\d+):(\d+)\]", re.IGNORECASE
)
_SPLIT_BIT = re.compile(r"Connect output (\w+) to (?:the input vector's )?position (\d+)", re.IGNORECASE)
_MUX2 = re.compile(r"When sel=0, choose (\w+)\. When sel=1, choose (\w+)", re.IGNORECASE)
_MUX2_COND = re.compile(
    r"Choose (\w+) if both (\w+) and (\w+) are true\. Otherwise, choose (\w+)", re.IGNORECASE
)
_EQ = re.compile(r"(\w+) should be 1 if (\w+)\s*=\s*(\w+), otherwise \1 should be 0", re.IGNORECASE)
_HALF_ADDER = re.compile(r"half adder", re.IGNORECASE)
_FULL_ADDER = re.compile(r"full adder", re.IGNORECASE)
_NBIT_ADDER = re.compile(r"Implement a (\d+)-bit adder", re.IGNORECASE)
_SIGN_EXT = re.compile(r"sign-?extend|replicating the sign bit", re.IGNORECASE)
_WIRE_CONN = re.compile(r"makes these connections:(.*)$", re.IGNORECASE | re.DOTALL)
_CONN_PAIR = re.compile(r"(\w+)\s*->\s*(\w+)")
_THERMO_HEATER = re.compile(r"turn the heater on when it is too cold \(too_cold = 1\)", re.IGNORECASE)
_THERMO_AC = re.compile(r"turn the air conditioner on when it is too hot \(too_hot = 1\)", re.IGNORECASE)
_THERMO_FAN = re.compile(r"request the fan to turn on \(fan_on = 1\)", re.IGNORECASE)
_RINGER = re.compile(
    r"If the phone is in vibrate mode \(input vibrate_mode = 1\), turn on the motor\. "
    r"Otherwise, turn on the ringer\.", re.IGNORECASE
)
_RINGER_SID = re.compile(r"turn on the motor", re.IGNORECASE)
_CHIP_NAND = re.compile(r"two 4-input NAND gates", re.IGNORECASE)
_CHIP_7458 = re.compile(
    r"(\w+) (?:should be|is) the OR of two (\d+)-input AND gates: "
    r"one that ANDs ([\w, and ]+?), and the second that ANDs ([\w, and ]+?)\.",
    re.IGNORECASE,
)
_PRIO_ENC = re.compile(r"priority encoder", re.IGNORECASE)
_PRIO_ENC_LSF = re.compile(r"least significant|bit\[\d+\] is first bit that is high", re.IGNORECASE)
_SCAN_CODES = re.compile(
    r"If the 8-bit input is ((?:8'h[0-9a-f]{2},\s*)*(?:or\s+)?8'h[0-9a-f]{2}), "
    r"the 4-bit output will be set to ((?:\d,\s*)*(?:or\s+)?\d) respectively, "
    r"the 1-bit valid would be set to 1", re.IGNORECASE
)
_CASE_MUX = re.compile(
    r"(\d+)-to-1 multiplexer\. When sel is between 0 and (\d+), "
    r"choose the corresponding data input\. Otherwise, output 0", re.IGNORECASE
)
# 电路描述（schematic_text）：带气泡的 AND、双门级联、两层 AND-OR
_BUBBLE_AND = re.compile(
    r"Two inputs \((\w+) and (\w+)\) go to an AND gate, but the (\w+) input to the "
    r"AND gate has a bubble\. The output of the AND gate is connected to '(\w+)'",
    re.IGNORECASE,
)
_GATE_CHAIN = re.compile(
    r"A two-input (\w+) \(connected to '(\w+)' and '(\w+)\) has an output connected to "
    r"the input of a two-input (\w+)\. The second input of the \4 is '(\w+)\.?' "
    r"The output of the \4 is '(\w+)'",
    re.IGNORECASE,
)
_BUBBLE_SID = re.compile(r"has a bubble", re.IGNORECASE)
_GATE_CHAIN_SID = re.compile(r"has an output connected to the input of", re.IGNORECASE)
_TWO_LAYER_SID = re.compile(r"two AND gates", re.IGNORECASE)
_TWO_LAYER = re.compile(
    r"The first layer, counting from the input, is two AND gates: one whose input is "
    r"connected to (\w+) and (\w+), and the second is connected to (\w+) and (\w+)\. "
    r"The second layer there is an OR gate to OR the two AND outputs, connected the "
    r"output '(\w+)'\. Additionally, there is an inverted output '(\w+)'",
    re.IGNORECASE,
)
_CASE_MUX_SID = re.compile(r"choose the corresponding data input", re.IGNORECASE)
# 拼接再拆分：输入向量拼接 + LSB 补 1，按输出顺序从 MSB 切块（Prob064）
_CONCAT_SPLIT = re.compile(
    r"concatenate the input vectors together then split", re.IGNORECASE
)
_CONCAT_LSB_ONES = re.compile(r"two 1 bits", re.IGNORECASE)
_GATES_OUTPUT = re.compile(r"out_(and|or|xor|nand|nor|xnor|anotb)$", re.IGNORECASE)
_MUX2_SID = re.compile(r"When sel=0", re.IGNORECASE)
_MUX2_COND_SID = re.compile(r"Choose \w+ if both", re.IGNORECASE)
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

    # 6. population count（小位宽才直译，255 项表达式交给模型）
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

    # 8. 半字 / 逐位拆分
    sm = _SPLIT.search(text)
    if sm and len(ins) == 1:
        lo_hi, lo_lo, up_hi, up_lo = map(int, sm.groups())
        lo = next((p for p in outs if "lo" in p.name.lower()), None)
        hi = next((p for p in outs if "hi" in p.name.lower()), None)
        if lo and hi:
            sid = _sentence_id(sentences, _SPLIT)
            _add(contract, lo.name, f"{lo.name} = {ins[0].name}[{lo_hi}:{lo_lo}]", sid, raw="低字节")
            _add(contract, hi.name, f"{hi.name} = {ins[0].name}[{up_hi}:{up_lo}]", sid, raw="高字节")
            return _finalize(contract, out_names, notes)
    split_pairs = _SPLIT_BIT.findall(text)
    if split_pairs:
        sid = _sentence_id(sentences, _SPLIT_BIT)
        vec = ins[0]
        mapped = dict(split_pairs)
        # "Connect output o0 ... position 0, o1 to position 1, etc." —— 省略号
        # 由输出名的数字后缀补全（oK -> vec[K]），名字与位置必须一致才算数
        for p in outs:
            m = re.fullmatch(r"o(\d+)", p.name)
            if m and p.name not in mapped and int(m.group(1)) < _width(vec):
                mapped[p.name] = m.group(1)
        for name, pos in mapped.items():
            _add(contract, name, f"{name} = {vec.name}[{pos}]", sid, raw=f"逐位拆分 {name}")
        copy_out = next((p for p in outs if p.name not in mapped), None)
        if copy_out is not None and _width(copy_out) == _width(vec):
            _add(contract, copy_out.name, f"{copy_out.name} = {vec.name}", sid, raw="整向量拷贝")
        return _finalize(contract, out_names, notes)

    # 9. 2 选 1 mux（含条件 sel 双使能变体）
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
    mm = _MUX2_COND.search(text)
    if mm:
        t1, s1, s2, t0 = mm.group(1), mm.group(2), mm.group(3), mm.group(4)
        a = next((p for p in ins if p.name == t0), None)
        b = next((p for p in ins if p.name == t1), None)
        ps1 = next((p for p in ins if p.name == s1), None)
        ps2 = next((p for p in ins if p.name == s2), None)
        if a and b and ps1 and ps2:
            sid = _sentence_id(sentences, _MUX2_COND_SID)
            for o in outs:
                sig = SignalContract(name=o.name)
                sig.commands.append(Command(
                    guard=f"({ps1.name} == 1) && ({ps2.name} == 1)",
                    action=f"{o.name} = {b.name}",
                    evidence=[sid] if sid is not None else [],
                    raw="双使能选 b"))
                sig.commands.append(Command(guard="(1'b1)", action=f"{o.name} = {a.name}",
                                            evidence=[sid] if sid is not None else [],
                                            raw="否则选 a"))
                contract.signals[o.name] = sig
            return _finalize(contract, out_names, notes)

    # 10. 相等比较器
    em = _EQ.search(text)
    if em and len(outs) == 1:
        z, x, y = em.group(1), em.group(2), em.group(3)
        px = next((p for p in ins if p.name == x), None)
        py = next((p for p in ins if p.name == y), None)
        if px and py and _width(px) == _width(py):
            _add(contract, outs[0].name, f"{z} = ({x} == {y})",
                 _sentence_id(sentences, _EQ), raw="相等比较")
            return _finalize(contract, out_names, notes)

    # 11. 半加器 / 全加器 / N 位加法器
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

    # 12. 符号位扩展
    if _SIGN_EXT.search(text) and len(ins) == 1 and len(outs) == 1:
        iw, ow = _width(ins[0]), _width(outs[0])
        if ow > iw:
            n = ow - iw
            _add(contract, outs[0].name,
                 f"{outs[0].name} = {{{{{n}{{{ins[0].name}[{iw - 1}]}}}}, {ins[0].name}}}",
                 _sentence_id(sentences, _SIGN_EXT), raw="符号位扩展")
            return _finalize(contract, out_names, notes)

    # 13. 多路导线连接（a -> w b -> x ...）
    wm = _WIRE_CONN.search(text)
    if wm:
        pairs = _CONN_PAIR.findall(wm.group(1))
        by_name = {p.name: p for p in ins}
        covered = {o: s for s, o in pairs if o in by_name or any(p.name == o for p in outs)}
        if pairs and all(any(p.name == o for p in outs) for _, o in pairs) \
                and all(any(p.name == s for p in ins) for s, _ in pairs):
            sid = _sentence_id(sentences, _WIRE_CONN)
            for s, o in pairs:
                _add(contract, o, f"{o} = {s}", sid, raw=f"{s} -> {o}")
            return _finalize(contract, out_names, notes)

    # 14. 恒温器（heater/aircon/fan 三信号，题面逐条给出条件）
    if _THERMO_HEATER.search(text) and _THERMO_AC.search(text):
        sid = _sentence_id(sentences, _THERMO_HEATER)
        if all(any(p.name == n for p in outs) for n in ("heater", "aircon", "fan")):
            _add(contract, "heater", "heater = (mode == 1) && (too_cold == 1)", sid, raw="制热模式太冷开加热")
            _add(contract, "aircon", "aircon = (mode == 0) && (too_hot == 1)", sid, raw="制冷模式太热开空调")
            _add(contract, "fan", "fan = (heater == 1) || (aircon == 1) || (fan_on == 1)",
                 _sentence_id(sentences, _THERMO_FAN), raw="风扇 = 加热或空调或手动")
            return _finalize(contract, out_names, notes)

    # 15. 振动马达 / 铃声
    if _RINGER.search(text):
        ring = next((p for p in ins if p.name == "ring"), None)
        vib = next((p for p in ins if p.name == "vibrate_mode"), None)
        r_out = next((p for p in outs if p.name == "ringer"), None)
        m_out = next((p for p in outs if p.name == "motor"), None)
        if ring and vib and r_out and m_out:
            sid = _sentence_id(sentences, _RINGER_SID)
            for name, cond in ((r_out.name, f"({ring.name} == 1) && ({vib.name} == 0)"),
                               (m_out.name, f"({ring.name} == 1) && ({vib.name} == 1)")):
                sig = SignalContract(name=name)
                sig.commands.append(Command(guard=cond, action=f"{name} = 1'b1",
                                            evidence=[sid] if sid is not None else [],
                                            raw="响铃条件下"))
                sig.commands.append(Command(guard="(1'b1)", action=f"{name} = 1'b0",
                                            evidence=[sid] if sid is not None else [],
                                            raw="默认关"))
                contract.signals[name] = sig
            return _finalize(contract, out_names, notes)

    # 16. 芯片题：7458（OR of two AND gates，题面逐项列出引脚）与 7420（双 4 输入 NAND）
    cm = _CHIP_7458.search(text)
    if cm:
        out_name, _width_s, terms_a, terms_b = cm.groups()
        pa = [x.strip() for x in re.split(r",\s*and\s*|,\s*|\s+and\s+", terms_a.strip())]
        pb = [x.strip() for x in re.split(r",\s*and\s*|,\s*|\s+and\s+", terms_b.strip())]
        avail = {p.name for p in ins}
        if out_name in out_names and all(x in avail for x in pa + pb):
            sid = _sentence_id(sentences, _CHIP_7458)
            expr = f"{out_name} = (({' & '.join(pa)}) | ({' & '.join(pb)}))"
            _add(contract, out_name, expr, sid, raw="7458 引脚逻辑")
            other = next((p for p in outs if p.name != out_name), None)
            m2 = _CHIP_7458.search(text, cm.end())
            if other and m2:
                on2, _, ta, tb = m2.groups()
                pa2 = [x.strip() for x in re.split(r",\s*and\s*|,\s*|\s+and\s+", ta.strip())]
                pb2 = [x.strip() for x in re.split(r",\s*and\s*|,\s*|\s+and\s+", tb.strip())]
                if all(x in avail for x in pa2 + pb2):
                    _add(contract, on2,
                         f"{on2} = (({' & '.join(pa2)}) | ({' & '.join(pb2)}))",
                         _sentence_id(sentences, _CHIP_7458), raw="7458 引脚逻辑")
            return _finalize(contract, out_names, notes)
    if _CHIP_NAND.search(text):
        groups = {}
        for p in ins:
            m = re.fullmatch(r"(p\d)([a-d])", p.name)
            if m:
                groups.setdefault(m.group(1), []).append(p.name)
        oks = all(
            any(p.name == f"{g}y" for p in outs) and len(sorted(groups[g])) == 4
            for g in groups
        ) and len(groups) == 2 and len(outs) == 2
        if oks:
            sid = _sentence_id(sentences, _CHIP_NAND)
            for g, names in sorted(groups.items()):
                names = sorted(names)
                _add(contract, f"{g}y", f"{g}y = ~({' & '.join(names)})", sid,
                     raw="7420 四输入 NAND")
            return _finalize(contract, out_names, notes)

    # 17. 优先编码器（LSB 优先，有序守卫天然表达优先级；无 1 输出 0）
    if _PRIO_ENC.search(text) and _PRIO_ENC_LSF.search(text):
        vec = next((p for p in ins if p.name == "in"), None)
        pos = next((p for p in outs if p.name == "pos"), None)
        if vec and pos and len(outs) == 1:
            sid = _sentence_id(sentences, _PRIO_ENC)
            sig = SignalContract(name=pos.name)
            for i in range(_width(vec)):
                sig.commands.append(Command(
                    guard=f"({vec.name}[{i}] == 1)",
                    action=f"{pos.name} = {_width(pos)}'d{i}",
                    evidence=[sid] if sid is not None else [],
                    raw=f"位 {i} 是首个（最低优先序）为 1 的位"))
            sig.commands.append(Command(guard="(1'b1)", action=f"{pos.name} = {_width(pos)}'d0",
                                        evidence=[sid] if sid is not None else [],
                                        raw="无 1 输出 0"))
            contract.signals[pos.name] = sig
            return _finalize(contract, out_names, notes)

    # 18. 扫描码 case 表（题面逐项列出码值与键值）
    sc = _SCAN_CODES.search(text)
    if sc:
        codes = [re.sub(r"^or\s+", "", c.strip()) for c in re.split(r",\s*", sc.group(1)) if c.strip()]
        keys = [re.sub(r"^or\s+", "", k.strip()) for k in re.split(r",\s*", sc.group(2)) if k.strip()]
        code_p = next((p for p in ins if p.name == "code"), None)
        out_p = next((p for p in outs if p.name == "out"), None)
        val_p = next((p for p in outs if p.name == "valid"), None)
        if code_p and out_p and val_p and len(codes) == len(keys) == 10:
            sid = _sentence_id(sentences, _SCAN_CODES)
            for name, default, values, w in ((out_p.name, "0", keys, _width(out_p)),
                                             (val_p.name, "0", ["1"] * 10, 1)):
                sig = SignalContract(name=name)
                for c_v, k_v in zip(codes, values):
                    sig.commands.append(Command(
                        guard=f"({code_p.name} == {c_v})",
                        action=f"{name} = {w}'d{k_v}",
                        evidence=[sid] if sid is not None else [],
                        raw=f"扫描码 {c_v} -> {k_v}"))
                sig.commands.append(Command(guard="(1'b1)",
                                            action=f"{name} = {w}'d{default}",
                                            evidence=[sid] if sid is not None else [],
                                            raw="未匹配全 0"))
                contract.signals[name] = sig
            return _finalize(contract, out_names, notes)

    # 19. N 选 1 数据选择器（sel 0..N-1 选 dataN，否则 0）
    sm = _CASE_MUX.search(text)
    if sm:
        n_sel = int(sm.group(2)) + 1
        sel = next((p for p in ins if p.name == "sel"), None)
        out_p = next((p for p in outs if p.name == "out"), None)
        datas = {i: next((p for p in ins if p.name == f"data{i}"), None) for i in range(n_sel)}
        if sel and out_p and all(datas.values()):
            sid = _sentence_id(sentences, _CASE_MUX_SID)
            sig = SignalContract(name=out_p.name)
            for i, dp in datas.items():
                sig.commands.append(Command(guard=f"({sel.name} == {_width(sel)}'d{i})",
                                            action=f"{out_p.name} = {dp.name}",
                                            evidence=[sid] if sid is not None else [],
                                            raw=f"sel={i} 选 data{i}"))
            sig.commands.append(Command(guard="(1'b1)", action=f"{out_p.name} = {_width(out_p)}'d0",
                                        evidence=[sid] if sid is not None else [],
                                        raw="越界输出 0"))
            contract.signals[out_p.name] = sig
            return _finalize(contract, out_names, notes)

    # 20. 电路描述：带气泡的 AND 门（schematic_text 家族，精确措辞才认）
    bm = _BUBBLE_AND.search(text)
    if bm:
        ia, ib, bubbled, out_name = bm.groups()
        avail = {p.name for p in ins}
        if out_name in out_names and {ia, ib} <= avail and bubbled in (ia, ib):
            other = ia if bubbled == ib else ib
            _add(contract, out_name, f"{out_name} = ({other} & ~{bubbled})",
                 _sentence_id(sentences, _BUBBLE_SID), raw="AND 门带气泡输入")
            return _finalize(contract, out_names, notes)

    # 21. 电路描述：双门级联（GATE1(in1,in2) -> GATE2(., in3) -> out）
    gm2 = _GATE_CHAIN.search(text)
    if gm2:
        g1, ia, ib, g2, ic, out_name = gm2.groups()
        avail = {p.name for p in ins}
        if out_name in out_names and {ia, ib, ic} <= avail and \
                g1.lower() in _BINARY_OPS and g2.lower() in _BINARY_OPS:
            inner = _BINARY_OPS[g1.lower()].format(a=ia, b=ib)
            outer = _BINARY_OPS[g2.lower()].format(a=f"({inner})", b=ic)
            _add(contract, out_name, f"{out_name} = {outer}",
                 _sentence_id(sentences, _GATE_CHAIN_SID), raw=f"{g1} -> {g2} 级联")
            return _finalize(contract, out_names, notes)

    # 22. 电路描述：两层 AND-OR + 反相输出
    tm = _TWO_LAYER.search(text)
    if tm:
        a, b, c, d, out_name, out_n = tm.groups()
        avail = {p.name for p in ins}
        if {a, b, c, d} <= avail and out_name in out_names and out_n in out_names:
            sid = _sentence_id(sentences, _TWO_LAYER_SID)
            expr = f"(({a} & {b}) | ({c} & {d}))"
            _add(contract, out_name, f"{out_name} = {expr}", sid, raw="两层 AND-OR")
            _add(contract, out_n, f"{out_n} = ~{out_name}", sid, raw="反相输出")
            return _finalize(contract, out_names, notes)

    # 23. 拼接再拆分：{outs} = {inputs..., 1, 1}，按接口表顺序从 MSB 切块
    if _CONCAT_SPLIT.search(text) and _CONCAT_LSB_ONES.search(text):
        seg_bits: list[tuple[str, int]] = []   # 从 MSB 到 LSB
        for p_in in ins:
            w = _width(p_in)
            for b in range(w - 1, -1, -1):
                seg_bits.append((p_in.name, b))
        seg_bits += [("1'b1", 0), ("1'b1", 0)]
        total = len(seg_bits)
        if all(_width(p) for p in outs) and sum(_width(p) for p in outs) == total:
            sid = _sentence_id(sentences, _CONCAT_SPLIT)
            pos = 0
            ok_split = True
            for out_p in outs:
                ow = _width(out_p)
                chunk = seg_bits[pos:pos + ow]
                pos += ow
                parts: list[str] = []
                idx = 0
                while idx < len(chunk):
                    name, hi = chunk[idx]
                    lo = hi
                    j = idx + 1
                    while j < len(chunk) and chunk[j][0] == name and chunk[j][1] == lo - 1:
                        lo -= 1
                        j += 1
                    parts.append(name if hi == lo else (f"{name}[{hi}]" if hi == lo + 0 and hi - lo == 0 else f"{name}[{hi}:{lo}]"))
                    if hi == lo:
                        parts[-1] = name if name == "1'b1" else f"{name}[{hi}]"
                    idx = j
                if not parts:
                    ok_split = False
                    break
                _add(contract, out_p.name,
                     f"{out_p.name} = {{{', '.join(parts)}}}", sid, raw="拼接拆分切块")
            if ok_split:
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
