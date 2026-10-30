"""ASCII tables in the prompt: truth tables and K-maps.

Ported from ``main:agent/understand/tables.py`` and trimmed to the two shapes
that can serve as an oracle: a K-map grid and a truth table. Waveform, state
diagram and lookup tables are recognised only well enough to be refused — they
describe sequential or symbolic behaviour and cannot be checked by assigning
inputs and sampling once.

Kept faithful to the original on the parts that decide correctness: the
don't-care conventions, the columnar-vs-grid split, and the refusal to guess.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

PIPE_SPLIT = re.compile(r"\s*\|\s*")
BITS = re.compile(r"^[01xXzZ]+$")
TIME_UNIT = re.compile(r"^\d+\s*(?:ns|ps|us|ms|s)$", re.IGNORECASE)
IN_SPEC = re.compile(r"(\w+)\s*=\s*([01xXzZ])")
# A table that reads "previous output" is sequential; it must not be used as a
# combinational oracle. `Prob056`'s JK flip-flop table is the case that taught
# this: dropping the Qold rows silently turns it into a wrong combinational map.
STATE_FEEDBACK = re.compile(r"old|next|prev|~", re.IGNORECASE)
DONT_CARE_MARKERS = {"x", "z", "-", "?"}


def is_dont_care(value: str, width: int = 1) -> bool:
    """``x``/``z``/``d`` and friends mean "either value" in these tables."""
    token = (value or "").strip().lower()
    if not token:
        return True
    if token in DONT_CARE_MARKERS:
        return True
    return width == 1 and len(token) == 1 and token.isalpha()


@dataclass
class TableParse:
    kind: str = "unknown"          # kmap | truth | waveform | state_transition | unknown
    columns: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    mapping: dict | None = None    # bit string -> {output name: value}
    stateful: bool = False
    cells: list[dict] = field(default_factory=list)
    note: str = ""
    raw: str = ""
    degraded: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _tokenize(line: str) -> list[str]:
    text = line.strip()
    if "|" in text:
        parts = [part.strip() for part in PIPE_SPLIT.split(text)]
        while parts and parts[0] == "":
            parts.pop(0)
        while parts and parts[-1] == "":
            parts.pop()
        return parts
    return text.split()


def _looks_like_state_transition(tokens: list[str]) -> bool:
    joined = " ".join(tokens).lower()
    if "state" not in joined or not ("next" in joined or "output" in joined):
        return False
    return not (re.search(r"next[\s_-]*state", tokens[-1], re.IGNORECASE)
                and not any(re.fullmatch(r"(?:current[\s_-]*)?state", token, re.IGNORECASE)
                            for token in tokens[:-1]))


def _looks_like_waveform(header: list[str], first_row: list[str]) -> bool:
    if header and header[0].lower() == "time":
        return True
    return bool(first_row) and bool(TIME_UNIT.match(first_row[0]))


def parse_table(text: str, input_names: list[str], output_names: list[str]) -> TableParse:
    """Parse the first table block in ``text``.

    ``input_names``/``output_names`` only steer which column is which; the
    mapping keys are always plain bit strings so the caller can drive them.
    """
    del output_names  # the grid parser reads the last column as the output
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return TableParse(note="表格行数不足")

    tokenized = [_tokenize(line) for line in lines]
    pipe = [tokens for tokens, line in zip(tokenized, lines) if "|" in line]
    plain = [tokens for tokens, line in zip(tokenized, lines) if "|" not in line]

    try:
        if pipe and _looks_like_state_transition(pipe[0]):
            result = TableParse(kind="state_transition", note="状态转移表不作组合判定")
        elif not pipe:
            header = plain[0] if plain else []
            data = plain[1:] if len(plain) > 1 else []
            if data and _looks_like_waveform(header, data[0]):
                result = TableParse(kind="waveform", note="波形表是时序的，不作组合判定")
            else:
                result = _parse_grid(plain, pipe)
        else:
            result = _parse_grid(plain, pipe)
    except Exception as error:  # a malformed table must not abort the task
        result = TableParse(note=f"解析异常: {type(error).__name__}: {error}")

    result.raw = text or ""
    result.degraded = result.kind == "unknown"
    return result


def _parse_grid(plain: list[list[str]], pipe: list[list[str]]) -> TableParse:
    """K-map or truth table: row labels plus columns of values."""
    result = TableParse()
    if not pipe:
        result.note = "无格子行"
        return result

    # A columnar truth table has identifiers in its header. A K-map's header is
    # a bit-string row label, so the two are told apart by that, not by size.
    if (len(pipe) >= 2 and len(pipe[0]) == len(pipe[1]) and len(pipe[0]) >= 2
            and all(re.fullmatch(r"[A-Za-z_]\w*", token or "") for token in pipe[0])):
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
            for column_value, value in zip(col_values, values):
                cells.append({"row": row_label, "col": column_value, "out": value})
        else:
            cells.append({"row": row_label, "col": "", "out": "".join(values)})

    if not cells:
        result.note = "未识别出行列结构"
        return result

    result.cells = cells
    result.rows = [[cell.get("row", ""), cell.get("col", ""), cell.get("out", "")]
                   for cell in cells]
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


def _parse_columnar_truth(header: list[str], rows: list[list[str]]) -> TableParse:
    """Header is one column per variable, last column is the output."""
    result = TableParse(kind="truth")
    result.columns = list(header)
    output = header[-1]

    mapping: dict[str, dict] = {}
    cells: list[dict] = []
    dropped = 0
    stateful = False
    for row in rows:
        if len(row) != len(header):
            continue
        values = [value.strip() for value in row]
        if any(not BITS.match(value) for value in values):
            dropped += 1
            if any(STATE_FEEDBACK.search(value) for value in values):
                stateful = True
            continue
        key = "".join(values[:-1]).lower()
        value = values[-1].lower()
        mapping[key] = {output: value}
        cells.append({"row": key, "col": output, "out": value})

    if not cells:
        result.note = "列式真值表无可解析行"
        result.stateful = stateful
        return result

    result.cells = cells
    result.mapping = mapping
    result.stateful = stateful
    result.rows = [[cell["row"], cell["out"]] for cell in cells]
    result.note = (f"columnar truth: rows={len(cells)}"
                   + (f", 跳过 {dropped} 行非 0/1 取值" if dropped else "")
                   + (", 含状态反馈→时序" if stateful else ""))
    return result
