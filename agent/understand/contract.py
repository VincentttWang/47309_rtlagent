"""行为契约：散文 → 逐信号的有序守卫动作 + 原文引用。

这是 M2 的产物定义与校验器，本身**不调模型**——模型只负责产出 DSL 文本，
解析与审计全部由这里确定性完成。这样模型换掉、变笨、格式漂移，
校验器的结论依然可信。

DSL 格式（模型输出须包在 ```contract ... ``` 内）：

    SIGNAL: out
      STYLE: combinational
      CLOCK: none
      RESET: none
      WHEN sel=0: out = a          [S3]
      WHEN sel=1: out = b          [S4]

    SIGNAL: q
      STYLE: sequential
      CLOCK: clk pos
      RESET: areset async high
      WHEN areset: q = 0           [S6]
      WHEN en: q = d               [S7]

要点：
    - 每条 WHEN 必须带 [S..] 句号引用，指向题面里真实存在的句子；
    - 行序即优先级（对应 RTL 里的 if/else-if 链）；
    - 组合信号的 CLOCK/RESET 必须为 none，时序信号必须给出时钟。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path


STYLES = {"combinational", "sequential", "latch"}
SYNC_KINDS = {"sync", "async", "none"}
RESET_LEVELS = {"high", "low", "none"}

SIGNAL_LINE = re.compile(r"^\s*SIGNAL:\s*(?P<name>\w+)\s*$", re.IGNORECASE)
FIELD_LINE = re.compile(
    r"^\s*(?P<key>STYLE|CLOCK|RESET):\s*(?P<value>.+?)\s*$", re.IGNORECASE
)
COMMAND_LINE = re.compile(
    r"^\s*(?P<kw>WHEN|ELSE|ALWAYS)\b\s*(?P<guard>[^:]*?)\s*:\s*(?P<action>.+?)\s*$",
    re.IGNORECASE,
)
# 引用列表的每一项都可能带 S 前缀：[S5,S6] 和 [S3,S4,S6] 都要认。
# 早先写成 `S[\d,\s]*\d` 只容忍"一个 S + 数字列表"，模型输出的 [S5,S6] 全部解析失败，
# 散文题因此全军覆没——而 golden 的 self-render 恰好是 [S4] 单引用，掩盖了这个缺陷。
CITATION = re.compile(r"\[(?P<ids>[Ss]\s*\d+(?:\s*[,，]\s*[Ss]?\s*\d+)*)\]\s*$")
IDENT = re.compile(r"(?<![A-Za-z0-9_$])[A-Za-z_]\w*")
# 提取标识符前必须先剔除 Verilog 字面量，否则 16'h1232 里的 "h1232"、
# 1'b1 里的 "b1" 会被当成"未声明的信号"，造成大量误报。
VERILOG_LITERAL = re.compile(r"\d+\s*'[bdhoBDHO][0-9a-fA-FxXzZ_]+")
KEYWORDS = {"if", "else", "begin", "end", "case", "endcase", "posedge", "negedge",
            "always", "assign", "wire", "reg", "logic", "and", "or", "not", "xor",
            # 布尔常量：模型常写 `WHEN true:` 表示无条件，不该被当成未声明的信号。
            # IDENT 的负向后视已经跳过了 $countones 这类系统函数名。
            "true", "false"}


@dataclass
class Command:
    guard: str
    action: str
    evidence: list[int] = field(default_factory=list)
    raw: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SignalContract:
    name: str
    style: str = "combinational"
    clock: str = "none"
    clock_edge: str = ""
    reset: str = "none"
    reset_kind: str = "none"
    reset_level: str = "none"
    commands: list[Command] = field(default_factory=list)
    confidence: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Contract:
    task_id: str = ""
    module: str = "TopModule"
    signals: dict[str, SignalContract] = field(default_factory=dict)
    unresolved: list[int] = field(default_factory=list)
    notes: str = ""
    # 契约里合法出现、但既非端口也非信号名的标识符。FSM 契约的符号状态名
    # （A / OFF / S1 ...）是状态字面量而非信号，审计的标识符扫描必须豁免。
    extra_identifiers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "module": self.module,
            "signals": {k: v.to_dict() for k, v in self.signals.items()},
            "unresolved": self.unresolved,
            "notes": self.notes,
            "extra_identifiers": self.extra_identifiers,
        }


def _split_citation(text: str) -> tuple[str, list[int]]:
    match = CITATION.search(text)
    if not match:
        return text.strip(), []
    ids = [int(part) for part in re.findall(r"\d+", match.group("ids"))]
    return text[: match.start()].strip(), ids


def parse_contract(text: str, task_id: str = "") -> tuple[Contract, list[str]]:
    """解析 DSL。返回 (契约, 解析错误)。错误非空时应把原文退回模型重写。"""

    errors: list[str] = []
    fenced = re.search(r"```contract\s*\n(.*?)```", text, re.DOTALL)
    body = fenced.group(1) if fenced else text

    contract = Contract(task_id=task_id)
    current: SignalContract | None = None

    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        signal_match = SIGNAL_LINE.match(line)
        if signal_match:
            name = signal_match.group("name")
            if name in contract.signals:
                errors.append(f"信号 {name} 重复定义")
            current = SignalContract(name=name)
            contract.signals[name] = current
            continue

        if current is None:
            if line.startswith(("SIGNAL", "STYLE", "WHEN", "ELSE", "ALWAYS")):
                errors.append(f"在 SIGNAL 之前出现内容: {line}")
            continue

        field_match = FIELD_LINE.match(line)
        if field_match:
            key = field_match.group("key").upper()
            value = field_match.group("value").strip()
            if key == "STYLE":
                style = value.lower()
                if style not in STYLES:
                    errors.append(f"{current.name}: STYLE 非法 {value!r}")
                else:
                    current.style = style
            elif key == "CLOCK":
                parts = value.split()
                if parts and parts[0].lower() != "none":
                    current.clock = parts[0]
                    current.clock_edge = parts[1].lower() if len(parts) > 1 else "pos"
            else:  # RESET
                parts = value.split()
                if parts and parts[0].lower() != "none":
                    current.reset = parts[0]
                    current.reset_kind = parts[1].lower() if len(parts) > 1 else "sync"
                    # 未写明电平时记 none（未知），不要擅自默认成 high。
                    # 之前默认 high，导致 Prob148（题面 active-low、模型写 resetn == 0，
                    # 本来是对的）被误报成"电平矛盾"。
                    current.reset_level = parts[2].lower() if len(parts) > 2 else "none"
            continue

        command_match = COMMAND_LINE.match(line)
        if command_match:
            action, evidence = _split_citation(command_match.group("action"))
            guard = command_match.group("guard").strip()
            if not evidence:
                errors.append(f"{current.name}: 缺少 [S..] 句号引用 → {line}")
            current.commands.append(
                Command(
                    guard=guard,
                    action=action,
                    evidence=evidence,
                    raw=line,
                )
            )
            continue

        errors.append(f"{current.name}: 无法识别的行 → {line}")

    return contract, errors


# ------------------------------------------------------------------ 五层审计

# 枚举式需求句（"(1) load: ..." / "[2] ..."）。这类句子是题面的硬性功能条目，
# 一条都没被引用就说明契约漏掉了整块功能——Prob144 的 4 条生命游戏规则就是这样丢的，
# 而当时审计一条错误都没报。
ENUM_REQ = re.compile(r"^\s*[\(\[]\s*(\d+)\s*[\)\]]")
# 兜底分支：它之后的所有子句都不会被执行（DSL 行序即优先级、首个命中即胜）
CATCH_ALL = {"true", "1", "1'b1", "always", "else", "otherwise"}


def _normalize_guard(guard: str) -> str:
    """归一化守卫，用于识别"同一条件写了两遍"。

    DSL 首个命中即胜，重复守卫意味着后面那条是死代码——
    Prob082 的 LFSR 写了 4 条 `reset = 0`，实际只有第一条生效，
    整个移位逻辑全被吞掉，而审计当时报 0 错误。
    """

    text = guard.strip().lower()
    text = re.sub(r"\s+", "", text)
    text = text.replace("==", "=")
    text = text.strip("()")
    return text


def _is_pure_reset_guard(guard: str, reset_name: str) -> bool:
    """守卫是否"只在判断复位信号本身"。

    必须区分复位动作与 else 分支：`WHEN reset = 1: q = 0` 是复位动作，
    而 `WHEN reset = 0 and q < 9: q = q+1` 只是复位未生效时的正常分支，
    它的极性天然相反。不区分就会把 Prob040 这种完全正确的契约判成电平矛盾。
    """

    text = re.sub(r"[(){}]", " ", guard)
    text = re.sub(rf"\b{re.escape(reset_name)}\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"==|!=|=|&&|\|\||[!~]|\b1'b[01]\b|\b[01]\b|\band\b|\bor\b|\bnot\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    return not text.strip()


def _reset_polarity(guard: str, reset_name: str) -> str | None:
    """判断守卫里对复位信号是按高电平还是低电平判断的。判断不出返回 None。"""

    g = guard.strip()
    name = re.escape(reset_name)
    if re.fullmatch(rf"[!~]\s*{name}", g, re.IGNORECASE):
        return "low"
    if re.search(rf"[!~]\s*{name}\b", g, re.IGNORECASE):
        return "low"
    if re.search(rf"\b{name}\b\s*(?:==|=)\s*1\s*'?b?1?", g, re.IGNORECASE):
        return "high"
    if re.search(rf"\b{name}\b\s*(?:==|=)\s*0\s*'?b?0?", g, re.IGNORECASE):
        return "low"
    if re.fullmatch(rf"\s*{name}\s*", g, re.IGNORECASE):
        return "high"
    return None


def _action_is_zero(action: str) -> bool:
    """动作是否把信号清零（`q = 0` / `q = 3'b000` / `q = 16'd0` / `q = 16'h0000`）。"""

    m = re.fullmatch(r"\s*[A-Za-z_]\w*\s*=\s*(.+?)\s*", action)
    if not m:
        return False
    value = m.group(1).strip().lower()
    if value in {"0", "'b0", "1'b0"}:
        return True
    m2 = re.fullmatch(r"\d+'([bhod])([0-9a-fxz_]+)", value)
    if m2:
        digits = m2.group(2).replace("_", "")
        if not digits or set(digits) & {"x", "z"}:
            return False
        base = {"b": 2, "o": 8, "d": 10, "h": 16}[m2.group(1)]
        try:
            return int(digits, base) == 0
        except ValueError:
            return False
    return False


def audit(
    contract: Contract,
    *,
    ports: list,
    n_sentences: int,
    timing_tags: list[str] | None = None,
    sentences: list | None = None,
    spec_reset_level: str = "none",
) -> list[dict]:
    """对契约做规则审计。每一层对应用户/VeriRefine 讨论过的一类错误。

    1 soundness   溯源：引用必须指向真实存在的句号
    2 completeness 完整：每个输出端口都要有契约、复位要有动作、枚举需求句要被引用
    3 consistency 一致：组合不得带时钟复位、时序必须有时钟、action 只引用已知信号
    4 timing      时序：时钟/复位写法与题面 tag 不得矛盾、复位电平不得自相矛盾
    5 hygiene     卫生：每条守卫动作必须有 guard（除无条件赋值的 ELSE/ALWAYS）
    6 priority    优先级：守卫不得重复、兜底分支必须置末

    后三条是 2026-09-20 的人工逐条核对补出来的——此前的五层审计对
    Prob082（重复守卫 + 抽头全错）、Prob085（复位类型与极性都错）、
    Prob144（4 条功能规则一条没写）都报 0 错误。
    """

    issues: list[dict] = []
    timing_tags = list(timing_tags or [])
    port_names = {p.name for p in ports}
    outputs = [p.name for p in ports if p.direction == "output"]

    def add(layer: str, severity: str, message: str, signal: str = "") -> None:
        issues.append(
            {"layer": layer, "severity": severity, "signal": signal, "message": message}
        )

    # 1 soundness
    for signal in contract.signals.values():
        for command in signal.commands:
            for sid in command.evidence:
                if not 0 <= sid < n_sentences:
                    add("soundness", "error",
                        f"引用句号 S{sid} 不存在（题面共 {n_sentences} 句）", signal.name)
            if not command.evidence:
                add("soundness", "error", f"守卫动作缺少溯源引用：{command.raw}", signal.name)

    # 2 completeness
    for name in outputs:
        # next_state[0..k] 这类按位信号合起来覆盖向量端口 next_state
        covered = any(
            sig == name or sig.startswith(name + "[")
            for sig in contract.signals
        )
        if not covered:
            add("completeness", "error", f"输出 {name} 没有任何行为契约")
    for name, signal in contract.signals.items():
        if name not in port_names:
            add("completeness", "warning", f"{name} 不在端口列表里（内部信号？）")
        if not signal.commands:
            add("completeness", "error", f"{name} 没有任何守卫动作", name)
        # 声明了复位却不写复位动作 —— 复位值就没人规定了。寄存器复位到 0 是常见默认，
        # 但 Prob082 要求复位到 32'h1，漏写就是致命错误，所以必须显式给出。
        if signal.reset != "none" and signal.commands:
            has_reset_action = any(
                _reset_polarity(command.guard, signal.reset) is not None
                for command in signal.commands
            )
            if not has_reset_action:
                add("completeness", "error",
                    f"{name} 声明了复位 {signal.reset}，但没有任何一条守卫描述复位动作"
                    "（复位值未规定）", name)

    # 2b 枚举需求句覆盖：题面里 "(1) ... (2) ..." 这类硬性功能条目必须都被引用
    if sentences:
        cited = {
            sid
            for signal in contract.signals.values()
            for command in signal.commands
            for sid in command.evidence
        }
        for sentence in sentences:
            if getattr(sentence, "kind", "") != "text":
                continue
            match = ENUM_REQ.match(sentence.text or "")
            if not match:
                continue
            if sentence.id not in cited:
                snippet = " ".join((sentence.text or "").split())[:60]
                add("completeness", "error",
                    f"题面需求条目 ({match.group(1)}) 未被任何守卫引用：{snippet}")

    # 3 consistency
    for signal in contract.signals.values():
        for command in signal.commands:
            for token in IDENT.findall(VERILOG_LITERAL.sub(" ", command.action)):
                if token.lower() in KEYWORDS:
                    continue
                if token in port_names or token in contract.signals:
                    continue
                if token in getattr(contract, "extra_identifiers", []):
                    continue
                if token == signal.name:
                    continue
                # 引用了既不是端口、也不是本契约声明信号的标识符 —— 这是错误而非提醒。
                # 实测价值：正是这条把表驱动生成器的一个 bug 顶了出来
                # （Prob093 用它把卡诺图的抽象变量 a/b 当成了真实信号）。
                add("consistency", "error",
                    f"{signal.name} 的动作引用了未声明的信号 {token}", signal.name)

    # 4 timing
    for signal in contract.signals.values():
        if signal.style == "combinational" and (
            signal.clock != "none" or signal.reset != "none"
        ):
            add("timing", "error",
                f"组合信号 {signal.name} 不应带时钟/复位", signal.name)
        if signal.style in {"sequential", "latch"} and signal.clock == "none":
            add("timing", "error", f"{signal.style} 信号 {signal.name} 未指定时钟", signal.name)
        if signal.clock != "none" and signal.clock_edge not in {"pos", "neg"}:
            add("timing", "error",
                f"{signal.name} 时钟边沿非法：{signal.clock_edge!r}", signal.name)
        if signal.reset != "none":
            # 复位电平检查。基准优先取**题面**明写的电平（active high/low、resetn 之类），
            # 题面没说才退回契约自己声明的。只查"纯复位守卫"——else 分支的极性天然相反。
            spec_level_known = spec_reset_level in {"high", "low"}
            expected = spec_reset_level if spec_level_known else signal.reset_level
            if expected in {"high", "low"}:
                for command in signal.commands:
                    if not _is_pure_reset_guard(command.guard, signal.reset):
                        continue
                    polarity = _reset_polarity(command.guard, signal.reset)
                    if polarity is None or polarity == expected:
                        continue
                    source = "题面" if spec_level_known else "契约"
                    add("timing", "error",
                        f"{signal.name} 的复位电平：{source}为"
                        f"{'高' if expected == 'high' else '低'}电平，"
                        f"但守卫 `{command.guard}` 按"
                        f"{'低' if polarity == 'low' else '高'}电平判断", signal.name)

    # 4b 复位类型与题面矛盾。只有拿到题面时序标签时才有意义——
    # 早先这个参数从没被任何调用方传过，等于这条检查从未生效。
    if timing_tags:
        spec_async = "reset_async" in timing_tags
        spec_sync = "reset_sync" in timing_tags
        for signal in contract.signals.values():
            if signal.reset == "none":
                continue
            if signal.reset_kind == "sync" and spec_async and not spec_sync:
                add("timing", "error",
                    f"{signal.name} 声明同步复位，但题面明确写的是异步复位", signal.name)
            elif signal.reset_kind == "async" and spec_sync and not spec_async:
                add("timing", "error",
                    f"{signal.name} 声明异步复位，但题面明确写的是同步复位", signal.name)
            elif not spec_async and not spec_sync:
                add("timing", "warning",
                    f"{signal.name} 声明了复位类型 {signal.reset_kind}，但题面未出现复位类型特征",
                    signal.name)

    # 4c 时钟边沿与题面矛盾。题面只出现下降沿（没提上升沿）时，契约却按 pos 声明。
    # 记 warning 而非 error：个别题面会同时描述两种沿（如"上升沿采样、下降沿输出"），
    # 只在 tag 单边时这条才可靠。
    if timing_tags and "edge_neg" in timing_tags and "edge_pos" not in timing_tags:
        for signal in contract.signals.values():
            if (signal.style == "sequential" and signal.clock != "none"
                    and signal.clock_edge == "pos"):
                add("timing", "warning",
                    f"{signal.name} 按 {signal.clock} 上升沿声明，"
                    "但题面只出现了下降沿描述", signal.name)

    # 4d 题面明说复位值非零，契约的纯复位动作却清零。
    if timing_tags and "reset_value_nonzero" in timing_tags:
        for signal in contract.signals.values():
            if signal.reset == "none":
                continue
            for command in signal.commands:
                if not _is_pure_reset_guard(command.guard, signal.reset):
                    continue
                if _action_is_zero(command.action):
                    add("timing", "error",
                        f"{signal.name} 的复位动作 `{command.action}` 清零，"
                        "但题面明确说复位值为非零", signal.name)

    # 5 hygiene
    for signal in contract.signals.values():
        for command in signal.commands:
            if not command.guard and command.raw and not command.raw.upper().startswith(
                ("ELSE", "ALWAYS")
            ):
                add("hygiene", "warning", f"守卫为空：{command.raw}", signal.name)

    # 6 priority —— DSL 首个命中即胜，重复守卫会让后面的子句变成死代码
    for signal in contract.signals.values():
        seen: dict[str, int] = {}
        for index, command in enumerate(signal.commands):
            key = _normalize_guard(command.guard)
            if not key:
                continue
            if key in CATCH_ALL:
                if index != len(signal.commands) - 1:
                    add("priority", "error",
                        f"{signal.name} 第 {index + 1} 条是无条件兜底，"
                        f"其后 {len(signal.commands) - index - 1} 条永远不会生效", signal.name)
                continue
            if key in seen:
                add("priority", "error",
                    f"{signal.name} 的守卫 `{command.guard}` 与第 {seen[key] + 1} 条重复，"
                    f"本条为死代码（首个命中即胜）", signal.name)
            else:
                seen[key] = index

    return issues


def render_dsl(contract: Contract) -> str:
    """把契约渲染回 DSL 文本。用于落盘、喂给比对、以及 stub 自测。"""

    lines: list[str] = []
    for signal in contract.signals.values():
        lines.append(f"SIGNAL: {signal.name}")
        lines.append(f"  STYLE: {signal.style}")
        clock = (
            "none"
            if signal.clock == "none"
            else f"{signal.clock} {signal.clock_edge or 'pos'}"
        )
        lines.append(f"  CLOCK: {clock}")
        reset = (
            "none"
            if signal.reset == "none"
            else f"{signal.reset} {signal.reset_kind} {signal.reset_level}"
        )
        lines.append(f"  RESET: {reset}")
        for command in signal.commands:
            cites = ",".join(f"S{sid}" for sid in command.evidence)
            if command.guard:
                lines.append(f"  WHEN {command.guard}: {command.action}   [{cites}]")
            else:
                lines.append(f"  ALWAYS: {command.action}   [{cites}]")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def summarize(issues: list[dict]) -> dict:
    by_layer: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for issue in issues:
        by_layer[issue["layer"]] = by_layer.get(issue["layer"], 0) + 1
        by_severity[issue["severity"]] = by_severity.get(issue["severity"], 0) + 1
    return {"by_layer": by_layer, "by_severity": by_severity, "total": len(issues)}
