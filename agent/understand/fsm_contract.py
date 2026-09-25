"""FSM 契约生成：从 fsm_structure 的转移明细生成行为契约。零 token。

纪律（沿用读题模块的硬规矩）：
- 只做**题面已有信息的确定性转写**：不猜状态编码、不猜复位状态、不猜输出默认值。
  缺信息就整份拒绝并留痕，绝不输出残缺契约（"绝不允许部分成功"）。
- 生成后做结构自证（转移条数守恒、同状态同条件不指向不同次态、Moore 输出
  要么全标要么全不标），自证不过整份拒绝。
- 拒绝理由进 notes，出现在报告里，不会被误读成"不需要输出"。

三类题面形态与处理：
1. 完整时序 FSM（有 clk、状态是内部寄存器）：状态用符号守卫 `state == A`，
   编码留给写码步自选；数字状态名（Prob121 的 000/001/...）按位串字面量转写。
2. 组合式子问题（state / y 是输入端口，求 next_state / Y1 / Y0 / 输出）：
   编码必须能从题面确定（显式映射 A=4'b0001、逐对映射 000001(A)、
   序列映射 000,001,...,101 for states A..F、下标映射 state[0]..对应 S0..），
   拿不到映射就拒绝。题面明说 state 可多热（Prob143）时按位拆分目标位。
3. 误报：转移表实为真值表（Prob108/124，表头含 "next state" 输出列）——
   由 tables.py 的分类修正解决，不进本模块。
"""

from __future__ import annotations

import re

from understand.contract import Command, Contract, SignalContract

# 无条件转移的写法（Prob150 的 "--(always go to next cycle)-->"）
_UNCONDITIONAL = re.compile(r"always\s+go|always\s+next|unconditional", re.IGNORECASE)
# 题面明说 state 可多热（Prob143）
_MULTI_HOT = re.compile(
    r"combinational\s+of\s+multiple\s+states|combination\s+of\s+multiple\s+states",
    re.IGNORECASE,
)
# 复位目标状态
_RESET_STATE = re.compile(
    r"resets?[^.;]{0,60}?(?:into|to)\s+state\s+[\"']?([A-Za-z]\w*|\d+)"
    r"|[Rr]eset\s+state\s+is\s+[\"']?([A-Za-z]\w*|\d+)",
    re.IGNORECASE,
)
# 输出值：具名对（out=1 / shift_ena=1）或与输出端口等长的裸值列表（"0, 0"）
_NAMED_PAIR = re.compile(r"([A-Za-z_]\w*)\s*=\s*([01])")
# 编码映射的四种题面写法
_ENC_LITERAL = re.compile(r"([A-Za-z]\w*)\s*=\s*(\d+)'b([01]+)")          # A=4'b0001
_ENC_PAIR = re.compile(r"([01]{2,})\s*\(\s*([A-Za-z]\w*)\s*\)")           # 000001(A)
_ENC_RANGE = re.compile(                                                   # 000, 001, ..., 101 for states A, B, ..., F
    r"([01]+)\s*,\s*([01]+)\s*,\s*\.{2,}\s*,\s*([01]+)\s+for\s+states?\s+"
    r"([A-Za-z]\w*)\s*,\s*([A-Za-z]\w*)\s*,\s*\.{2,}\s*,\s*([A-Za-z]\w*)"
)
_ENC_INDEX = re.compile(                                                   # state[0] ... correspond to the states S0 though S9
    r"state\[0\][^.]{0,40}?correspond\s+to\s+the\s+states\s+"
    r"([A-Za-z_]+\d+)\s+(?:through|though|to)\s+([A-Za-z_]+\d+)",
    re.IGNORECASE,
)
_ENC_LIST = re.compile(                                                    # 000001, 000010, ..., 100000 for states A, B,..., F, respectively
    r"((?:[01]{2,}\s*,\s*){2,}[01]{2,})\s+for\s+states?\s+"
    r"([A-Za-z]\w*)\s*,\s*([A-Za-z]\w*)\s*,?\s*\.{2,}\s*,?\s*([A-Za-z]\w*)\s*,\s*respectively",
    re.IGNORECASE,
)


def _width(p) -> int:
    return max(p.width, 1)


def _extract_encoding(prompt: str) -> dict[str, str]:
    """从题面提状态编码映射：状态名 -> 位串（LSB 在右）。提不到就返回空。"""
    enc: dict[str, str] = {}
    for m in _ENC_LITERAL.finditer(prompt):
        enc.setdefault(m.group(1), m.group(3))
    for m in _ENC_PAIR.finditer(prompt):
        enc.setdefault(m.group(2), m.group(1))
    m = _ENC_RANGE.search(prompt)
    if m:
        start, last = int(m.group(1), 2), int(m.group(3), 2)
        s0, sn = m.group(4), m.group(6)
        width = len(m.group(1))
        if s0.isalpha() and sn.isalpha() and ord(sn) >= ord(s0):
            for i, name in enumerate(chr(c) for c in range(ord(s0), ord(sn) + 1)):
                enc.setdefault(name, format(start + i, f"0{width}b"))
    m = _ENC_INDEX.search(prompt)
    if m:
        base0, n0 = re.match(r"([A-Za-z_]+)(\d+)$", m.group(1)).groups()
        base1, n1 = re.match(r"([A-Za-z_]+)(\d+)$", m.group(2)).groups()
        if base0 == base1:
            width = int(n1) + 1
            for k in range(int(n0), int(n1) + 1):
                enc.setdefault(f"{base0}{k}", format(1 << k, f"0{width}b"))
    m = _ENC_LIST.search(prompt)
    if m:
        codes = [c.strip() for c in m.group(1).split(",")]
        s0, s1, sn = m.group(2), m.group(3), m.group(4)
        if s0.isalpha() and s1.isalpha() and sn.isalpha() and ord(sn) >= ord(s0):
            names = [chr(c) for c in range(ord(s0), ord(sn) + 1)]
            if len(names) == len(codes):
                for name, code in zip(names, codes):
                    enc.setdefault(name, code)
    return enc


def _input_guard(cond: str, data_inputs: list) -> tuple[str | None, str | None]:
    """归一化转移条件。返回 (守卫, 错误)；无条件转移守卫为 ''。"""
    text = (cond or "").strip()
    if not text or re.fullmatch(r"[-\s]*", text):
        return "", None
    if _UNCONDITIONAL.search(text):
        return "", None
    pairs = _NAMED_PAIR.findall(text)
    leftover = _NAMED_PAIR.sub("", text)
    if re.search(r"[A-Za-z]", leftover):
        return None, f"输入条件 {text!r} 含未识别成分"
    if pairs:
        avail = {p.name for p in data_inputs}
        unknown = sorted({n for n, _ in pairs} - avail)
        if unknown:
            return None, f"输入条件引用了非数据输入信号 {unknown}"
        return " && ".join(f"({n} == {v})" for n, v in pairs), None
    if re.fullmatch(r"[01]", text):
        if len(data_inputs) != 1:
            return None, f"裸输入值 {text!r} 无法确定对应信号（数据输入 {len(data_inputs)} 个）"
        return f"({data_inputs[0].name} == {text})", None
    return None, f"输入条件 {text!r} 无法解析"


def _parse_state_outputs(text: str | None, out_names: list[str],
                         candidates: list[str] | None = None) -> dict | None:
    """解析一个状态（或一次转移）的输出标注。返回 {输出名: '0'/'1'}；未标注返回 None。

    candidates 是可挂输出的端口名（已排除 next_state / Yk 这类次态位）。
    裸值列表按 candidates 对齐；没有可挂端口时返回 None（标注描述的是
    题面原型机的输出，不是本题端口，丢弃不是丢信息）。
    解析不了抛 ValueError（调用方整份拒绝），不静默丢弃。
    """
    text = (text or "").strip()
    if not text:
        return None
    cand = out_names if candidates is None else candidates
    named = _NAMED_PAIR.findall(text)
    if named:
        return dict(named)
    tokens = [t for t in re.split(r"[,\s]+", text) if t]
    if tokens and all(t in ("0", "1") for t in tokens):
        if not cand:
            return None
        if len(tokens) == len(cand) > 1:
            return dict(zip(cand, tokens))
        if len(tokens) == 1 and len(cand) == 1:
            return {cand[0]: tokens[0]}
    raise ValueError(f"输出标注 {text!r} 无法解析")


def _check_conflicts(transitions: list[dict]) -> str | None:
    """同一状态、同一输入条件下指向不同次态 = 题面自相矛盾，整份拒绝。"""
    seen: dict[tuple[str, str], str] = {}
    for tr in transitions:
        key = (tr["from"], (tr["input"] or "").strip())
        prev = seen.setdefault(key, tr["to"])
        if prev != tr["to"]:
            return (
                f"状态 {tr['from']!r} 在条件 {key[1]!r} 下同时指向 "
                f"{prev!r} 和 {tr['to']!r}，题面转移表自相矛盾"
            )
    return None


def _bits_for(name: str, enc: dict[str, str], width: int | None) -> str | None:
    if re.fullmatch(r"[01]+", name):
        return name if (width is None or len(name) == width) else None
    bits = enc.get(name)
    if bits and (width is None or len(bits) == width):
        return bits
    return None


def _state_expr(bits: str | None, name: str, swidth: int | None) -> str:
    """状态在守卫/动作里的写法：有位串用位串字面量，否则用符号名。"""
    return f"{swidth}'b{bits}" if bits is not None else name


def _state_guard(sref: str, bits: str | None, name: str, swidth: int | None,
                 bit_test: bool) -> str:
    if bits is None:
        return f"({sref} == {name})"
    if bit_test:
        k = bits.rfind("1")            # '000001' -> 索引 5 -> 位 0
        return f"({sref}[{swidth - 1 - k}] == 1)"
    return f"({sref} == {swidth}'b{bits})"


def _find_reset(sentences: list, states: list[str], in_ports: list) -> dict | None:
    """从散文抽复位语义：目标状态 / 同步异步 / 有效电平。抽不到返回 None。"""
    port_names = {p.name for p in in_ports}
    reset_port = next((n for n in ("areset", "reset", "resetn") if n in port_names), None)
    for s in sentences:
        if s.kind != "text" or not re.search(r"reset", s.text, re.IGNORECASE):
            continue
        m = _RESET_STATE.search(s.text)
        if not m:
            continue
        target = m.group(1) or m.group(2)
        if target not in states:
            continue
        low = s.text.lower()
        if "asynchron" in low:
            kind = "async"
        elif "synchron" in low:
            kind = "sync"
        else:
            kind = ""
        level = "low" if "active-low" in low else "high"
        return {"port": reset_port, "target": target, "kind": kind, "level": level,
                "sid": s.id}
    return None


def fsm_contract(task_id: str, prompt: str, ports: list, sentences: list, fsm: dict,
                 tables: list | None = None):
    """从 FSM 结构生成契约。返回 (Contract | None, notes)。"""
    notes: list[str] = []
    transitions = fsm["transitions"]
    states = list(fsm["states"])
    style = fsm["output_style"]

    in_ports = [p for p in ports if p.direction == "input"]
    out_ports = [p for p in ports if p.direction == "output"]
    out_names = [p.name for p in out_ports]
    data_inputs = [p for p in in_ports if p.name not in ("clk", "reset", "areset", "resetn")]
    state_port = next(
        (p for p in in_ports if p.name in ("state", "y") and _width(p) > 1), None
    )

    conflict = _check_conflicts(transitions)
    if conflict:
        return None, notes + [f"FSM 契约拒绝：{conflict}"]

    # 符号状态名是状态字面量而非信号，审计的标识符扫描必须豁免
    extra_ids = [s for s in states if not re.fullmatch(r"[01]+", s)]

    if state_port is not None:
        result = _combinational_contract(
            task_id, prompt, transitions, states, style,
            state_port, out_ports, data_inputs, notes,
        )
    else:
        result = _sequential_contract(
            task_id, prompt, transitions, states, style,
            in_ports, out_ports, data_inputs, sentences, notes,
        )
    contract, notes = _attach_evidence(result, sentences, tables)
    if contract is not None:
        contract.extra_identifiers = extra_ids
    return contract, notes


def _attach_evidence(result, sentences: list, tables: list | None):
    """给每条命令补句子溯源（审计第 1 层要求 evidence 非空且句号有效）。

    溯源句 = FSM 结构来源表所在的句子；复位命令指向复位语义所在的句子。
    """
    contract, notes = result
    if contract is None:
        return None, notes
    table_sents = [s for s in sentences if s.kind == "table"]
    fsm_sid = None
    if tables:
        idx = next((i for i, t in enumerate(tables) if t.kind == "state_diagram"), None)
        if idx is None:
            idx = next((i for i, t in enumerate(tables) if t.kind == "state_transition"), None)
        if idx is not None and idx < len(table_sents):
            fsm_sid = table_sents[idx].id
    for name, signal in contract.signals.items():
        for cmd in signal.commands:
            if cmd.evidence:
                continue
            if name == "state" and "复位" in (cmd.raw or ""):
                sid = getattr(cmd, "_reset_sid", None)
                cmd.evidence = [sid] if sid is not None else ([fsm_sid] if fsm_sid is not None else [])
            else:
                cmd.evidence = [fsm_sid] if fsm_sid is not None else []
    return contract, notes


# ---------------------------------------------------------------------- 组合式

def _combinational_contract(task_id, prompt, transitions, states, style,
                            state_port, out_ports, data_inputs, notes):
    sref = state_port.name
    swidth = _width(state_port)
    enc = _extract_encoding(prompt)
    # 状态端口本身不是转移条件的数据输入（Prob091 的 y、Prob143 的 state）
    data_inputs = [p for p in data_inputs if p is not state_port]

    bits_of: dict[str, str] = {}
    for s in states:
        b = _bits_for(s, enc, swidth)
        if b is None:
            return None, notes + [
                f"FSM 契约拒绝：状态 {s!r} 的编码无法从题面确定"
                f"（{sref} 宽度 {swidth} 位），组合式子问题必须显式给出编码映射"
            ]
        bits_of[s] = b
    onehot = all(b.count("1") == 1 for b in bits_of.values())
    multi_hot = bool(_MULTI_HOT.search(prompt))
    guard = lambda s: _state_guard(sref, bits_of[s], s, swidth, onehot)

    contract = Contract(task_id=task_id)
    out_names = [p.name for p in out_ports]

    # next_state 全向量 / 按位（多热时必须按位）
    ns_port = next((p for p in out_ports if p.name == "next_state"), None)
    if ns_port is not None:
        if multi_hot and onehot:
            # 多热允许：next_state[k] = 所有"跳入位 k 对应状态"的条件之或
            for k in range(swidth):
                conds = []
                for tr in transitions:
                    if bits_of[tr["to"]][swidth - 1 - k] == "1":
                        ig, err = _input_guard(tr["input"], data_inputs)
                        if err:
                            return None, notes + [f"FSM 契约拒绝：{err}"]
                        conds.append(
                            f"({guard(tr['from'])} && {ig})" if ig else guard(tr["from"])
                        )
                sig = SignalContract(name=f"next_state[{k}]")
                if conds:
                    sig.commands.append(Command(
                        guard=" || ".join(conds), action=f"next_state[{k}] = 1'b1",
                        raw=f"跳入状态位 {k}",
                    ))
                sig.commands.append(Command(guard="(1'b1)", action=f"next_state[{k}] = 1'b0"))
                contract.signals[sig.name] = sig
        else:
            sig = SignalContract(name="next_state")
            for tr in transitions:
                ig, err = _input_guard(tr["input"], data_inputs)
                if err:
                    return None, notes + [f"FSM 契约拒绝：{err}"]
                g = f"{guard(tr['from'])} && {ig}" if ig else guard(tr["from"])
                sig.commands.append(Command(
                    guard=g, action=f"next_state = {swidth}'b{bits_of[tr['to']]}",
                    raw=f"{tr['from']} --{tr['input']}--> {tr['to']}",
                ))
            contract.signals["next_state"] = sig

    # Yk 形式的次态位（Y1 = 次态第 1 位）
    for p in out_ports:
        m = re.fullmatch(r"Y(\d+)", p.name)
        if not m:
            continue
        k = int(m.group(1))
        if k >= swidth:
            return None, notes + [f"FSM 契约拒绝：次态位 {p.name} 超出状态位宽 {swidth}"]
        sig = SignalContract(name=p.name)
        for tr in transitions:
            ig, err = _input_guard(tr["input"], data_inputs)
            if err:
                return None, notes + [f"FSM 契约拒绝：{err}"]
            value = bits_of[tr["to"]][swidth - 1 - k]
            g = f"{guard(tr['from'])} && {ig}" if ig else guard(tr["from"])
            sig.commands.append(Command(
                guard=g, action=f"{p.name} = 1'b{value}",
                raw=f"{tr['from']} --{tr['input']}--> {tr['to']}",
            ))
        sig.commands.append(Command(guard="(1'b1)", action=f"{p.name} = 1'b0"))
        contract.signals[p.name] = sig

    # Moore 状态输出
    err2 = _emit_state_outputs(
        contract, transitions, states, style, out_names,
        lambda s: guard(s), lambda s: bits_of[s], swidth, notes, data_inputs,
        skip=lambda n: n == "next_state" or re.fullmatch(r"Y\d+", n) is not None,
    )
    if err2:
        return None, notes + [err2]

    if not contract.signals:
        return None, notes + ["FSM 契约拒绝：没有可转写的输出信号"]
    contract.notes = "状态编码（题面显式给出）：" + "；".join(
        f"{s}={swidth}'b{bits_of[s]}" for s in states
    )
    return contract, notes


# ---------------------------------------------------------------------- 时序

def _sequential_contract(task_id, prompt, transitions, states, style,
                         in_ports, out_ports, data_inputs, sentences, notes):
    numeric = all(re.fullmatch(r"[01]+", s) for s in states)
    swidth = len(states[0]) if numeric else None
    if numeric and len({len(s) for s in states}) != 1:
        return None, notes + ["FSM 契约拒绝：数字状态名位宽不一致"]

    enc = _extract_encoding(prompt)
    bits_of = {s: _bits_for(s, enc, swidth) for s in states}
    if not numeric:
        widths = {len(v) for v in bits_of.values() if v is not None}
        if len(bits_of) == len(states) and len(widths) == 1:
            swidth = widths.pop()          # 字母状态也拿到了显式编码
    have_bits = all(v is not None for v in bits_of.values())

    reset = _find_reset(sentences, states, in_ports)
    if reset is None:
        notes.append(
            "GAP：题面未写复位目标状态，契约不含复位行为，写码步需依据题面其余信息确认"
        )

    state_sig = SignalContract(
        name="state",
        style="sequential",
        clock="clk" if any(p.name == "clk" for p in in_ports) else "none",
        clock_edge="pos",
        reset=reset["port"] if reset else "none",
        reset_kind=(reset["kind"] or "sync") if reset else "none",
        reset_level=reset["level"] if reset else "none",
    )

    def sym(s: str) -> str:
        return _state_expr(bits_of.get(s), s, swidth)

    def st_guard(s: str) -> str:
        return _state_guard("state", bits_of.get(s), s, swidth, bit_test=False)

    if reset and reset["port"]:
        reset_guard = reset["port"] if reset["level"] == "high" else f"!{reset['port']}"
        reset_cmd = Command(
            guard=reset_guard, action=f"state = {sym(reset['target'])}",
            raw=f"复位到状态 {reset['target']}",
        )
        reset_cmd._reset_sid = reset.get("sid")
        state_sig.commands.append(reset_cmd)

    for tr in transitions:
        ig, err = _input_guard(tr["input"], data_inputs)
        if err:
            return None, notes + [f"FSM 契约拒绝：{err}"]
        g = f"{st_guard(tr['from'])} && {ig}" if ig else st_guard(tr["from"])
        state_sig.commands.append(Command(
            guard=g, action=f"state = {sym(tr['to'])}",
            raw=f"{tr['from']} --{tr['input']}--> {tr['to']}",
        ))
    state_sig.commands.append(Command(guard="(1'b1)", action="state = state"))
    contract = Contract(task_id=task_id)
    contract.signals["state"] = state_sig

    # 输出
    out_names = [p.name for p in out_ports]
    err2 = _emit_state_outputs(
        contract, transitions, states, style, out_names,
        st_guard, lambda s: bits_of.get(s), swidth, notes, data_inputs,
    )
    if err2:
        return None, notes + [err2]

    # 结构自证：状态转移条数守恒（复位与默认 keep 不计）
    n_state_cmds = sum(
        1 for c in state_sig.commands
        if c.action.startswith("state =") and c.action != "state = state"
    )
    if reset and reset["port"]:
        n_state_cmds -= 1
    if n_state_cmds != len(transitions):
        return None, notes + [
            f"FSM 契约自证失败：状态转移命令 {n_state_cmds} 条 != 题面转移 {len(transitions)} 条"
        ]
    if not have_bits:
        contract.notes = "状态编码题面未指定，守卫用符号状态名，编码由写码步自选"
    return contract, notes


# ---------------------------------------------------------------------- 公共

def _emit_state_outputs(contract, transitions, states, style, out_names,
                        guard_of, bits_of, swidth, notes, data_inputs,
                        skip=None) -> str | None:
    """把 Moore 状态输出 / Mealy 转移输出写成契约信号。失败返回拒绝理由。"""
    if style not in ("moore", "mealy"):
        if style == "unknown":
            return None          # 无输出标注：不生成输出信号，也不算失败
        return f"FSM 契约拒绝：输出风格 {style!r} 混挂状态与转移，无法确定性转写"

    if style == "moore":
        per_state = {
            s: next((tr["output"] for tr in transitions
                     if tr["from"] == s and tr["output"]), None)
            for s in states
        }
        # 裸值标注的候选端口：排除 next_state / Yk 次态位（它们由转移列转写）
        cand = [n for n in out_names
                if n != "next_state" and not re.fullmatch(r"Y\d+", n)]
        try:
            parsed = {s: _parse_state_outputs(v, out_names, cand)
                      for s, v in per_state.items()}
        except ValueError as exc:
            return f"FSM 契约拒绝：{exc}"
        annotated = [v for v in parsed.values() if v is not None]
        if annotated and len(annotated) != len(states):
            missing = [s for s, v in parsed.items() if v is None]
            return f"FSM 契约拒绝：状态输出标注不全，缺 {missing}，不能替题面补默认值"
        for name in out_names:
            if skip and skip(name):
                continue
            sig = SignalContract(name=name)
            for s in states:
                if parsed[s] and name in parsed[s]:
                    sig.commands.append(Command(
                        guard=guard_of(s), action=f"{name} = 1'b{parsed[s][name]}",
                        raw=f"状态 {s} 的输出",
                    ))
            if sig.commands:
                contract.signals[name] = sig
        return None

    # mealy：输出挂在转移上，全部转移都必须有标注
    if any(not (tr["output"] or "").strip() for tr in transitions):
        missing = sorted({tr["from"] for tr in transitions if not (tr["output"] or "").strip()})
        return f"FSM 契约拒绝：Mealy 输出标注不全（状态 {missing} 的转移缺输出）"
    parsed = []
    for tr in transitions:
        try:
            parsed.append((tr, _parse_state_outputs(tr["output"], out_names)))
        except ValueError as exc:
            return f"FSM 契约拒绝：{exc}"
    for name in out_names:
        sig = SignalContract(name=name)
        for tr, vals in parsed:
            if name not in vals:
                continue
            ig, err = _input_guard(tr["input"], data_inputs)
            if err:
                return f"FSM 契约拒绝：{err}"
            g = f"{guard_of(tr['from'])} && {ig}" if ig else guard_of(tr["from"])
            sig.commands.append(Command(
                guard=g, action=f"{name} = 1'b{vals[name]}",
                raw=f"{tr['from']} --{tr['input']}--> {tr['to']} 时输出",
            ))
        if sig.commands:
            contract.signals[name] = sig
    return None
