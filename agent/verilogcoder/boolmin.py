"""确定性布尔化简：Quine-McCluskey 求素蕴涵项 + 精确最小覆盖。

移植自 `main:agent/understand/boolmin.py`（282 行，零依赖），在表格直出路径里
把最小项化简成 SOP。算法本身没改，只在调用方多了一步覆盖自证（见 `kmap.py`）。

为什么需要它
------------
卡诺图、真值表、波形这三类题的题面给的是"输入组合 → 输出"的完整枚举。
直接枚举成契约是正确的，但很啰嗦（16 条守卫也表达不了一个 4 项 SOP）；
而**让模型去化简是不可靠的**：`Prob050` 的模型把 8 条压成 5 条时漏掉一个条件，
输入 (a=0,b=0,c=1) 判成了 0（卡诺图要求 1），而且它自己看起来毫无异常。

所以化简必须是确定性的，并且必须能**自证与原枚举逐组合等价**。
本模块只做算法，不依赖项目其它模块，可独立测试。

约定
----
- 变量按 `var_names` 的顺序，最高位在前（与 Verilog 拼接 `{a,b,c}` 一致）。
- 蕴涵项用 tuple[int | None, ...] 表示，None 表示该位已被消去（无关）。
- 无关项（卡诺图里的 `x`）不参与"必须覆盖"的集合，但可以并入以得到更小的式。
"""

from __future__ import annotations

import itertools
import re

NODE_LIMIT = 200_000


def bits_of(index: int, n_vars: int) -> tuple[int, ...]:
    """把最小项编号转成位元组，最高位在前。"""

    return tuple((index >> (n_vars - 1 - i)) & 1 for i in range(n_vars))


def sort_key(implicant: tuple) -> tuple:
    """可比较的排序键——蕴涵项里含 None，直接用 sorted 会报 TypeError。"""

    return tuple(-1 if bit is None else bit for bit in implicant)


def literal_count(implicant: tuple) -> int:
    """蕴涵项的代价：还剩几个变量没被消去（每个变量算一个字面量）。"""

    return sum(1 for bit in implicant if bit is not None)


def covers(implicant: tuple, index: int, n_vars: int) -> bool:
    """该蕴涵项是否覆盖某个最小项。"""

    for position, bit in enumerate(implicant):
        if bit is None:
            continue
        if ((index >> (n_vars - 1 - position)) & 1) != bit:
            return False
    return True


def _combine(first: tuple, second: tuple) -> tuple | None:
    """两个蕴涵项只在一位上不同才可合并（该位转 None）。"""

    diff = -1
    for position, (a, b) in enumerate(zip(first, second)):
        if a == b:
            continue
        if a is None or b is None:
            return None
        if diff >= 0:
            return None
        diff = position
    if diff < 0:
        return None
    merged = list(first)
    merged[diff] = None
    return tuple(merged)


def prime_implicants(ones: set[int], dont_cares: set[int], n_vars: int) -> list[tuple]:
    """求全部素蕴涵项。"""

    return _primes([bits_of(index, n_vars) for index in sorted(ones | dont_cares)],
                   ones, n_vars)


def prime_implicants_expand(ones: set[int], zeros: set[int],
                            n_vars: int) -> list[tuple]:
    """Primes for a sparse function: grow each minterm until a zero blocks it.

    ``prime_implicants`` needs every minterm of ``ones | dont_cares`` to be in the
    pool, because merging removes one literal at a time and each intermediate form
    has to exist. A wide state vector makes that pool enormous — 143 has 20 named
    rows and 2028 unnamed codes — and feeding the unnamed codes in as large cubes
    instead does not work either: the intermediates disappear and merging stalls
    without removing a single literal.

    Growing from ``ones`` only needs the boundary, never the pool. A literal may
    be dropped while the cube that results still misses every zero, so the cost is
    ``len(ones) × n_vars × len(zero cubes)`` instead of quadratic in the pool. The
    don't-cares need not be enumerated at all: a code that is neither one nor zero
    is free by construction, which is what a don't-care means.

    Literals are dropped from the least significant upward. The other order widens
    the cube across the high bits first, after which the low bits can no longer be
    dropped: 143's ``out1`` came out as eight negated state bits with the high
    order, and as ``state[8] | state[9]`` with this one.
    """

    blocked = cubes(zeros, n_vars)
    primes: list[tuple] = []
    for index in sorted(ones):
        cube = list(bits_of(index, n_vars))
        for bit in range(n_vars - 1, -1, -1):
            if cube[bit] is None:
                continue
            trial = list(cube)
            trial[bit] = None
            if any(_meets(trial, other) for other in blocked):
                continue
            cube = trial
        primes.append(tuple(cube))
    return primes


def _meets(first, second) -> bool:
    """Whether two cubes share at least one minterm."""

    for a, b in zip(first, second):
        if a is not None and b is not None and a != b:
            return False
    return True


def cubes(indices: set[int], n_vars: int) -> list[tuple]:
    """Cover ``indices`` with disjoint cubes, in the same tuple form.

    Used to keep the zero set small enough to test a growing cube against: 143's
    zero rows are a handful, but a 13-variable table can have thousands.

    A cube is an implicant whose ``None`` entries do not matter, so this is the
    object ``prime_implicants`` merges; the result is a cover, not a set of primes.
    """

    result: list[tuple] = []
    for low, high in _runs(sorted(indices)):
        result.extend(_dyadic(low, high, n_vars))
    return result


def _primes(start: list[tuple], ones: set[int], n_vars: int) -> list[tuple]:
    """Merge down from an arbitrary set of implicants; keep what covers ``ones``."""

    current = sorted(set(start), key=sort_key)
    primes: set[tuple] = set()

    while current:
        merged_flags = [False] * len(current)
        next_round: set[tuple] = set()
        for i, j in itertools.combinations(range(len(current)), 2):
            merged = _combine(current[i], current[j])
            if merged is None:
                continue
            merged_flags[i] = merged_flags[j] = True
            next_round.add(merged)
        for index, flag in enumerate(merged_flags):
            if not flag:
                primes.add(current[index])
        current = sorted(next_round, key=sort_key)

    # 只保留至少覆盖一个"必须覆盖"最小项的素蕴涵项
    return [p for p in sorted(primes, key=sort_key) if any(covers(p, m, n_vars) for m in ones)]


def _runs(values: list[int]) -> list[tuple[int, int]]:
    """``[1,2,3,7,9]`` -> ``[(1,3), (7,7), (9,9)]``."""

    if not values:
        return []
    runs: list[tuple[int, int]] = []
    low = previous = values[0]
    for value in values[1:]:
        if value != previous + 1:
            runs.append((low, previous))
            low = value
        previous = value
    runs.append((low, previous))
    return runs


def _dyadic(low: int, high: int, n_vars: int) -> list[tuple]:
    """Split ``[low, high]`` into aligned power-of-two blocks, largest first."""

    out: list[tuple] = []
    while low <= high:
        free = 0
        while (free < n_vars and low % (1 << (free + 1)) == 0
               and low + (1 << (free + 1)) - 1 <= high):
            free += 1
        out.append(_cube(low, free, n_vars))
        low += 1 << free
    return out


def _cube(low: int, free: int, n_vars: int) -> tuple:
    """The block that holds ``low`` and every value differing from it in the
    low ``free`` bits."""

    return tuple(None if n_vars - 1 - bit < free else (low >> (n_vars - 1 - bit)) & 1
                 for bit in range(n_vars))


def minimum_cover(primes: list[tuple], ones: set[int], n_vars: int) -> list[tuple]:
    """精确最小覆盖：先做支配化简与本质项，再分支限界。

    代价 = 总字面量数。规模小（≤ 十几个素蕴涵项），可以精确求解；
    节点数超上限时退回已找到的最好解，并保证仍然是**正确**的覆盖（只是可能偏大）。
    """

    if not ones:
        return []
    if not primes:
        return []

    cover = [frozenset(m for m in ones if covers(p, m, n_vars)) for p in primes]

    # 支配化简：若 P 的覆盖集是 Q 的子集，P 一定不会出现在最小解里（代价还不更小）
    keep: list[int] = []
    for i, ci in enumerate(cover):
        dominated = False
        for j, cj in enumerate(cover):
            if i == j:
                continue
            if ci <= cj and (ci != cj or j < i):
                dominated = True
                break
        if not dominated:
            keep.append(i)

    chosen: list[int] = []
    for minterm in sorted(ones):
        covering = [i for i in keep if minterm in cover[i]]
        if len(covering) == 1 and covering[0] not in chosen:
            chosen.append(covering[0])

    covered = set()
    for i in chosen:
        covered |= cover[i]
    remaining = ones - covered
    if not remaining:
        return [primes[i] for i in sorted(chosen)]

    order = sorted(keep, key=lambda i: (-len(cover[i]), literal_count(primes[i])))
    best: list[int] | None = None
    best_cost = sum(literal_count(primes[i]) for i in chosen) + sum(
        literal_count(primes[i]) for i in order
    ) + 1
    nodes = 0

    def search(rest: set[int], picked: list[int], cost: int) -> None:
        nonlocal best, best_cost, nodes

        nodes += 1
        if nodes > NODE_LIMIT or cost >= best_cost:
            return
        if not rest:
            best, best_cost = list(picked), cost
            return
        target = min(rest)
        for index in order:
            if index in picked or target not in cover[index]:
                continue
            search(rest - cover[index], picked + [index], cost + literal_count(primes[index]))

    search(remaining, list(chosen), sum(literal_count(primes[i]) for i in chosen))
    if best is not None:
        chosen = best
    return [primes[i] for i in sorted(set(chosen))]


def render(implicant: tuple, var_names: list[str]) -> str:
    """把蕴涵项渲染成 Verilog 可用的与项。"""

    terms = []
    for bit, name in zip(implicant, var_names):
        if bit is None:
            continue
        terms.append(name if bit == 1 else f"~{name}")
    return " & ".join(terms) if terms else "1'b1"


def sop(ones: set[int], dont_cares: set[int], var_names: list[str]) -> str:
    """求最小积之和表达式。"""

    n_vars = len(var_names)
    if not ones:
        return "1'b0"
    primes = prime_implicants(ones, dont_cares, n_vars)
    cover = minimum_cover(primes, ones, n_vars)
    if not cover:
        return "1'b0"
    if any(literal_count(item) == 0 for item in cover):
        return "1'b1"
    parts = [render(item, var_names) for item in cover]
    parts.sort(key=len, reverse=True)
    return " | ".join(parts)


VERILOG_LITERAL = re.compile(r"(\d+)'([bdhoBDHO])([0-9a-fA-FxXzZ_]+)")
_BASE = {"b": 2, "d": 10, "h": 16, "o": 8}


def _literal_to_int(match: re.Match[str]) -> str:
    digits = match.group(3).replace("_", "")
    if any(char in "xXzZ" for char in digits):
        return "0"
    return str(int(digits, _BASE[match.group(2).lower()]))


def xor_form(ones: set[int], dont_cares: set[int], var_names: list[str]) -> str | None:
    """识别"若干变量的异或"形式，返回形如 `a ^ b ^ c` 的表达式。

    为什么必须单独识别：**两级与或式（SOP）对异或函数根本无法压缩**——
    n 变量异或的 SOP 一定需要 2^(n-1) 个含 n 个字面量的与项。
    `Prob103`/`Prob122` 的卡诺图就是棋盘格（异或）图案，硬套 SOP 反而比逐格枚举还长。
    在布尔代数里它们各自都只有一个门，所以这里要换一种规范形。
    """

    n_vars = len(var_names)
    if not ones or n_vars == 0:
        return None
    universe = set(range(1 << n_vars))

    for mask in range(1, 1 << n_vars):
        targets = {index for index in universe if bin(index & mask).count("1") % 2 == 1}
        for candidate, wrap in ((targets, False), (universe - targets, True)):
            # 无关项允许被任意吸收：指定项必须被覆盖，覆盖到的多余项必须都是无关项
            if not ones <= candidate:
                continue
            if not (candidate - ones) <= dont_cares:
                continue
            names = [
                var_names[position]
                for position in range(n_vars)
                if (mask >> (n_vars - 1 - position)) & 1
            ]
            if not names:
                continue
            body = " ^ ".join(names)
            return f"~({body})" if wrap else body
    return None


def best_expr(ones: set[int], dont_cares: set[int], var_names: list[str]) -> tuple[str, str]:
    """SOP 与异或式取短者。返回 (表达式, 形式名)。"""

    table = sop(ones, dont_cares, var_names)
    xor = xor_form(ones, dont_cares, var_names)
    if xor and len(xor) < len(table):
        return xor, "xor"
    return table, "sop"


def evaluate(expr: str, env: dict[str, int], var_names: list[str]) -> int | None:
    """在给定输入赋值下求值，用于自证化简结果与原枚举等价。

    必须先还原 Verilog 字面量（`1'b0` 不是合法 Python），
    否则常量结果全被判错——这个坑第一次跑自证时就踩到了。
    """

    python_expr = VERILOG_LITERAL.sub(_literal_to_int, expr)
    for name in sorted(var_names, key=len, reverse=True):
        python_expr = _replace_token(python_expr, name, env.get(name, 0))
    try:
        return int(eval(python_expr, {"__builtins__": {}}, {})) & 1  # noqa: S307
    except Exception:
        return None


def _replace_token(text: str, name: str, value: int) -> str:
    """把标识符替换成常量，避免 a 与 ab 互相误替换。"""

    out: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith(name, i) and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            after = i + len(name)
            if after >= len(text) or not (text[after].isalnum() or text[after] == "_"):
                binary = format(value & 1, "b")
                out.append(f"0b{binary}")
                i = after
                continue
        out.append(text[i])
        i += 1
    return "".join(out)
