"""表 → **最简**契约（零 token），并逐组合自证与枚举形式等价。

与 `table_contract.py` 的分工
-----------------------------
    - `table_contract` 产出**全枚举**契约：每个格子一条守卫。它是"忠实转录"，
      可以当作基准（golden），但很啰嗦——16 条守卫也表达不了一个 4 项 SOP。
    - 本模块产出**最简**契约：对每个输出取值求其指示函数的最小积之和。
      它是"化简"，必须自证与枚举形式逐组合等价。

为什么化简必须确定性
--------------------
`Prob050` 的模型把 8 条压成 5 条时漏掉一个条件，输入 `(a=0,b=0,c=1)` 判成 0
（卡诺图要求 1），而它的化简看起来毫无异常。化简交给模型是错的，交给 QM 才对。

输出形式
--------
每个"输出取值"一条守卫，守卫是该取值对应输入集合的最小 SOP：

    ALWAYS: q[3] = a[2] & ~a[1] | a[0]        [S4]     （单比特输出，用 ALWAYS）
    WHEN ~b & c | a: out = 1'b1               [S4]     （按取值分组）
    WHEN b & ~c & ~a: out = 1'b0              [S4]

守卫来自最小化，因此本身就是最简的；再用 `ALWAYS` 与否取决于是否单比特。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENT_DIR))

from understand.boolmin import best_expr
from understand.derive import SUBMODULE_HINT  # noqa: E402
from understand.contract import Command, Contract, SignalContract  # noqa: E402
from understand.sentences import slice_prompt  # noqa: E402
from understand.table_contract import HEX_DIGITS, _base_name, _split_vars  # noqa: E402
from understand.tables import is_dont_care, parse_table  # noqa: E402

DEFAULT_DATASET = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_OUT = AGENT_DIR / "outputs" / "contracts" / "minimized"
MAX_VARS = 10  # 超过就不做 QM（2^10 组合 + 覆盖搜索，再大不划算）


@dataclass
class MinimizeReport:
    task_id: str
    ok: bool = False
    signal: str = ""
    var_names: list[str] = field(default_factory=list)
    n_combos: int = 0
    n_specified: int = 0
    n_commands: int = 0
    literals: int = 0
    verified: bool = False
    notes: list[str] = field(default_factory=list)


def classify_value(text: str, width: int, port_names: set[str]) -> tuple[str, int | None]:
    """把表格取值分成三类：`('const', 值)` / `('dc', None)` / `('symbolic', None)`。

    "symbolic" 必须能识别出来并且**整份拒绝**——`Prob125` 的卡诺图格子写 `d`
    （题面明说 don't-care），若当成信号名会生成 `out = d`；若当成十六进制会得到 13。
    两种猜法都会产出一份自信但错误的契约，所以歧义时一律拒绝。
    """

    token = (text or "").strip().lower()
    if is_dont_care(token, width):
        return "dc", None
    if len(token) == width and all(char in "01" for char in token):
        return "const", int(token, 2)
    if all(char in HEX_DIGITS for char in token):
        # 单个字母既可能是无关项标记（上面已排除）也可能是信号名——不再猜
        if len(token) == 1 and token in port_names:
            return "symbolic", None
        return "const", int(token, 16)
    return "symbolic", None


def parse_value(text: str, width: int) -> int | None:
    """兼容旧调用：只区分常量与无关项。"""

    return classify_value(text, width, set())[1]


def _expand_cube(bits: str) -> list[int] | None:
    """把可能含 x 的位串展开成覆盖的最小项编号列表。"""

    if not bits or any(char not in "01xXzZ" for char in bits):
        return None
    positions = [i for i, char in enumerate(bits) if char in "xXzZ"]
    fixed = int("".join("0" if char in "xXzZ" else char for char in bits), 2)
    out = []
    for combo in range(1 << len(positions)):
        value = fixed
        for order, position in enumerate(positions):
            if (combo >> order) & 1:
                value |= 1 << (len(bits) - 1 - position)
        out.append(value)
    return out


def _bit_names(inputs: list[str], widths: dict[str, int]) -> list[str]:
    """把输入端口展开成位名表，高位在前。1 位端口直接用端口名。"""

    names: list[str] = []
    for name in inputs:
        width = widths.get(name, 1)
        if width == 1:
            names.append(name)
        else:
            names.extend(f"{name}[{bit}]" for bit in range(width - 1, -1, -1))
    return names


def table_rows(parsed, ports: list) -> tuple[list[str] | None, dict[int, str], str]:
    """把一张表抽象成 `(变量名表, {最小项编号: 输出值文本}, 拒绝原因)`。

    变量名表按高位在前排列，与题面里 `{a,b,c}` 的拼接顺序一致。
    拒绝原因非空表示"这张表不能安全化简"。
    """

    widths = {p.name: max(p.width, 1) for p in ports}
    inputs = [p.name for p in ports if p.direction == "input"]
    port_names = {p.name for p in ports}

    if parsed.kind == "kmap":
        vars_row = _split_vars(parsed.columns[0] if parsed.columns else "")
        vars_col = _split_vars(parsed.columns[1] if len(parsed.columns) > 1 else "")
        if vars_row is None and vars_col is None:
            return None, {}, f"kmap 变量名无法拆分 ({parsed.columns[:2]})"
        var_names = (vars_row or []) + (vars_col or [])
        # 卡诺图的变量名不一定都是端口：Prob093 的表用 a/b/c/d，真实端口只有 c/d，
        # a/b 只是表里的抽象行列标签。当成信号会生成引用不存在信号的守卫。
        unknown = [name for name in var_names if _base_name(name) not in port_names]
        if unknown:
            return None, {}, f"kmap 变量 {unknown} 不是端口，无法确定最小项语义"
        rows: dict[int, str] = {}
        for cell in parsed.cells:
            bits = f"{cell.get('row', '')}{cell.get('col', '')}"
            if len(bits) != len(var_names):
                continue
            for index in _expand_cube(bits) or []:
                rows[index] = cell.get("out", "")
        return (var_names, rows, "") if rows else (None, {}, "kmap 未取到任何格子")

    if parsed.kind in {"truth", "waveform"}:
        if parsed.stateful:
            return None, {}, f"{parsed.kind} 为时序行为，不适用组合化简"
        if not parsed.mapping:
            return None, {}, f"{parsed.kind} 无可用映射"
        first_key = next(iter(parsed.mapping))

        # 两种键形式：
        #   ① 位串——键的每一位对应一个输入位（波形表把每个输入按位列出来）
        #   ② 数值——只有一个输入信号时，键是该信号的数值（波形表按列显示 0/1/2/…）
        # 早先写成了 `len(first_key) > 2` 才算位串，把两字符的键（两个 1 位输入）挡在门外；
        # 又拿变量数与键长比较，把单输入的数值键也挡掉了。两处都是错的。
        if all(char in "01xXzZ" for char in first_key):
            var_names = _bit_names(inputs, widths)
            if len(var_names) != len(first_key):
                return None, {}, f"输入共 {len(var_names)} 位，与键长 {len(first_key)} 不符"
            rows: dict[int, str] = {}
            for key, values in parsed.mapping.items():
                if len(key) != len(var_names):
                    continue
                for index in _expand_cube(key) or []:
                    rows[index] = next(iter(values.values()), "")
        elif len(inputs) == 1 and all(
            char in HEX_DIGITS | {"x", "X"} for char in first_key
        ):
            width = widths.get(inputs[0], 1)
            var_names = [f"{inputs[0]}[{bit}]" for bit in range(width - 1, -1, -1)]
            rows = {}
            for key, values in parsed.mapping.items():
                if "x" in key.lower():
                    return None, {}, f"数值键含无关位 {key!r}，暂不展开"
                value = int(key, 16)
                if value >= (1 << width):
                    return None, {}, f"数值键 {key!r} 超出 {inputs[0]} 的 {width} 位"
                rows[value] = next(iter(values.values()), "")
        else:
            return None, {}, f"{parsed.kind} 的键形式无法对应到输入位（{first_key!r}）"

        return (var_names, rows, "") if rows else (None, {}, f"{parsed.kind} 未取到任何映射")

    return None, {}, f"{parsed.kind} 不参与化简"


def minimize_table(task_id: str, parsed, target: str, width: int, ports: list,
                   evidence: int) -> tuple[SignalContract | None, MinimizeReport]:
    """把一张表化简成一个信号的最简契约。"""

    report = MinimizeReport(task_id=task_id, signal=target)
    var_names, rows, reason = table_rows(parsed, ports)
    if not var_names or not rows:
        report.notes.append(reason or "表格无法抽象成最小项集合")
        return None, report
    if len(var_names) > MAX_VARS:
        report.notes.append(f"变量数 {len(var_names)} 超过上限 {MAX_VARS}，不做化简")
        return None, report

    report.var_names = var_names
    n_combos = 1 << len(var_names)
    report.n_combos = n_combos
    report.n_specified = len(rows)

    # 按输出取值分组，每组求指示函数的最小 SOP。
    # 出现符号值（既不是常量也不是无关项）就整份拒绝——猜不得。
    port_names = {p.name for p in ports}
    groups: dict[int, set[int]] = {}
    dont_cares = 0
    dont_care_set: set[int] = set()
    symbolic: set[str] = set()
    for index in sorted(rows):
        kind, value = classify_value(rows[index], width, port_names)
        if kind == "dc":
            dont_cares += 1
            dont_care_set.add(index)
            continue
        if kind == "symbolic":
            symbolic.add(rows[index].strip())
            continue
        groups.setdefault(value, set()).add(index)

    if symbolic:
        report.notes.append(
            f"表格取值含符号 {sorted(symbolic)}（既非常量也非无关项），整份拒绝化简"
        )
        return None, report
    if not groups:
        report.notes.append("表格里没有确定取值（全是无关项）")
        return None, report

    missing = n_combos - len(rows)
    if dont_cares:
        report.notes.append(f"表中有 {dont_cares} 个无关项格子，交给最小化自由使用")
    if missing:
        report.notes.append(
            f"有 {missing}/{n_combos} 个输入组合未在表中出现，按 0 处理（不擅自当无关项）"
        )

    signal = SignalContract(name=target, style="combinational")
    inputs = [p.name for p in ports if p.direction == "input"]
    widths = {p.name: max(p.width, 1) for p in ports}

    for value in sorted(groups):
        indices = groups[value]
        guard = _render_guard(indices, dont_care_set, var_names, inputs, widths, n_combos)
        literal = _value_literal(value, width)
        signal.commands.append(Command(guard=guard, action=f"{target} = {literal}",
                                       evidence=[evidence]))

    report.n_commands = len(signal.commands)
    report.literals = sum(0 if c.guard == "TRUE" else len(c.guard.split(" | "))
                          for c in signal.commands)
    return signal, report


def _render_guard(indices: set[int], dont_cares: set[int], var_names: list[str],
                  inputs: list[str], widths: dict, n_combos: int) -> str:
    """把最小项集合渲染成守卫。能写成数值比较就写成数值比较。"""

    if len(indices) == n_combos:
        return "TRUE"
    # 单点覆盖且只有一个输入信号：写成 `a == 3'd5`，比三位与项更可读
    if len(indices) == 1 and len(inputs) == 1:
        width = widths.get(inputs[0], 1)
        if width == len(var_names):
            index = next(iter(indices))
            return f"{inputs[0]} == {width}'d{index}"
    if len(indices) == 1:
        bits = format(next(iter(indices)), f"0{len(var_names)}b")
        return f"{{{','.join(var_names)}}} == {len(var_names)}'b{bits}"
    # 无关项可以让守卫自由吸收，能显著缩短表达式
    return best_expr(set(indices), dont_cares, var_names)[0]


def _value_literal(value: int, width: int) -> str:
    if width == 1:
        return f"1'b{value & 1}"
    return f"{width}'h{value:x}"


def minimize_text(task_id: str, prompt: str, ports: list, sentences: list
                  ) -> tuple[Contract, list[MinimizeReport]]:
    """对题面里所有可化简的表格产出最简契约。"""

    contract = Contract(task_id=task_id)
    reports: list[MinimizeReport] = []
    outputs = [p for p in ports if p.direction == "output"]
    inputs = [p.name for p in ports if p.direction == "input"]
    if not outputs:
        return contract, reports

    # 子模块陷阱（与 table_contract 同一道防线）：题面描述层次结构时，
    # 表格可能只属于某个子模块。Prob131 的波形是子模块 B 的，顶层 z 却是
    # A/B 组合出来的，函数并不相同。
    if SUBMODULE_HINT.search(prompt):
        reports.append(
            MinimizeReport(
                task_id=task_id,
                notes=["题面描述了子模块/层次结构，表格可能只属于子模块，不做化简"],
            )
        )
        return contract, reports

    for sent in [s for s in sentences if s.kind == "table"]:
        parsed = parse_table(sent.text, inputs, [p.name for p in outputs])
        if parsed.kind not in {"kmap", "truth", "waveform"}:
            continue
        target = outputs[0]
        signal, report = minimize_table(task_id, parsed, target.name, max(target.width, 1),
                                        ports, sent.id)
        if signal is None:
            reports.append(report)
            continue
        contract.signals[target.name] = signal
        report.ok = True
        reports.append(report)

    return contract, reports


def verify(task_id: str, minimized: Contract, enumerated: Contract, ports: list,
           sentences: list) -> tuple[bool, list[str]]:
    """自证：最简契约与枚举契约在**枚举契约给出确定值的组合**上必须完全相同。

    这是本模块唯一有说服力的正确性依据——不做这一步，化简就只是"看起来很短"。
    """

    from understand.simcompare import _enumerate, truth_table

    notes: list[str] = []
    combos = _enumerate(ports)
    if combos is None:
        return False, ["输入位宽过大，无法枚举，未能自证"]
    widths = {p.name: (p.width if p.width and p.width > 0 else 1) for p in ports}

    ok = True
    for name in enumerated.signals:
        if name not in minimized.signals:
            ok = False
            notes.append(f"{name} 在最简契约里缺失")
            continue
        expected = truth_table(enumerated, name, combos, widths)
        actual = truth_table(minimized, name, combos, widths)
        bad = [
            index
            for index in range(len(combos))
            if expected[index] is not None and expected[index] != actual[index]
        ]
        if bad:
            ok = False
            sample = combos[bad[0]]
            notes.append(
                f"{name} 有 {len(bad)} 个组合与原枚举不一致，例如 {sample} "
                f"枚举={expected[bad[0]]} 最简={actual[bad[0]]}"
            )
    return ok, notes


COMPARISON_GUARD = re.compile(r"^\{[^}]*\}\s*==\s*\d+'[bdho]", re.IGNORECASE)


def guard_cost(guard: str) -> int:
    """守卫的"字面量数"，用于与枚举形式公平比较。

    枚举守卫写的是整组比较（`{c,d,a,b} == 4'b0001`），要按**被比较的位数**计成本，
    否则会得出"枚举只要 1 个字面量"这种错误结论，进而误判化简没收益。
    """

    text = (guard or "").strip()
    if not text or text.upper() == "TRUE":
        return 0
    if COMPARISON_GUARD.match(text) and "{" in text and "}" in text:
        names = text[text.index("{") + 1: text.index("}")]
        return max(1, len([item for item in names.split(",") if item.strip()]))
    total = 0
    for term in re.split(r"[|]", text):
        total += len([lit for lit in re.split(r"[&^]", term) if lit.strip()])
    return total


def contract_cost(contract) -> int:
    return sum(guard_cost(c.guard) for s in contract.signals.values() for c in s.commands)


def should_adopt(proof: bool, min_cost: int, enum_cost: int | None) -> tuple[bool, str]:
    """采用化简结果的条件：**自证通过** 且 **比枚举更省**。两个缺一不可。

    没有基准（`enum_cost is None`）时必须不采用——无自证就不该被采用。
    早先这里默认采用，Prob131 因此在"未自证"的情况下照样产出了契约。
    """

    if not proof or enum_cost is None:
        return False, "未自证，不采用"
    if min_cost >= enum_cost:
        return False, f"最简形式 {min_cost} 字面量，枚举 {enum_cost} 个——并不更省，保留枚举"
    return True, ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="表 → 最简契约（含逐组合自证）")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--task-id")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--enum-dir", type=Path,
                    default=AGENT_DIR / "outputs" / "contracts" / "golden_table",
                    help="用于自证的枚举契约目录")
    args = ap.parse_args(argv)

    from understand.evaluate_contract import load_contract

    tasks = (
        [args.task_id]
        if args.task_id
        else sorted(p.name[: -len("_prompt.txt")] for p in args.dataset_dir.glob("Prob*_prompt.txt"))
    )
    args.out.mkdir(parents=True, exist_ok=True)

    built = verified = 0
    total_commands = 0
    rows: list[dict] = []
    for task_id in tasks:
        text = (args.dataset_dir / f"{task_id}_prompt.txt").read_text(
            encoding="utf-8", errors="replace")
        sentences, ports = slice_prompt(text)
        contract, reports = minimize_text(task_id, text, ports, sentences)
        if not contract.signals:
            continue
        built += 1
        n_commands = sum(len(s.commands) for s in contract.signals.values())
        total_commands += n_commands

        enum_path = args.enum_dir / f"{task_id}.json"
        proof, notes = False, ["无枚举契约可比对"]
        enum_cost = None
        if enum_path.is_file():
            enumerated = load_contract(enum_path)
            proof, notes = verify(task_id, contract, enumerated, ports, sentences)
            enum_cost = contract_cost(enumerated)
        adopted, reason = should_adopt(proof, contract_cost(contract), enum_cost)
        if reason:
            notes.append(reason)
        verified += int(proof)

        if adopted:
            (args.out / f"{task_id}.json").write_text(
                json.dumps(contract.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append({
            "adopted": adopted,
            "enum_cost": enum_cost,
            "min_cost": contract_cost(contract),
            "task_id": task_id,
            "n_commands": n_commands,
            "verified": proof,
            "var_names": reports[0].var_names if reports else [],
            "notes": [n for r in reports for n in r.notes] + notes,
        })
        flag = "自证通过" if proof else "自证未过"
        mark = "采用" if adopted else "不采用(不比枚举更省)"
        print(f"  {task_id:<28} {n_commands} 条守卫  {flag}  {mark}")
        for note in rows[-1]["notes"]:
            print(f"       · {note}")

    adopted_n = sum(1 for r in rows if r["adopted"])
    # 清掉本轮不再产出的旧文件。这条规则在 table_contract 上踩过一次坑，
    # 新模块同样必须遵守——否则上一轮被判为"不该生成"的契约会留在盘上冒充结果。
    written = {r["task_id"] for r in rows if r["adopted"]}
    stale = [
        path
        for path in args.out.glob("*.json")
        if path.name not in {f"{name}.json" for name in written}
        and not path.name.startswith("_")
    ]
    for path in stale:
        path.unlink()
    if stale:
        print(f"  清除陈旧产物 {len(stale)} 份: {sorted(p.name for p in stale)}")

    print(f"\n可化简 {built} 题；自证通过 {verified}/{built}；最终采用 {adopted_n} 题")
    print(f"[输出] {args.out}")
    (args.out / "_summary.json").write_text(
        json.dumps({"built": built, "verified": verified, "rows": rows},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
