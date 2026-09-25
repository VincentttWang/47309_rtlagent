"""契约的语义比对：用真值表求值判断两份契约是否等价。

为什么必须有这个模块：
    同一个行为可以写成 `{b,c,a} == 3'b001`，也可以写成
    `b == 0 && c == 0 && a == 1`。字符串不同、语义相同。
    纯字符串比对会把模型完全正确的输出判成 0% 召回——
    实测里 golden 偏爱前者、模型偏爱后者，于是得出"模型全错"的假结论。

做法：把契约按优先级求值成真值表，比较两张表。
    仅适用于组合信号；输入总位宽超过 ENUM_LIMIT 位则放弃（不做抽样猜测）。

支持语法：`{}` 拼接、`N'bXX / N'hXX` 字面量、位选择 `x[2]`、
`== != && || !`、括号、常数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


ENUM_LIMIT = 14  # 输入总位宽上限，超过就不枚举（2^14 = 16384 组）

CONCAT = re.compile(r"\{([^{}]*)\}")
LITERAL = re.compile(r"(\d+)'([bdhoBDHO])([0-9a-fA-FxXzZ_]+)")
BIT_SELECT = re.compile(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]")
BASE = {"b": 2, "d": 10, "h": 16, "o": 8}


@dataclass
class SignalDiff:
    signal: str
    combinations: int
    matching: int
    ratio: float
    undecidable: bool = False


TILDE_TOKEN = re.compile(r"[A-Za-z_]\w*(?:\[\s*\d+\s*\])?")


def _expand_tilde(expr: str, widths: dict[str, int]) -> str:
    """把按位取反 `~x` 展开成等价式 `(mask - x)`。

    必须显式展开：Python 的 `~` 是按位取反，`~1 == -2` 在布尔上下文里是**真**，
    而 Verilog 的 `~1'b1` 等于 0。漏掉这一步会让所有含 `~` 的守卫恒真，
    而且不报任何错——最小化契约第一次跑自证时就整片对不上，根因就在这里。
    因为 `~` 是优先级很高的一元运算符，不能用简单字符串替换，得先切出操作数。
    """

    out: list[str] = []
    i = 0
    while i < len(expr):
        char = expr[i]
        if char == "~" and not (i + 1 < len(expr) and expr[i + 1] in "&|"):
            j = i + 1
            while j < len(expr) and expr[j] == " ":
                j += 1
            if j < len(expr) and expr[j] == "(":
                depth = 0
                k = j
                while k < len(expr):
                    if expr[k] == "(":
                        depth += 1
                    elif expr[k] == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                out.append(f"(1 - {expr[j:k + 1]})")
                i = k + 1
                continue
            match = TILDE_TOKEN.match(expr, j)
            if match:
                token = match.group(0)
                # 位选择 `x[2]` 本身是 1 位，取反的掩码按 1 位算；
                # 按整个 x 的位宽算会得到 7-x[2] 这种错值（实测踩到过）。
                width = 1 if "[" in token else widths.get(token, 1)
                out.append(f"({(1 << width) - 1} - ({token}))")
                i = match.end()
                continue
        out.append(char)
        i += 1
    return "".join(out)


def _substitute(expr: str, env: dict[str, int], widths: dict[str, int]) -> str:
    """把 Verilog 子集表达式转成可 eval 的 Python 表达式。"""

    expr = _expand_tilde(expr, widths)

    def concat(match: re.Match[str]) -> str:
        value = 0
        for item in match.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            bit = BIT_SELECT.fullmatch(item)
            if bit:  # 拼接里的位选择，如 {x[2],x[3]}
                name, index = bit.group(1), int(bit.group(2))
                value = (value << 1) | ((env.get(name, 0) >> index) & 1)
                continue
            width = widths.get(item, 1)
            value = (value << width) | (env.get(item, 0) & ((1 << width) - 1))
        return f"({value})"

    def literal(match: re.Match[str]) -> str:
        base = match.group(2).lower()
        digits = match.group(3).replace("_", "").replace("x", "0").replace("z", "0")
        try:
            return f"({int(digits, BASE[base])})"
        except ValueError:
            return "(0)"

    expr = CONCAT.sub(concat, expr)
    expr = LITERAL.sub(literal, expr)
    expr = BIT_SELECT.sub(
        lambda m: f"(({m.group(1)} >> {m.group(2)}) & 1)", expr
    )
    for name in sorted(env, key=len, reverse=True):
        expr = re.sub(
            rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", str(env[name]), expr
        )
    expr = expr.replace("&&", " and ").replace("||", " or ")
    expr = re.sub(r"!(?!=)", " not ", expr)
    return expr


def eval_expr(expr: str, env: dict[str, int], widths: dict[str, int]) -> int | None:
    if not expr or not expr.strip():
        return None
    python_expr = _substitute(expr.strip(), env, widths)
    try:
        value = eval(python_expr, {"__builtins__": {}}, {})  # noqa: S307 - 输入来自本地契约文本
    except Exception:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return None


def _enumerate(ports: list) -> list[dict[str, int]] | None:
    inputs = [p for p in ports if p.direction == "input"]
    widths = {}
    for port in inputs:
        widths[port.name] = port.width if port.width and port.width > 0 else 1
    total = sum(widths.values())
    if total == 0 or total > ENUM_LIMIT:
        return None
    combos: list[dict[str, int]] = []
    for value in range(1 << total):
        env: dict[str, int] = {}
        shift = total
        for port in inputs:
            width = widths[port.name]
            shift -= width
            env[port.name] = (value >> shift) & ((1 << width) - 1)
        combos.append(env)
    return combos


def truth_table(contract, signal: str, combos: list[dict], widths: dict[str, int]) -> dict[int, int | None]:
    """按优先级把守卫链求值成真值表。行序即优先级，首个命中生效。"""

    commands = contract.signals[signal].commands if signal in contract.signals else []
    table: dict[int, int | None] = {}
    for index, env in enumerate(combos):
        resolved: int | None = None
        for command in commands:
            guard_ok = True
            if command.guard:
                guard_value = eval_expr(command.guard, env, widths)
                guard_ok = guard_value is not None and guard_value != 0
            if not guard_ok:
                continue
            action = command.action
            value_expr = action.split("=", 1)[1] if "=" in action else ""
            resolved = eval_expr(value_expr, env, widths)
            break
        table[index] = resolved
    return table


def semantic_diff(golden, candidate, ports: list) -> list[SignalDiff]:
    """逐个信号比较真值表。无法判定的（枚举过大或表达式不支持）标 undecidable。"""

    combos = _enumerate(ports)
    widths = {
        p.name: (p.width if p.width and p.width > 0 else 1) for p in ports
    }
    results: list[SignalDiff] = []
    for signal in golden.signals:
        if combos is None:
            results.append(SignalDiff(signal, 0, 0, 0.0, undecidable=True))
            continue
        gold_table = truth_table(golden, signal, combos, widths)
        if signal not in candidate.signals:
            results.append(SignalDiff(signal, len(combos), 0, 0.0))
            continue
        cand_table = truth_table(candidate, signal, combos, widths)
        matching = sum(
            1
            for key, value in gold_table.items()
            if value is not None and cand_table.get(key) == value
        )
        decidable = sum(1 for value in gold_table.values() if value is not None)
        ratio = matching / decidable if decidable else 0.0
        results.append(
            SignalDiff(signal, decidable, matching, round(ratio, 4),
                       undecidable=decidable == 0)
        )
    return results
