"""低置信下钻：只对少数信号单独再读一轮。

与"递归重读整题"的关键区别在**输入范围**：这里只发该信号自己的句子、
端口声明、已有契约（其他信号已定），不重发整题。
所以代价是常数级的，不随下钻层数膨胀——这正是防止"递归细分吃光预算"的落点。

触发条件由调用方判断，本模块只负责执行。建议的判据见 `drill_targets()`：
被驱动的信号、在题面里从没被点名、且当前契约给出的行为过于单薄。

模型允许回答"证据不足"——那是合格答案，不是失败。
硬编一个自己说不清的信号，比承认说不清更坏。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from understand.contract import Contract, audit, parse_contract, render_dsl
from understand.extract import merge_usage, spec_audit_context

MAX_DRILL_TARGETS = 3

# 注意捕获第二组：理由。模型极易拿"证据不足"当省事的答案
# （实测两次真跑它只输出 9 个 token 就收工），所以理由必须强制给出并接受检查。
INSUFFICIENT = re.compile(
    r"INSUFFICIENT EVIDENCE FOR:\s*([A-Za-z_]\w*)([^\n]*)", re.IGNORECASE
)
MIN_REASON_CHARS = 12
# 模型对某信号的"缺口说明"：不是拒绝作答，而是作答之后标注题面缺了什么。
# 这个信息对下游有用——它说的是"题面这里没说清"，而不是"我不写"。
GAP = re.compile(r"#\s*GAP:\s*(.+)", re.IGNORECASE)


DRILL_SYSTEM_PROMPT = """You are re-reading a FEW signals of a hardware design specification.

A previous pass already produced a contract for the whole design. Some signals were
flagged as unreliable. Re-derive ONLY those signals, using their own sentences.

Output ONLY the contract DSL for the requested signals. No prose, no markdown fence.

Format:
SIGNAL: <signal_name>
  STYLE: combinational | sequential | latch
  CLOCK: none | <clock_name> pos
  RESET: none | <reset_name> sync high
  WHEN <guard>: <signal> = <expression>    [S<ids>]

Rules:
1. Output ONLY the signals listed under "RE-READ THESE SIGNALS". Never repeat the
   signals listed as already settled.
2. Every WHEN line MUST end with a citation like [S3] or [S3,S5] pointing at the
   sentence IDs that justify it. Never invent a sentence ID.
3. Line order inside a SIGNAL is priority order; the first matching guard wins.
4. Some flagged signals are never named in the text. That does NOT mean the text says
   nothing about them: a signal's behaviour is usually described by the sentences that
   describe the circuit as a whole (counters, shift chains, state encodings, reset
   values, output equations). Those sentences are listed for you — use them.
5. You MUST emit a SIGNAL block for every requested signal. Do not skip one just
   because its behaviour is hard to write down — counting and reduction behaviour can
   use the system functions in rule 7, and a conservative partial behaviour is far
   more useful than nothing. If something really is missing from the text, still emit
   the best-supported behaviour and add a comment line right after it:
       # GAP: <what the specification does not say>
6. Prefer the simplest behaviour consistent with the specification. Do not add
   clocks, resets, states, memories or latency the specification never asks for.
7. Counting and reduction behaviour may be written with the SystemVerilog system
   function when that is the clearest form — $countones(x), $onehot(x), $bits(x).
   Do not expand a 255-bit reduction into a literal expression by hand.
"""


@dataclass
class DrillResult:
    """下钻结果。`contract` 无论成功与否都不比输入更差（失败时原样返回）。"""

    contract: Contract
    targets: list[str] = field(default_factory=list)
    refined: list[str] = field(default_factory=list)       # 实际细化了的信号
    insufficient: list[str] = field(default_factory=list)  # 模型判定证据不足的信号
    gaps: list[str] = field(default_factory=list)          # 模型标注的题面缺口
    ignored: list[str] = field(default_factory=list)       # 越界输出、被忽略的信号
    attempts: int = 0
    ok: bool = False
    errors: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    responses: list[str] = field(default_factory=list)

    @property
    def unresolved(self) -> list[str]:
        done = set(self.refined) | set(self.insufficient)
        return [name for name in self.targets if name not in done]

    def to_dict(self) -> dict:
        return {
            "targets": self.targets,
            "refined": self.refined,
            "insufficient": self.insufficient,
            "gaps": self.gaps,
            "ignored": self.ignored,
            "unresolved": self.unresolved,
            "attempts": self.attempts,
            "ok": self.ok,
            "errors": self.errors[:6],
            "usage": dict(self.usage),
            "elapsed_seconds": self.elapsed_seconds,
        }


def _sentences_for(name: str, attribution) -> list[int]:
    if attribution is None:
        return []
    for coverage in getattr(attribution, "signals", []):
        if coverage.name == name:
            return list(coverage.sentences)
    return []


def _indirect_sentences(attribution) -> list[int]:
    """没挂到任何端口上的散文句——通常正是"描述整体功能"的那几句。

    未被点名的信号，靠的就是这些句子，而不是"查无此句"。
    早先的提示词直接告诉模型「它从没被提到」，模型顺势就回"证据不足"，
    两次真跑都只输出了 9 个 token 就收工。这是提示词设计错误，不是模型能力问题。
    """

    return list(getattr(attribution, "unbound_sentences", []) or [])


def build_drill_prompt(
    *,
    spec: str,
    sentences: list,
    ports: list,
    contract: Contract,
    targets: list[str],
    reasons: dict[str, str] | None = None,
    attribution=None,
) -> str:
    """构造下钻提示词：整题原文给一次做背景，重读范围严格限定在 targets。"""

    reasons = reasons or {}
    by_id = {sentence.id: sentence for sentence in sentences}

    lines: list[str] = ["SPECIFICATION:", spec.strip(), "", "SENTENCE INDEX:"]
    for sentence in sentences:
        lines.append(f"[S{sentence.id}] {' '.join(sentence.text.split())[:240]}")

    lines += ["", "PORTS:"]
    for port in ports:
        width = "" if port.width == 1 else f"  [{port.width - 1}:0]"
        lines.append(f"- {port.direction} {port.name}{width}")

    lines += ["", "ALREADY SETTLED (never repeat these):", render_dsl(contract).strip()]
    lines += ["", "RE-READ THESE SIGNALS:"]
    indirect = _indirect_sentences(attribution)
    for name in targets:
        lines.append(f"- {name}")
        lines.append(f"    flagged because: {reasons.get(name, '低置信')}")
        ids = _sentences_for(name, attribution)
        if ids:
            shown = ", ".join(f"S{sid}" for sid in ids[:6])
            lines.append(f"    sentences that name it: {shown}")
            for sid in ids[:3]:
                sentence = by_id.get(sid)
                if sentence is not None:
                    lines.append(f"      S{sid}: {' '.join(sentence.text.split())[:180]}")
        else:
            lines.append(
                "    this signal is never named. Its behaviour is described indirectly by"
            )
            lines.append("    the sentences below, which describe the circuit as a whole:")
            for sid in indirect[:6]:
                sentence = by_id.get(sid)
                if sentence is not None:
                    lines.append(f"      S{sid}: {' '.join(sentence.text.split())[:180]}")
            if not indirect:
                lines.append("      (none found — the text may genuinely not determine it)")

    lines += ["", "Return the contract DSL for the listed signals only."]
    return "\n".join(lines)


def _parse_insufficient(text: str, allowed: set[str]) -> tuple[list[str], list[str]]:
    """解析「证据不足」声明。返回 (给了理由的, 没给理由的)。

    强制理由是有意的：模型很容易拿「证据不足」躲开难写的信号，
    而这种回答分不出它到底是真的读不懂，还是不想写。
    """

    accepted: list[str] = []
    unreasoned: list[str] = []
    for match in INSUFFICIENT.finditer(text):
        name = match.group(1)
        if name not in allowed:
            continue
        reason = (match.group(2) or "").strip(" \t\r\n—-:.,;")
        (accepted if len(reason) >= MIN_REASON_CHARS else unreasoned).append(name)
    return accepted, unreasoned


def _merge(base: Contract, patch: Contract, allowed: set[str]) -> Contract:
    merged = Contract(
        task_id=base.task_id,
        module=base.module,
        unresolved=list(base.unresolved),
        notes=base.notes,
    )
    merged.signals = dict(base.signals)
    for name, signal in patch.signals.items():
        if name in allowed:
            merged.signals[name] = signal
    return merged


def drill_down(
    client,
    *,
    model: str,
    task_id: str,
    spec: str,
    sentences: list,
    ports: list,
    contract: Contract,
    targets: list[str],
    reasons: dict[str, str] | None = None,
    attribution=None,
    max_attempts: int = 2,
    temperature: float = 0.0,
    max_tokens: int = 2048,
    seed: int | None = 0,
    timeout_seconds: float | None = 180.0,
) -> DrillResult:
    """对 targets 里的信号重读。审计不过就带错误重来，最多 max_attempts 轮。

    三种收尾都算"正常结束"，靠字段区分：
        refined        重读成功、契约已更新
        insufficient   模型判定题面证据不足以确定该信号（不合并、不硬编）
        unresolved     两个列表都没有它 —— 是格式问题，值得看 responses
    """

    started = time.monotonic()
    result = DrillResult(contract=contract, targets=list(targets))
    if not targets:
        result.ok = True
        return result

    allowed = set(targets)
    prompt = build_drill_prompt(
        spec=spec,
        sentences=sentences,
        ports=ports,
        contract=contract,
        targets=targets,
        reasons=reasons,
        attribution=attribution,
    )
    messages: list[dict] = [
        {"role": "system", "content": DRILL_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    usage_total: dict = {}
    errors: list[str] = []

    for attempt in range(1, max_attempts + 1):
        response = client.generate(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            seed=seed,
            timeout_seconds=timeout_seconds,
        )
        merge_usage(usage_total, getattr(response, "usage", None))
        text = getattr(response, "text", "") or ""
        result.responses.append(text)

        patch, parse_errors = parse_contract(text, task_id=task_id)
        insufficient, unreasoned = _parse_insufficient(text, allowed)
        gaps = [match.strip() for match in GAP.findall(text)]
        ignored = [name for name in patch.signals if name not in allowed]
        merged = _merge(contract, patch, allowed)

        issues = audit(
            merged,
            ports=ports,
            n_sentences=len(sentences),
            sentences=sentences,
            **spec_audit_context(spec),
        )
        errors = list(parse_errors) + [
            issue["message"] for issue in issues if issue["severity"] == "error"
        ]

        def _finish(ok: bool, extra_errors: list[str] | None = None) -> DrillResult:
            result.contract = merged
            result.refined = [
                name for name in allowed if name in patch.signals and name not in insufficient
            ]
            result.insufficient = insufficient
            result.gaps = gaps
            result.ignored = ignored
            result.attempts = attempt
            result.ok = ok
            result.errors = errors + list(extra_errors or [])
            result.usage = dict(usage_total)
            result.elapsed_seconds = round(time.monotonic() - started, 3)
            return result

        # 没给理由的「证据不足」不算答案：要求它给出行为，或给出具体理由
        if unreasoned:
            if attempt < max_attempts:
                messages = messages + [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": (
                            "You declared insufficient evidence for "
                            + ", ".join(unreasoned)
                            + " without giving a reason. Either emit their SIGNAL blocks, "
                            "or restate with a concrete reason on the same line: "
                            "INSUFFICIENT EVIDENCE FOR: <signal> — <reason>."
                        ),
                    },
                ]
                continue
            return _finish(
                False,
                [f"模型对 {name} 声明证据不足但未给出理由" for name in unreasoned],
            )

        # 给了理由的：接受这个答案。再逼它只会换来编造。
        if insufficient:
            return _finish(True)

        if not errors:
            if not any(name in patch.signals for name in allowed):
                # 既没产出信号、也没说证据不足 —— 格式问题，值得重来一轮
                if attempt < max_attempts:
                    messages = messages + [
                        {"role": "assistant", "content": text},
                        {
                            "role": "user",
                            "content": (
                                "You returned no SIGNAL block for any requested signal. "
                                "Emit a SIGNAL block for "
                                + ", ".join(targets)
                                + ", or the INSUFFICIENT EVIDENCE FOR line."
                            ),
                        },
                    ]
                    continue
                return _finish(False, ["模型未产出任何目标信号的 SIGNAL 块"])
            return _finish(True)

        if attempt < max_attempts:
            messages = messages + [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": (
                        "The contract was rejected. Fix exactly these problems and return "
                        "the complete corrected DSL for the requested signals only:\n"
                        + "\n".join(f"- {message}" for message in errors[:10])
                    ),
                },
            ]

    result.errors = errors
    result.attempts = max_attempts
    result.ok = False
    result.usage = dict(usage_total)
    result.elapsed_seconds = round(time.monotonic() - started, 3)
    return result


def drill_targets(ctx, *, limit: int = MAX_DRILL_TARGETS) -> dict[str, str]:
    """判断哪些信号该下钻。返回 {信号名: 原因}，空字典表示不需要。

    判据刻意收紧——下钻是逐信号再调一次模型，条件一松就等于每题翻倍。

    1. 必须是被驱动的信号（输出/内部寄存器），输入时钟与复位本来就不需要行为描述
    2. 在题面散文里从没被点名（预读的句-信号归属给出的清单）
    3. 当前契约对它的描述过于单薄：只有一条守卫，或那条守卫是无条件的

    长文本题（effort=high）放宽第 3 条：只要满足前两条就下钻。
    """

    if ctx.contract is None or ctx.attribution is None:
        return {}

    load = getattr(ctx, "load", None)
    effort = (getattr(load, "effort", "") or "").lower()
    if effort == "low":
        # 短题不下钻。题面虽然没写端口名，但一句话已经把功能说全了
        # （"implement a NOT gate" 不需要再问一遍 out 是什么）。
        # 实测 71 道散文题满足"未被点名 + 描述单薄"，其中大部分是这种简单题——
        # 不看阅读负担就触发，等于整批多花一倍读题调用。
        return {}

    unmentioned = set(getattr(ctx.attribution, "unmentioned_outputs", []) or [])
    if not unmentioned:
        return {}

    n_sentences = int(getattr(load, "n_sentences", 0) or 0)
    targets: dict[str, str] = {}

    for name, signal in ctx.contract.signals.items():
        if name not in unmentioned:
            continue
        thin = len(signal.commands) <= 1 or all(
            not (command.guard or "").strip() for command in signal.commands
        )
        # 原因文本会原样进提示词（英文），所以这里写英文
        if effort == "high":
            targets[name] = (
                f"long specification ({n_sentences} sentences), and this signal is never named"
            )
        elif thin:
            targets[name] = (
                f"never named in the text; the first pass gave it only "
                f"{len(signal.commands)} guard(s)"
            )

    return dict(list(targets.items())[:limit])


__all__ = [
    "MAX_DRILL_TARGETS",
    "DrillResult",
    "build_drill_prompt",
    "drill_down",
    "drill_targets",
    "build_user_prompt",
]
