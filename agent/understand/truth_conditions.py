"""真值条件枚举 → 契约。

处理 "generates a logic-1 when 2, 7, or 15 appears on the inputs" 这类题面：
三个集合（为 1 / 为 0 / 无关项）分别用 Quine-McCluskey 化简成最小 SOP 守卫。
无关项（"3, 8, 11, and 12 never occur"）交给化简器自由吸收。

自证不过就整份拒绝——与 table_contract / minimize 同一条纪律：
这里产的数字看着像枚举题的答案，错了是静默的，必须逐组合比对。

注意 "0 输出"（out_pos）的写法：题面要求 minimum product-of-sums，
但契约只描述**行为**——`WHEN <zeros 的最小 SOP>: out_pos = 0` 与 POS
在仿真上等价，实现形式由写码步决定。
"""

from __future__ import annotations

import re

from understand.boolmin import best_expr, evaluate
from understand.contract import Command, Contract, SignalContract

TC_ONES = re.compile(
    r"logic-?1\s+when\s+([^.;]{2,80}?)\s+(?:appears?|on\s+the\s+inputs)", re.IGNORECASE)
TC_ZEROS = re.compile(r"logic-?0\s+when\s+([^.;]{2,80}?)\s+appears?", re.IGNORECASE)
TC_DONT_CARE = re.compile(r"numbers?\s+([^.;]{2,60}?)\s+never\s+occur", re.IGNORECASE)


def _numbers(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", text or "")]


def _env_for(x: int, inputs: list[str]) -> dict[str, int]:
    """枚举值 → 输入赋值。题面约定第一个输入是最高位（7 = a,b,c,d = 0,1,1,1）。"""
    n_bits = len(inputs)
    return {name: (x >> (n_bits - 1 - i)) & 1 for i, name in enumerate(inputs)}


def truth_conditions_contract(
    task_id: str,
    prompt: str,
    ports: list,
    sentences: list,
) -> tuple[Contract | None, list[str]]:
    """展开真值条件枚举。返回 (契约, 说明)；拒绝时契约为 None 并给出理由。"""

    notes: list[str] = []

    ones_m = TC_ONES.search(prompt)
    if not ones_m:
        return None, ["题面没有 logic-1 when <数字列表> 形态"]
    ones = _numbers(ones_m.group(1))

    zeros_m = TC_ZEROS.search(prompt)
    zeros = _numbers(zeros_m.group(1)) if zeros_m else []

    dc_m = TC_DONT_CARE.search(prompt)
    dc = _numbers(dc_m.group(1)) if dc_m else []

    if not zeros and not dc:
        notes.append("题面只给了为 1 的枚举，其余按 0 处理（未见 0 枚举与无关项）")

    # 被比较的输入向量：全部 1 位输入按声明顺序拼接，第一个是最高位
    inputs = [p.name for p in ports if p.direction == "input" and (p.width or 1) == 1]
    n_bits = len(inputs)
    if n_bits == 0:
        return None, ["没有 1 位输入可拼成被比较的向量"]

    limit = 1 << n_bits
    ones_set, zeros_set, dc_set = set(ones), set(zeros), set(dc)
    overlap = (ones_set & zeros_set) | (ones_set & dc_set) | (zeros_set & dc_set)
    if overlap:
        return None, [f"枚举集合交叠 {sorted(overlap)}，题面自相矛盾"]
    out_of_range = sorted((ones_set | zeros_set | dc_set) - set(range(limit)))
    if out_of_range:
        return None, [f"枚举值 {out_of_range} 超出 {n_bits} 位输入（0..{limit - 1}）的范围"]

    # 证据句：包含枚举描述或无关项说明的句子
    evidence = [
        s.id for s in sentences
        if re.search(r"logic-?[01]\s+when\s+\d", s.text, re.IGNORECASE)
        or re.search(r"never\s+occur", s.text, re.IGNORECASE)
    ] or ([s.id for s in sentences if s.kind == "text"][:1] or [0])

    def _sop(on: set[int]) -> str:
        expr, _ = best_expr(set(on), set(dc_set), inputs)
        return expr

    sop_sop = _sop(ones_set)                 # out_sop = 1 的条件
    sop_zeros = _sop(zeros_set) if zeros_set else ""

    # ---- 自证：逐组合比对契约求值与枚举定义（无关项组合跳过）----
    for x in range(limit):
        if x in dc_set:
            continue
        env = _env_for(x, inputs)
        want_sop = 1 if x in ones_set else 0
        got = evaluate(sop_sop, env, inputs)
        if got != want_sop:
            return None, [f"自证失败：{env} 期望 out_sop={want_sop} 实得 {got}"]
        if zeros_set:
            # out_pos 的守卫是 zeros 的 SOP：守卫命中 ⇔ 应输出 0。
            # 这里比对的是「守卫是否命中」，不是 out_pos 的值——两者极性相反。
            want_hit = 1 if x in zeros_set else 0
            got_pos = evaluate(sop_zeros, env, inputs)
            if got_pos != want_hit:
                return None, [f"自证失败：{env} 期望 out_pos 守卫命中={want_hit} 实得 {got_pos}"]

    contract = Contract(task_id=task_id)

    def _emit(name: str, guard: str, on_value: str, else_value: str) -> None:
        signal = SignalContract(name=name, style="combinational")
        signal.commands.append(
            Command(guard=guard, action=f"{name} = {on_value}", evidence=list(evidence)))
        signal.commands.append(
            Command(guard="", action=f"{name} = {else_value}", evidence=list(evidence)))
        contract.signals[name] = signal

    _emit("out_sop", sop_sop, "1", "0")
    if zeros_set:
        _emit("out_pos", sop_zeros, "0", "1")

    notes.append(
        f"枚举展开：1@{sorted(ones_set)} 0@{sorted(zeros_set)} dc@{sorted(dc_set)}，"
        f"自证 {limit - len(dc_set)}/{limit} 组合通过"
    )
    return contract, notes
