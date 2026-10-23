"""表驱动契约：从已解析的表格直接构造 golden 契约 DSL。

用途有两个，都重要：
    1. **基准**：模型写契约时，用它当标准答案比对（否则无从判断模型写对没有）；
    2. **直出**：这类题的契约是确定性的，连模型都不需要——读题环节可零 token 完成。

覆盖范围（组合类）：kmap / truth / waveform(可归并为映射的)。
状态机类（state_diagram / state_transition）需要先引入状态寄存器，另作处理。
lookup 表的值是自然语言（如 "left arrow"），无法直接落成赋值，跳过。

用法（在 agent/ 目录下）：
    python -m understand.table_contract --all
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from understand.contract import Command, Contract, SignalContract
from understand.derive import SUBMODULE_HINT
from understand.sentences import slice_prompt
from understand.tables import is_dont_care, parse_table


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_OUT = REPO_ROOT / "agent" / "outputs" / "contracts" / "golden_table"
BITS_ONLY = set("01xXzZ")


def _split_vars(text: str) -> list[str] | None:
    """把 kmap 的变量名拆成信号名。

    'bc'          → ['b','c']
    'x[2]x[3]'    → ['x[2]','x[3]']   （向量位选择写法，Prob113/116）
    其他形式       → None（拆不了，如实跳过，不猜）
    """

    if not text or text in {"row", "col"}:
        return None
    compact = text.replace(" ", "")
    if compact.isalpha():
        return list(compact)
    parts = re.findall(r"([A-Za-z_]\w*)\[(\d+)\]", compact)
    if parts and "".join(f"{name}[{idx}]" for name, idx in parts) == compact:
        return [f"{name}[{idx}]" for name, idx in parts]
    return None


HEX_DIGITS = set("0123456789abcdefABCDEF")


def _key_to_guard(key: str, inputs: list[str], widths: dict, total_bits: int) -> str | None:
    """把映射表的键转成守卫表达式。**转不了返回 None**——宁可整份跳过，也不猜。"""

    text = key.strip()
    if not text:
        return None
    # 1) 二进制串且长度等于输入总位宽：真值表/卡诺图归并后的常见形式
    if len(text) == total_bits and all(char in "01" for char in text):
        return f"{{{','.join(inputs)}}} == {total_bits}'b{text}"
    # 2) 只有一个输入信号时，键就是该信号的数值。波形表按列显示数值，
    #    纯 0-9 时十进制与十六进制同值，出现 a-f 则按十六进制解释。
    if len(inputs) == 1 and all(char in HEX_DIGITS for char in text):
        width = widths.get(inputs[0], 1)
        value = int(text, 16)
        if 0 <= value < (1 << width):
            return f"{inputs[0]} == {width}'d{value}"
    return None


def _value_literal(value: str, width: int) -> str | None:
    """把表格里的输出值转成 Verilog 字面量。转不了返回 None。"""

    text = value.strip().lower()
    if not text:
        return None
    if len(text) == width and all(char in "01" for char in text):
        return f"{width}'b{text}"
    if all(char in HEX_DIGITS for char in text):
        return f"{width}'h{text}"
    return None


def _base_name(var: str) -> str:
    """'x[2]' → 'x'；'a' → 'a'。用于校验 kmap 变量是否指向真实端口。"""

    match = re.fullmatch(r"([A-Za-z_]\w*)\[\d+\]", var)
    return match.group(1) if match else var


def _normalize_bit_selects(vars_list: list[str], widths: dict) -> list[str]:
    """把 1 起编号的位选择写法映射回端口位号。

    题面常用 x[1]..x[4] 标注 4 位端口（Prob116），这是从 1 开始编号，
    不是越界。只有某个向量变量的下标全部落在 1..width 且最大下标正好等于
    width 时，才判定为 1 起编号并整体减 1；其余情况原样返回，交给越界检查。
    """

    groups: dict[str, list[int]] = {}
    for var in vars_list:
        match = re.fullmatch(r"([A-Za-z_]\w*)\[(\d+)\]", var)
        if match:
            groups.setdefault(match.group(1), []).append(int(match.group(2)))
    one_based = {
        name
        for name, indices in groups.items()
        if widths.get(name, 1) > 1
        and indices
        and min(indices) >= 1
        and max(indices) == widths.get(name, 1)
    }
    if not one_based:
        return vars_list
    normalized = []
    for var in vars_list:
        match = re.fullmatch(r"([A-Za-z_]\w*)\[(\d+)\]", var)
        if match and match.group(1) in one_based:
            normalized.append(f"{match.group(1)}[{int(match.group(2)) - 1}]")
        else:
            normalized.append(var)
    return normalized


def _bits_guard(vars_row: list[str], vars_col: list[str], row_bits: str, col_bits: str) -> str | None:
    """构造形如 {b,c,a} == 3'b001 的守卫。位串里的 x 视为无关项。"""

    names = vars_row + vars_col
    bits = row_bits + col_bits
    if len(names) != len(bits) or any(bit not in BITS_ONLY for bit in bits):
        return None
    if all(bit in "xXzZ" for bit in bits):
        return None
    return f"{{{','.join(names)}}} == {len(bits)}'b{bits.lower()}"


def contract_from_tables(task_id: str, prompt: str, ports: list, sentences: list) -> tuple[Contract, list[str]]:
    """从题面里的表格构造契约。返回 (契约, 跳过原因列表)。"""

    contract = Contract(task_id=task_id)
    skipped: list[str] = []
    input_names = [p.name for p in ports if p.direction == "input"]
    output_names = [p.name for p in ports if p.direction == "output"]

    table_sentences = [s for s in sentences if s.kind == "table"]
    if not table_sentences or not output_names:
        return contract, ["无表格或无输出端口"]

    # 子模块陷阱：题面在描述层次结构时，表格可能只属于某个子模块，
    # 归到顶层端口上是错的。Prob131 就是这个坑——波形描述的是子模块 B，
    # 而顶层 z 是 A/B 两级门电路的组合，两者函数不同（表格推出 xnor，
    # 顶层实际是 x|~y）。这类题一律不表驱动。
    if SUBMODULE_HINT.search(prompt):
        return contract, [
            "题面描述了子模块/层次结构，表格可能只属于某个子模块，不能归到顶层端口"
        ]

    for sent in table_sentences:
        parsed = parse_table(sent.text, input_names, output_names)

        if parsed.kind == "kmap":
            vars_row = _split_vars(parsed.columns[0] if parsed.columns else "")
            vars_col = _split_vars(parsed.columns[1] if len(parsed.columns) > 1 else "")
            if vars_row is None and vars_col is None:
                skipped.append(f"S{sent.id}: kmap 变量名无法拆分 ({parsed.columns[:2]})")
                continue
            vars_row, vars_col = vars_row or [], vars_col or []
            # 卡诺图的变量名不一定都是端口：Prob093 的表用 a/b/c/d，但真实端口只有 c/d，
            # a/b 只是表里的抽象数据符号。若盲目当成信号，会生成引用不存在信号的守卫。
            port_names = {p.name for p in ports}
            unknown = [v for v in vars_row + vars_col if _base_name(v) not in port_names]
            if unknown:
                skipped.append(f"S{sent.id}: kmap 变量 {unknown} 不是端口，跳过")
                continue
            # 位选择变量还要查位号是否越界。题面里存在两种编号习惯：
            # 0 起（x[0]..x[3]）和 1 起（x[1]..x[4]，Prob116）。先把 1 起
            # 写法统一减到端口位号，再判越界；否则合法的 1 起写法会被误判成
            # 越界而整题放弃。
            widths = {p.name: max(p.width, 1) for p in ports}
            combined = _normalize_bit_selects(vars_row + vars_col, widths)
            vars_row, vars_col = combined[: len(vars_row)], combined[len(vars_row):]
            oob = []
            for v in vars_row + vars_col:
                match = re.fullmatch(r"([A-Za-z_]\w*)\[(\d+)\]", v)
                if match and int(match.group(2)) >= widths.get(match.group(1), 1):
                    oob.append(v)
            if oob:
                skipped.append(
                    f"S{sent.id}: kmap 变量 {oob} 超出端口位宽（题面变量命名有误），跳过")
                continue
            target = output_names[0]
            signal = SignalContract(name=target, style="combinational")
            dont_cares = 0
            for cell in parsed.cells:
                # 无关项格子不给守卫：**没有约束**才是 don't care 的正确表达。
                # 早先直接写成 `out = d`，等于断言"out 恒等于输入 d"——Prob125 的真错。
                if is_dont_care(cell.get("out", ""), 1):
                    dont_cares += 1
                    continue
                guard = _bits_guard(vars_row, vars_col, cell["row"], cell.get("col", ""))
                if guard is None:
                    continue
                signal.commands.append(
                    Command(guard=guard, action=f"{target} = {cell['out']}", evidence=[sent.id])
                )
            if signal.commands:
                contract.signals[target] = signal
                if dont_cares:
                    skipped.append(
                        f"S{sent.id}: kmap 有 {dont_cares} 个无关项格子未生成守卫（正确行为）"
                    )
            else:
                skipped.append(f"S{sent.id}: kmap 未能生成任何守卫")

        elif parsed.kind in {"truth", "waveform"}:
            if parsed.stateful:
                # 表格描述的是时序行为：或引用了上一拍取值（Qold / ~Qold），
                # 或同一输入组合对应了不同输出。组合式表驱动生成不出正确契约，
                # 如实跳过而不是硬凑——Prov056 的 JK 触发器就属于这一类。
                skipped.append(
                    f"S{sent.id}: {parsed.kind} 为时序行为（同一输入组合有不同输出，"
                    "或引用上一拍取值），不适用组合表驱动"
                )
                continue
            if not parsed.mapping:
                skipped.append(f"S{sent.id}: {parsed.kind} 无可用映射（时序或格式不符）")
                continue
            ins = input_names
            target = output_names[0]
            widths = {p.name: max(p.width, 1) for p in ports}
            total_bits = sum(widths.get(name, 1) for name in ins)
            signal = SignalContract(name=target, style="combinational")
            converted = 0
            dropped = 0
            for key, values in parsed.mapping.items():
                value = list(values.values())[0] if values else None
                if value is None:
                    dropped += 1
                    continue
                # 波形表开头的 x/z 行是仿真尚未驱动的无关项，不含行为信息；
                # 卡诺图/真值表里的  同理
                if is_dont_care(value, widths.get(target, 1)):
                    continue
                guard = _key_to_guard(key, ins, widths, total_bits)
                literal = _value_literal(value, widths.get(target, 1))
                if guard is None or literal is None:
                    dropped += 1
                    continue
                converted += 1
                signal.commands.append(
                    Command(guard=guard, action=f"{target} = {literal}", evidence=[sent.id])
                )
            # 关键：**不允许部分成功**。转不全就整份跳过，绝不留下一份看似有效、
            # 实际只覆盖了几分之一映射的契约——Prob126 曾经只留下 1 条（x 行），
            # 另外 8 条真实映射被静默丢弃，而它照样被计为"生成成功"。
            if converted and not dropped:
                contract.signals[target] = signal
            else:
                skipped.append(
                    f"S{sent.id}: {parsed.kind} 共 {len(parsed.mapping)} 行，"
                    f"其中 {dropped} 行无法确定转换，为避免残缺契约整份跳过"
                )

        else:
            skipped.append(f"S{sent.id}: {parsed.kind} 暂不支持表驱动")

    return contract, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从表格直接构造 golden 契约")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--task-id")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    tasks = (
        [args.task_id]
        if args.task_id
        else sorted(p.name[: -len("_prompt.txt")] for p in args.dataset_dir.glob("Prob*_prompt.txt"))
    )
    args.out.mkdir(parents=True, exist_ok=True)

    built, skipped_tasks = 0, []
    total_commands = 0
    written: set[str] = set()
    for task_id in tasks:
        text = (args.dataset_dir / f"{task_id}_prompt.txt").read_text(
            encoding="utf-8", errors="replace"
        )
        sentences, ports = slice_prompt(text)
        contract, skipped = contract_from_tables(task_id, text, ports, sentences)
        if not contract.signals:
            skipped_tasks.append({"task_id": task_id, "reasons": skipped[:2]})
            continue
        built += 1
        total_commands += sum(len(s.commands) for s in contract.signals.values())
        (args.out / f"{task_id}.json").write_text(
            json.dumps(contract.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        written.add(f"{task_id}.json")

    # 清掉本轮没有生成的旧文件。否则已被判为"不该生成"的契约会继续留在盘上，
    # 冒充有效结果——Prob130 就这样存活过一轮，还被计入"生成成功"。
    stale = [
        path
        for path in args.out.glob("*.json")
        if path.name not in written and not path.name.startswith("_")
    ]
    for path in stale:
        path.unlink()

    print(f"[golden 契约] {args.out}")
    print(f"  生成 {built}/{len(tasks)} 题，共 {total_commands} 条守卫动作")
    if stale:
        print(f"  清除陈旧产物 {len(stale)} 份: {sorted(p.name for p in stale)}")
    print(f"  未生成 {len(skipped_tasks)} 题（原因分布）:")
    reasons: dict[str, int] = {}
    for item in skipped_tasks:
        reason = item["reasons"][0].split(":")[-1].strip() if item["reasons"] else "未知"
        key = re.split(r"[，（(]", reason)[0].strip()
        reasons[key] = reasons.get(key, 0) + 1
    for key, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"    {key}: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
