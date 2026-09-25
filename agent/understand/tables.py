"""ASCII 表格解析：波形时序表 / 卡诺图 / 真值表 / 状态转移表。

数据集里的"波形图""卡诺图"都是文本表格（不是图片），可以纯规则解析，
不消耗任何 token。解析失败时如实标记 unknown，不猜。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from understand.sentences import STATE_DIAGRAM_ROW


PIPE_SPLIT = re.compile(r"\s*\|\s*")
# A (0) --1--> B  |  A --x=0 (z=0)--> A  |  OFF (out=0) --j=0--> OFF
DIAGRAM_ROW = re.compile(
    r"^\s*(?P<from>[A-Za-z_]\w*)\s*(?P<pre>[^-\n]*)"
    r"-{2,}\s*(?P<mid>.*?)\s*-->\s*(?P<to>[A-Za-z_]\w*)\s*$"
)
PAREN = re.compile(r"\(([^)]*)\)")
TIME_UNIT = re.compile(r"^\d+\s*(?:ns|ps|us|ms|s)$", re.IGNORECASE)
BITS = re.compile(r"^[01xXzZ]+$")
# 卡诺图/真值表里的无关项标记。HDLBits 惯例用 **`d`** 表示 don't care——
# 它既不是十六进制数字 13，也不是输入信号 d。Prob125 题面明写 "d is don't-care"，
# 参考实现对应格子给的是 1'bx；把它读成信号名会生成 `out = d` 这种错误契约。
DONT_CARE_MARKERS = {"x", "z", "-", "?"}


def is_dont_care(value: str, width: int = 1) -> bool:
    """判断一个表格取值是否为无关项。

    width==1 时**任何单个字母**都不可能是合法位值（0/1 之外的位只有 x/z），
    因此一律视为无关项标记——`d` 就走这条路。
    width>1 时不能这么放宽：那里 `d` 是合法的十六进制数字 13，只能认显式标记。
    """

    token = (value or "").strip().lower()
    if not token:
        return True
    if token in DONT_CARE_MARKERS:
        return True
    return width == 1 and len(token) == 1 and token.isalpha()
# 真值表里引用"上一拍输出"的写法：Qold / q_old / ~Qold / next / prev。
# 出现即说明该表描述的是时序电路，不能当组合真值表用。
STATE_FEEDBACK = re.compile(r"old|next|prev|~", re.IGNORECASE)
IN_SPEC = re.compile(r"(\w+)\s*=\s*([01xXzZ])")
STATE_HINT = re.compile(r"\b(?:state|next|output)\b", re.IGNORECASE)


@dataclass
class TableParse:
    kind: str = "unknown"          # waveform | kmap | truth | state_transition | unknown
    columns: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    mapping: dict | None = None    # 输入组合 -> {输出名: 值}；时序/冲突时为 None
    stateful: bool = False
    cells: list[dict] = field(default_factory=list)
    note: str = ""
    raw: str = ""            # 解析失败时保留原文，交给模型兜底
    degraded: bool = False   # True = 有表格但没解析出来，仅证据缺失，不代表分类错

    def to_dict(self) -> dict:
        return asdict(self)


def _tokenize(line: str) -> list[str]:
    s = line.strip()
    if "|" in s:
        parts = [p.strip() for p in PIPE_SPLIT.split(s)]
        while parts and parts[0] == "":
            parts.pop(0)
        while parts and parts[-1] == "":
            parts.pop()
        return parts
    return s.split()


def _looks_like_state_transition(tokens: list[str]) -> bool:
    joined = " ".join(tokens).lower()
    if "state" not in joined or not ("next" in joined or "output" in joined):
        return False
    # "next state" 只出现在末列且前面没有独立的当前状态列 —— 是把 next 列
    # 当输出的真值表（Prob108/124 的元胞自动机规则表），不是 FSM 转移表。
    if re.search(r"next[\s_-]*state", tokens[-1], re.IGNORECASE) and not any(
        re.fullmatch(r"(?:current[\s_-]*)?state", t, re.IGNORECASE) for t in tokens[:-1]
    ):
        return False
    return True


def _looks_like_waveform(header: list[str], first_row: list[str]) -> bool:
    """表头首列是 time，或首列是带时间单位的数值（避免把 kmap 的 00 当时间）。"""

    if header and header[0].lower() == "time":
        return True
    return bool(first_row) and bool(TIME_UNIT.match(first_row[0]))


def parse_table(text: str, input_names: list[str], output_names: list[str]) -> TableParse:
    """解析一个表格块。input_names / output_names 来自端口声明，用于判定列角色。"""

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return TableParse(note="表格行数不足")

    tokenized = [_tokenize(ln) for ln in lines]
    pipe = [t for t, ln in zip(tokenized, lines) if "|" in ln]
    plain = [t for t, ln in zip(tokenized, lines) if "|" not in ln]

    try:
        diagram_lines = [ln for ln in lines if STATE_DIAGRAM_ROW.match(ln)]
        nonblank = [ln for ln in lines if ln.strip()]

        # 0) 状态图：多数行都是 A --1--> B 形式
        if diagram_lines and len(diagram_lines) * 2 >= len(nonblank):
            result = _parse_state_diagram(lines)
        # 1) 状态转移表：首行带竖线且含 state/next/output
        elif pipe and _looks_like_state_transition(pipe[0]):
            result = _parse_state_transition(pipe[0], pipe[1:])
        elif not pipe:
            # 2) 无竖线：波形时序表（time + 逐周期取值）
            header = plain[0] if plain else []
            data = plain[1:] if len(plain) > 1 else []
            if data and _looks_like_waveform(header, data[0]):
                result = _parse_waveform(header, data, input_names, output_names)
            else:
                result = _parse_grid(plain, pipe)
        else:
            # 3) 有竖线：卡诺图 / 真值表 / 符号查找表
            result = _parse_grid(plain, pipe)
    except Exception as exc:  # 解析失败不致命，如实上报并保留原文
        result = TableParse(note=f"解析异常: {type(exc).__name__}: {exc}")

    result.raw = text
    result.degraded = result.kind == "unknown"
    return result


def _parse_waveform(
    header: list[str],
    data: list[list[str]],
    input_names: list[str],
    output_names: list[str],
) -> TableParse:
    result = TableParse(kind="waveform")

    if header:
        signal_cols = list(header[1:])
        offset = 1
        result.columns = list(header)
    else:
        signal_cols = [f"c{i}" for i in range(1, len(data[0]))]
        offset = 1
        result.columns = ["t"] + signal_cols

    lower_in = {n.lower() for n in input_names}
    lower_out = {n.lower() for n in output_names}
    ins = [c for c in signal_cols if c.lower() in lower_in]
    outs = [c for c in signal_cols if c.lower() in lower_out]
    if not ins and len(signal_cols) > 1:
        ins = signal_cols[:-1]
    if not outs:
        outs = signal_cols[-1:]

    cycles: list[dict] = []
    for row in data:
        if len(row) < 2:
            continue
        record = {"t": row[0]}
        for pos, col in enumerate(signal_cols, start=offset):
            if pos < len(row):
                record[col] = row[pos]
        cycles.append(record)
    result.rows = [list(r.values()) for r in cycles]

    mapping: dict[str, dict] = {}
    conflict = False
    for record in cycles:
        key = "".join(record.get(c, "?") for c in ins)
        value = {o: record.get(o, "?") for o in outs}
        if key in mapping and mapping[key] != value:
            conflict = True
            break
        mapping[key] = value

    if conflict:
        result.stateful = True
        result.mapping = None
        result.note = "同一输入组合出现不同输出，判定为时序/有状态，保留逐周期表"
    else:
        result.mapping = mapping
        result.note = f"cycles={len(cycles)}, ins={ins}, outs={outs}"
    return result


def _parse_grid(plain: list[list[str]], pipe: list[list[str]]) -> TableParse:
    """卡诺图 / 真值表：行标签 + 若干列取值。"""

    result = TableParse()
    if not pipe:
        result.note = "无格子行"
        return result

    # 列式真值表：表头每个 token 都是标识符、且与数据行列数一致。
    # 与 kmap 的区别：kmap 首列是行标签（位串），真值表每列是一个独立变量、末列是输出。
    # 若不区分，8 行真值表会被当成 kmap，把输入列和输出列拼成一个假值（曾经的 bug）。
    if (
        len(pipe) >= 2
        and len(pipe[0]) == len(pipe[1])
        and len(pipe[0]) >= 2
        and all(re.fullmatch(r"[A-Za-z_]\w*", tok or "") for tok in pipe[0])
    ):
        return _parse_columnar_truth(pipe[0], pipe[1:])

    row_var, col_values, col_var = "", [], ""
    if plain:
        last = plain[-1]
        if len(last) >= 2:
            row_var, col_values = last[0], last[1:]
        elif len(last) == 1:
            col_values = list(last)
        if len(plain) >= 2:
            prev = plain[-2]
            # 列表头可能是纯字母拼接（'bc'）或位选择拼接（'x[0]x[1]'，Prob113/116）。
            # 旧版用 isalpha()，把位选择形式判成了不是变量，col_var 丢失 → 出不了契约。
            if len(prev) == 1 and re.fullmatch(r"[A-Za-z_][\w\[\]]*", prev[0] or ""):
                col_var = prev[0]

    cells: list[dict] = []
    for row in pipe:
        if len(row) < 2:
            continue
        row_label, values = row[0], row[1:]
        if not BITS.match(row_label):
            continue
        if col_values and len(values) == len(col_values):
            for cv, val in zip(col_values, values):
                cells.append({"row": row_label, "col": cv, "out": val})
        else:
            cells.append({"row": row_label, "col": "", "out": "".join(values)})

    if not cells:
        return _parse_lookup(pipe)

    result.cells = cells
    result.rows = [[c.get("row", ""), c.get("col", ""), c.get("out", "")] for c in cells]
    result.columns = [row_var or "row", col_var or "col", "out"]
    result.kind = "kmap" if (row_var and col_values) else "truth"

    mapping: dict[str, dict] = {}
    ok = True
    for cell in cells:
        row_bits = cell.get("row", "")
        col_bits = cell.get("col", "")
        if not BITS.match(row_bits) or (col_bits and not BITS.match(col_bits)):
            ok = False
            break
        key = row_bits + col_bits
        if key in mapping and mapping[key].get("out") != cell.get("out"):
            ok = False
            break
        mapping[key] = {"out": cell.get("out")}
    result.mapping = mapping if ok else None
    result.note = f"cells={len(cells)}, row_var={row_var or '-'}, col_var={col_var or '-'}"
    return result


def _parse_state_diagram(lines: list[str]) -> TableParse:
    """解析 ASCII 状态图。三种记法都要吃下：

        A (0) --1--> B              前括号 = 当前状态的输出，箭头前 = 输入条件
        A --x=0 (z=0)--> A          括号在条件之后 = 输出
        OFF (out=0) --j=0--> OFF    括号内带信号名
    """

    result = TableParse(kind="state_diagram")
    transitions: list[dict] = []
    states: list[str] = []
    outputs: dict[str, str] = {}

    for line in lines:
        match = DIAGRAM_ROW.match(line)
        if not match:
            continue
        source, target = match.group("from"), match.group("to")
        pre, mid = match.group("pre").strip(), match.group("mid").strip()

        # 输出出现在哪个括号里决定 Moore / Mealy：
        #   `B (g0=1) --r0=1--> B`  输出挂在状态上  → Moore（只依赖当前状态）
        #   `A --x=0 (z=0)--> A`    输出挂在转移上  → Mealy（依赖状态 + 输入）
        # 这个区分是"输出该不该带输入守卫"的唯一判据，必须记下来。
        output, scope = None, None
        for text, where in ((pre, "state"), (mid, "transition")):
            found = PAREN.search(text)
            if found:
                output, scope = found.group(1).strip(), where
                break

        condition = PAREN.sub("", mid).strip() or PAREN.sub("", pre).strip()

        states.extend([source, target])
        transitions.append(
            {"from": source, "input": condition, "to": target,
             "output": output, "scope": scope}
        )
        if output is not None and source not in outputs:
            outputs[source] = output

    if not transitions:
        result.note = "未识别出状态图行"
        return result

    result.cells = transitions
    result.rows = [[t["from"], t["input"], t["to"]] for t in transitions]
    result.columns = ["from_state", "input", "to_state", "output"]
    result.note = (
        f"states={len(set(states))}, transitions={len(transitions)}, "
        f"outputs={len(outputs)}"
    )
    return result


def _parse_columnar_truth(header: list[str], rows: list[list[str]]) -> TableParse:
    """列式真值表：前 N-1 列是输入变量，最后一列是输出。"""

    result = TableParse(kind="truth")
    result.columns = list(header)
    inputs, output = header[:-1], header[-1]

    mapping: dict[str, dict] = {}
    cells: list[dict] = []
    dropped = 0
    state_feedback = False
    for row in rows:
        if len(row) != len(header):
            continue
        values = [v.strip() for v in row]
        if any(not BITS.match(v) for v in values):
            # 值不是 0/1。**不能静默丢弃**：Prob056 的 JK 触发器表里 Qold / ~Qold
            # 两行就是这样被丢掉的，剩下的两行还会被当成组合真值表用，
            # 生成一条把 clk 也算进守卫的错误契约。这里必须标记状态反馈。
            dropped += 1
            if any(STATE_FEEDBACK.search(v) for v in values):
                state_feedback = True
            continue
        key = "".join(values[:-1]).lower()
        out = values[-1].lower()
        mapping[key] = {output: out}
        cells.append({"row": key, "col": output, "out": out})

    if not cells:
        result.note = "列式真值表无可解析行"
        result.stateful = state_feedback
        return result

    result.cells = cells
    result.mapping = mapping
    result.stateful = state_feedback
    result.rows = [[c["row"], c["out"]] for c in cells]
    result.note = (
        f"columnar truth: inputs={inputs}, output={output}, rows={len(cells)}"
        + (f", 跳过 {dropped} 行非 0/1 取值" if dropped else "")
        + (", 含状态反馈→时序" if state_feedback else "")
    )
    return result


def _parse_lookup(pipe: list[list[str]]) -> TableParse:
    """符号查找表：值是文字而非 0/1（如 scancode -> 按键名、状态 -> 动作）。"""

    result = TableParse()
    if len(pipe) < 2:
        result.note = "未识别出行/列结构"
        return result

    header_row = pipe[0] if len(pipe[0]) >= 2 else None
    data_rows = pipe[1:] if header_row else pipe
    lut: dict[str, str] = {}
    for row in data_rows:
        if len(row) < 2:
            continue
        key = row[0]
        if not key:
            continue
        lut[key] = " ".join(row[1:])

    if not lut:
        result.note = "未识别出行/列结构"
        return result

    result.kind = "lookup"
    result.columns = header_row or ["key", "value"]
    result.cells = [{"key": k, "out": v} for k, v in lut.items()]
    result.mapping = {k: {"out": v} for k, v in lut.items()}
    result.rows = [[k, v] for k, v in lut.items()]
    result.note = f"entries={len(lut)}"
    return result


def _parse_state_transition(header: list[str], data: list[list[str]]) -> TableParse:
    result = TableParse(kind="state_transition")
    result.columns = list(header)

    in_specs: list[tuple[str, str]] = []
    for token in header:
        for name, value in IN_SPEC.findall(token):
            in_specs.append((name, value))
    if not in_specs:
        in_specs = [(f"in{i}", str(i)) for i in range(2)]

    states: list[str] = []
    transitions: list[dict] = []
    outputs: dict[str, str] = {}

    for row in data:
        if not row:
            continue
        current = row[0].strip()
        if not current or current.lower() == "state":
            continue
        states.append(current)
        if len(row) >= 2:
            nexts = [p.strip() for p in row[1].split(",")]
            for (in_name, in_value), target in zip(in_specs, nexts):
                transitions.append(
                    {"from": current, "in": f"{in_name}={in_value}", "to": target}
                )
        if len(row) >= 3:
            outputs[current] = row[2].strip()

    result.rows = [[t["from"], t["in"], t["to"]] for t in transitions]
    result.cells = [
        {"state": s, "output": outputs.get(s, "")} for s in dict.fromkeys(states)
    ]
    result.note = f"states={len(set(states))}, transitions={len(transitions)}"
    return result
