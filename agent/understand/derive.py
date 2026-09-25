"""按题型路由的确定性推导与校验工具（**零模型调用**）。

与 `table_contract.py` 的分工：
    - `table_contract` 面向"表格能直接算出契约"的情形（kmap / 真值表 / 波形）；
    - 本模块面向"表格给出了结构，但不足以安全地直接生成契约"的情形——
      它产出**可审计的结构事实**与**针对契约的校验结论**，而不是硬凑一份契约。

贯穿全模块的一条纪律：
    **能确定就产出，不能确定就拒绝并写明理由。**
    绝不生成"看起来有效、实际只覆盖一部分"的结论。

反面教材（都是实测踩到的）：
    - `Prob131` 题面里的 `z = (x^y)&x` 描述的是**子模块 A**，不是顶层
      （顶层 z = x|~y）。照抄会得到一份自信的错误契约。
    - `Prob151` 契约里 `prev_*` 滑窗实际匹配 1011，而题面要求 1101。
      结构清晰，语义全错。
"""

from __future__ import annotations

import itertools
import re

# 题面里"位模式"的上下文锚点。必须锚定，否则 "4 more bits"、"16x16" 这类数字会误命中。
PATTERN_AFTER = re.compile(
    r"(?:pattern|sequence|detect\w*|receiv\w*)\s*[\(\[]?\s*([01]{3,})\b", re.IGNORECASE
)
PATTERN_BEFORE = re.compile(
    r"\b([01]{3,})\b\s*[\)\]]?\s*(?:is\s+detected|is\s+received|appears|arrives)",
    re.IGNORECASE,
)
# 题面出现这些词说明描述的不是顶层，而是子模块/层次结构
SUBMODULE_HINT = re.compile(
    r"sub-?modules?|instantiat\w*|implemented with|hierarch\w*|"
    r"module\s+[A-D]\b|two\s+[A-D]\b",
    re.IGNORECASE,
)
BOOL_SENTENCE = re.compile(r"boolean function|logic function|boolean expression", re.IGNORECASE)
EXPR_ASSIGN = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*([A-Za-z0-9_&|^~!()\s']+?)\s*\.?\s*$")
OPERATORS = set("&|^~!")
CLOCKISH = re.compile(r"^(?:clk|clock|ck)$", re.IGNORECASE)
RESETISH = re.compile(r"^(?:a?reset|resetn|rst|rst_n|reset_n|nreset|clr|clear)$", re.IGNORECASE)


# ----------------------------------------------------------------- 基础工具

def is_clock(name: str) -> bool:
    return bool(CLOCKISH.match(name))


def is_reset(name: str) -> bool:
    return bool(RESETISH.match(name))


def _copy_edges(contract) -> dict[str, str]:
    """抽出"整名拷贝"赋值：{被赋值者: 来源}（`prev = data`）。

    只认整名拷贝（`prev = data`），不认带运算的赋值（`count = count + 1`）——
    后者不是移位链的一环。
    """

    edges: dict[str, str] = {}
    for signal in contract.signals.values():
        for command in signal.commands:
            match = re.fullmatch(r"([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)", command.action.strip())
            if match:
                edges.setdefault(match.group(1), match.group(2))
    return edges


def shift_chain(edges: dict[str, str], root: str, limit: int = 8) -> list[str] | None:
    """从 root 出发反向追出移位链，返回 **新 → 老** 的顺序。

    任一步出现歧义（同一来源被两个寄存器接收、或一个寄存器有多个来源）就返回 None。
    宁可判不出，也不猜顺序——顺序猜错会得出与事实相反的结论。
    """

    chain = [root]
    while len(chain) <= limit:
        children = [lhs for lhs, rhs in edges.items() if rhs == chain[-1]]
        if not children:
            break
        if len(children) > 1:
            return None
        chain.append(children[0])
    return chain if len(chain) >= 2 else None


# ----------------------------------------------------------------- 1 FSM 结构

def fsm_structure(tables: list, ports: list) -> dict | None:
    """从状态图 / 状态转移表抽出归一化的 FSM 结构。零 token。

    产出的是**题面里客观写着的事实**（状态集、转移、每个状态的输出标注、
    输出是挂状态还是挂转移），不是生成的契约。
    """

    diagram = next((t for t in tables if t.kind == "state_diagram"), None)
    table = next((t for t in tables if t.kind == "state_transition"), None)
    source = diagram or table
    if source is None:
        return None

    if diagram is not None:
        transitions = [
            {
                "from": cell.get("from"),
                "input": cell.get("input") or "",
                "to": cell.get("to"),
                "output": cell.get("output"),
                "scope": cell.get("scope"),
            }
            for cell in diagram.cells
        ]
        kind = "state_diagram"
    else:
        # 转移表的 cells 只有 {state, output}，转移关系在 rows 里（[from, in, to]）
        outputs = {cell.get("state"): cell.get("output") for cell in table.cells}
        transitions = [
            {
                "from": row[0],
                "input": row[1] if len(row) > 1 else "",
                "to": row[2] if len(row) > 2 else "",
                "output": outputs.get(row[0]) or None,
                "scope": "state" if outputs.get(row[0]) else None,
            }
            for row in table.rows
            if len(row) >= 3
        ]
        kind = "state_transition"

    transitions = [t for t in transitions if t["from"] and t["to"]]
    if not transitions:
        return None

    states: list[str] = []
    for item in transitions:
        for name in (item["from"], item["to"]):
            if name not in states:
                states.append(name)

    # 输出风格：挂在状态括号里 = Moore（只依赖当前状态）；挂在箭头条件后 = Mealy
    scopes = {t["scope"] for t in transitions if t["output"]}
    if scopes == {"state"}:
        style = "moore"
    elif scopes == {"transition"}:
        style = "mealy"
    elif scopes:
        style = "mixed"
    else:
        style = "unknown"

    return {
        "kind": kind,
        "states": states,
        "transitions": transitions,
        "output_style": style,
        "annotated_states": [t["from"] for t in transitions if t["output"]],
    }


def _annotation_target(text: str, ports: list) -> tuple[str, int | None] | None:
    """把状态图里的输出标注解析成 (信号名, 位号)。

    `g0=1` → ('g', 0)；`z=0` → ('z', None)；裸值 `1` → None（由调用方按唯一输出补全）。
    """

    if not text:
        return None
    token = text.split("=")[0].strip() if "=" in text else ""
    if not token:
        return None
    names = {p.name for p in ports}
    if token in names:
        return token, None
    match = re.fullmatch(r"([A-Za-z_]\w*?)(\d+)", token)
    if match and match.group(1) in names:
        return match.group(1), int(match.group(2))
    return None


def moore_output_issues(fsm: dict | None, contract, ports: list) -> list[dict]:
    """校验器：Moore 输出不该带输入守卫。

    这是 2026-09-20 人工核对留下的盲区之一。
    `Prob148` 的状态图把 `g0=1` 写在**状态括号**里（Moore：只看当前状态），
    参考实现也是 `assign g[0] = (state == B)`；而模型契约把 `g` 写成了
    只依赖 `r` 的优先级编码器——输出早了一拍。六层审计完全查不出这类错误。
    """

    if not fsm or fsm["output_style"] != "moore":
        return []

    # 只在"每个被标注状态的所有出边标注一致"时才下结论，否则语义不明确
    per_state: dict[str, set] = {}
    for item in fsm["transitions"]:
        if item["output"]:
            per_state.setdefault(item["from"], set()).add(item["output"])
    murky = [state for state, values in per_state.items() if len(values) > 1]
    if murky:
        return [
            {
                "layer": "fsm",
                "severity": "warning",
                "signal": "",
                "message": f"状态图里状态 {murky} 的出边标注不一致，无法判定输出是否 Moore，跳过该检查",
            }
        ]

    input_names = {p.name for p in ports if p.direction == "input" and not is_clock(p.name)
                   and not is_reset(p.name)}
    issues: list[dict] = []
    checked: set[str] = set()

    for item in fsm["transitions"]:
        decision = _annotation_target(item["output"] or "", ports)
        if decision is None:
            continue
        signal_name, _bit = decision
        if signal_name in checked or signal_name not in contract.signals:
            continue
        checked.add(signal_name)

        offending = [
            (command, token)
            for command in contract.signals[signal_name].commands
            for token in re.findall(r"[A-Za-z_]\w*", command.guard or "")
            if token in input_names
        ]
        if offending:
            command, token = offending[0]
            issues.append(
                {
                    "layer": "fsm",
                    "severity": "error",
                    "signal": signal_name,
                    "message": (
                        f"{signal_name} 在状态图里挂在状态上（Moore，只依赖当前状态），"
                        f"但守卫 `{command.guard}` 引用了输入信号 {token}——"
                        f"输出会早一拍"
                    ),
                }
            )
    return issues


# ----------------------------------------------------------------- 2 模式窗口

def extract_spec_pattern(prompt: str) -> str | None:
    """从题面抽出被检测的位模式。抽不到或有歧义返回 None。"""

    found = [m.group(1) for m in PATTERN_AFTER.finditer(prompt)]
    found += [m.group(1) for m in PATTERN_BEFORE.finditer(prompt)]
    unique = {item for item in found}
    if len(unique) != 1:
        return None
    pattern = unique.pop()
    return pattern if len(pattern) >= 3 else None


def pattern_window_issues(prompt: str, contract, ports: list) -> list[dict]:
    """校验器：契约里滑窗实际检测的模式，是否等于题面要求的模式。

    这是另一处人工核对留下的盲区。`Prob151` 题面要求检测 1101，
    契约写的是 `data=1 && prev=1 && prev_prev=0 && prev_prev_prev=1`，
    按滑窗顺序读出来其实是 **1011**。六层审计报 0 错误。

    做法：先从契约的整名拷贝还原移位链（谁比谁老），再按链的先后顺序
    从守卫里逐位读出实际模式。**任一环节不明确就放弃判断**。
    """

    pattern = extract_spec_pattern(prompt)
    if not pattern:
        return []

    # 只考虑数据输入，时钟/复位不属于任何数据链
    input_names = {
        p.name
        for p in ports
        if p.direction == "input" and not is_clock(p.name) and not is_reset(p.name)
    }
    edges = _copy_edges(contract)
    if not edges:
        return []

    for signal in contract.signals.values():
        for command in signal.commands:
            guard = command.guard or ""
            # 链头必须是守卫里唯一出现的数据输入（即"最新那一拍"）
            roots = [
                name
                for name in input_names
                if name in edges.values() and re.search(rf"\b{re.escape(name)}\b", guard)
            ]
            if len(roots) != 1:
                continue
            chain = shift_chain(edges, roots[0])
            if not chain or len(chain) < 4:
                continue

            used = [name for name in chain if re.search(rf"\b{re.escape(name)}\b", guard)]
            if len(used) < 3 or used != chain[: len(used)]:
                continue  # 必须是链的连续前缀，否则顺序判不准

            bits: dict[str, int] = {}
            for name in used:
                match = re.search(
                    rf"\b{re.escape(name)}\b\s*(?:==|=)\s*(?:1'b|1'd)?([01])\b", guard
                )
                if not match:
                    bits = {}
                    break
                bits[name] = int(match.group(1))
            if not bits or len(bits) != len(pattern):
                continue

            # used 是"新→老"，模式串按位到达顺序（老→新）拼接
            actual = "".join(str(bits[name]) for name in reversed(used))
            if actual != pattern:
                return [
                    {
                        "layer": "pattern",
                        "severity": "error",
                        "signal": signal.name,
                        "message": (
                            f"题面要求检测模式 {pattern}，但守卫 `{command.guard}` "
                            f"按滑窗顺序读出来是 {actual}"
                        ),
                    }
                ]
            return []
    return []


# ----------------------------------------------------------------- 3 布尔表达式

def bool_expr_candidate(prompt: str, sentences: list, ports: list) -> dict:
    """抽取"输出 = 布尔表达式"形式的直译候选。**不安全就拒绝**。

    `Prob131` 是这一工具存在的理由：题面里的 `z = (x^y)&x` 描述的是子模块 A，
    顶层 z 实际是 `x|~y`。只看这一句会得到一份自信的错误契约，
    所以必须检查题面是否在描述层次结构。
    """

    result: dict = {"applies": False, "candidates": [], "refusals": []}
    output_names = {p.name for p in ports if p.direction == "output"}
    port_names = {p.name for p in ports}
    if not output_names:
        return result

    hits = [s for s in sentences if BOOL_SENTENCE.search(s.text or "")]
    if not hits:
        return result
    result["applies"] = True

    if SUBMODULE_HINT.search(prompt):
        result["refusals"].append(
            "题面含子模块/层次结构描述，布尔表达式可能只适用于某个子模块，不可直译为顶层契约"
        )
        return result

    for sentence in hits:
        match = EXPR_ASSIGN.search(" ".join(sentence.text.split()))
        if not match:
            continue
        lhs, rhs = match.group(1), match.group(2).strip()
        if lhs not in output_names:
            result["refusals"].append(f"表达式左侧 {lhs} 不是输出端口")
            continue
        if not any(char in OPERATORS for char in rhs):
            result["refusals"].append(f"表达式 {rhs} 不含布尔运算符，不像布尔函数")
            continue
        identifiers = set(re.findall(r"[A-Za-z_]\w*", rhs))
        unknown = identifiers - port_names
        if unknown:
            result["refusals"].append(f"表达式引用了非端口标识符 {sorted(unknown)}")
            continue
        result["candidates"].append(
            {"signal": lhs, "expression": rhs, "evidence": [sentence.id]}
        )
    return result
