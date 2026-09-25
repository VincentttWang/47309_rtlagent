"""M2c：调用模型把题面抽成行为契约 DSL，用五层审计兜底。

设计要点：
    - 模型只产出 DSL 文本；解析、审计、**重试反馈**全部由确定性代码完成。
    - 审计不通过时，把具体错误连同上一轮输出退回模型重写（最多 max_attempts 次）。
    - 不直接依赖 `agent/agent/llm.py`，只用最小 duck-typing 协议，
      这样 understand 包可以独立测试（StubClient 就是干这个的）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from understand.contract import Contract, audit, parse_contract
from understand.tags import extract_tags, spec_reset_level


def spec_timing_tags(spec: str) -> list[str]:
    """从题面抽出时序标签供审计使用。

    审计的"复位类型与题面矛盾"检查依赖这个参数，早先三个调用点都没传，
    导致该检查从未真正比对过题面。
    """

    # circuit_type 只影响原语/描述形式的归类，不影响 timing 维度的抽取，
    # 这里给一个中性值即可，避免审计被迫先跑一遍完整分类。
    return extract_tags(spec, circuit_type="combinational").timing


def spec_audit_context(spec: str) -> dict:
    """审计所需的、来自题面（而非契约）的判据。"""

    return {
        "timing_tags": spec_timing_tags(spec),
        "spec_reset_level": spec_reset_level(spec),
    }


CONTRACT_SYSTEM_PROMPT = """You extract a behavioural contract from a hardware design specification.

Output ONLY the contract DSL below. No prose, no markdown fence, no explanation.

Format:
SIGNAL: <signal_name>
  STYLE: combinational | sequential | latch
  CLOCK: none | <clock_name> pos | <clock_name> neg
  RESET: none | <reset_name> sync | async high | low
  WHEN <guard>: <signal> = <expression>    [S<ids>]
  ...

Rules:
1. Emit one SIGNAL block per DRIVEN signal: every output port, plus any internal
   state register you introduce. Never emit a block for a clock or a pure input.
2. Every WHEN line MUST end with a citation like [S3] or [S3,S5] pointing at the
   sentence IDs that justify that behaviour. Never invent a sentence ID.
3. Line order inside a SIGNAL is priority order; the first matching guard wins,
   exactly like an if / else-if chain.
4. Combinational signals must have CLOCK: none and RESET: none.
   Sequential signals must name their clock.
5. Every output port must appear, even when its behaviour looks trivial.
6. Prefer the simplest behaviour consistent with the specification. Do not add
   clocks, resets, states, memories or latency the specification never asks for.
7. STATE NAMING: when the problem names states symbolically (A, B, S1, OFF ...)
   without an explicit encoding, YOU choose a binary encoding (e.g. A=2'd0,
   B=2'd1) and use those numeric literals in every guard and action. Never
   write a bare symbolic state name in a WHEN line -- the DSL only accepts
   numbers, port names, and signals you declare yourself.
8. RESET semantics must follow the problem text exactly: the reset TARGET VALUE
   (or target state) is whatever the problem says it is -- for machines whose
   states ARE the outputs (e.g. "walk_left=1 / walk_right=0"), resetting to a
   state means the corresponding outputs take that state's values, never an
   all-zero default. Also state sync vs async and active level exactly as the
   text states. If a reset port exists but the text gives no target, add a
   WHEN line for the reset with the best-supported target and cite it.
"""


class LLMClient(Protocol):
    def generate(self, **kwargs: Any) -> Any: ...


@dataclass
class StubResponse:
    text: str
    model: str = "stub"
    elapsed_seconds: float = 0.0
    finish_reason: str = "stop"
    usage: dict = field(default_factory=dict)
    reasoning: str | None = None


class StubClient:
    """DRY_RUN 客户端，不联网。

    answer_fn 可用来返回「已知正确的契约」以验证整条链路是否连通；
    不传时返回空输出，用于测试失败与重试路径。
    """

    def __init__(self, answer_fn: Callable[[list[dict]], str] | None = None) -> None:
        self.answer_fn = answer_fn
        self.calls: list[list[dict]] = []

    def generate(self, *, model: str = "stub", messages: list[dict], **_: Any) -> StubResponse:
        self.calls.append(messages)
        text = self.answer_fn(messages) if self.answer_fn else ""
        return StubResponse(text=text)


@dataclass
class ExtractResult:
    contract: Contract
    attempts: int
    ok: bool
    errors: list[str] = field(default_factory=list)
    responses: list[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    prompt: str = ""
    usage: dict = field(default_factory=dict)  # 各轮 token 累加，供主链路记账

    def to_dict(self) -> dict:
        return {
            "attempts": self.attempts,
            "ok": self.ok,
            "errors": self.errors,
            "elapsed_seconds": self.elapsed_seconds,
            "usage": dict(self.usage),
            "contract": self.contract.to_dict(),
        }


MAX_EVIDENCE_ROWS = 64
MAX_EVIDENCE_TOTAL = 220


def _evidence_for_table(table) -> list[str]:
    """把一张已解析的表格渲染成若干行可读证据。"""

    kind = getattr(table, "kind", "") or ""
    cells = getattr(table, "cells", None) or []
    mapping = getattr(table, "mapping", None) or {}
    rows = getattr(table, "rows", None) or []
    columns = getattr(table, "columns", None) or []
    lines: list[str] = []

    if kind == "kmap":
        row_var = columns[0] if len(columns) > 0 else "row"
        col_var = columns[1] if len(columns) > 1 else "col"
        for cell in cells:
            lines.append(
                f"  {row_var}={cell.get('row', '')}, {col_var}={cell.get('col', '')}"
                f" -> {cell.get('out', '')}"
            )
    elif kind in {"truth", "waveform"}:
        names = columns[:-1] if len(columns) > 1 else []
        for key, values in list(mapping.items()):
            if names and len(names) == len(key):
                left = " ".join(f"{name}={bit}" for name, bit in zip(names, key))
            else:
                left = f"key={key}"
            right = ", ".join(f"{name}={value}" for name, value in values.items())
            lines.append(f"  {left} -> {right}")
    elif kind == "state_diagram":
        for cell in cells:
            output, scope = cell.get("output"), cell.get("scope")
            tag = ""
            if output:
                where = "on state (Moore)" if scope == "state" else "on transition (Mealy)"
                tag = f"   [output {where}: {output}]"
            lines.append(
                f"  {cell.get('from')} --{cell.get('input')}--> {cell.get('to')}{tag}"
            )
    elif kind == "state_transition":
        outputs = {cell.get("state"): cell.get("output") for cell in cells}
        for row in rows:
            if len(row) < 3:
                continue
            source, condition, target = row[0], row[1], row[2]
            output = outputs.get(source)
            tag = f"   [output({source})={output}]" if output else ""
            lines.append(f"  {source} --{condition}--> {target}{tag}")
    elif kind == "lookup":
        for key, value in list(mapping.items()):
            if isinstance(value, dict):
                value = ", ".join(f"{k}={v}" for k, v in value.items())
            lines.append(f"  {key} -> {value}")

    return lines[:MAX_EVIDENCE_ROWS]


def render_table_evidence(tables: list) -> list[str]:
    """把已解析的表格渲染成给模型看的**权威证据**。

    规则能确定的事不交给模型：表格已经解析完了，直接摆出来。
    模型只需要把散文描述转成守卫动作，不需要自己数格子。
    解析失败的表（degraded）如实说明，不留坑。
    """

    lines: list[str] = []
    for table in tables:
        if table is None:
            continue
        kind = getattr(table, "kind", "") or ""
        if kind in {"", "unknown"}:
            continue
        note = getattr(table, "note", "") or ""
        header = f"{kind} ({note})" if note else kind
        if getattr(table, "stateful", False):
            header += "  [STATEFUL: reads previous-cycle value, not a combinational table]"
        body = _evidence_for_table(table)
        if not body:
            lines.append(header + "  [no rows extracted]")
            continue
        lines.append(header)
        lines.extend(body)
    return lines[:MAX_EVIDENCE_TOTAL]


# decompose 读法（read_strategy="decompose"）追加的引导段：复杂题先分步推理
# 再产出 DSL。只对 effort=high 的高负担题启用，避免整批翻倍 token。
DECOMPOSE_GUIDANCE = """
READ STRATEGY — decompose (complex sequential behaviour). Before emitting the
DSL, work through these stages internally:

Stage 1 — State register: identify the state signal(s) (name, width, and the
encoding only if the problem states one), and the reset target value/state with
its sync/async nature and polarity. If the problem names no state signal,
choose the narrowest encoding that covers the described states and record it
via contract.extra_identifiers notes in your WHEN lines.

Stage 2 — Next-state logic: for EVERY described state enumerate the outgoing
transitions, one WHEN line per (state, input-condition) pair. Cross-check the
count: the number of WHEN lines for the state register must equal the number
of described transitions; do not merge or drop corner transitions (e.g. the
stay-put case when no input matches).

Stage 3 — Outputs: for each output decide whether it depends only on the state
(Moore — guard must mention only the state) or on state+inputs (Mealy — guard
must mention both), then emit one WHEN line per output value.

Emit the same contract DSL as usual; the stages above are reasoning scaffolding,
not extra output sections.
"""


def build_user_prompt(
    *,
    spec: str,
    sentences: list,
    ports: list,
    table_hints: list[str] | None = None,
    strategy: str = "direct",
) -> str:
    """题面原文 + 句号索引 + 端口表 + 已解析的表格证据。"""

    # 注意：这里必须展示**全部**句子（含 port 句），保持编号连续。
    # 若跳过 port 句，模型看到的 id 会出现缺口，它按显示顺序推断就会整体错位，
    # 导致引用被审计判为"句号不存在"（Prob073 曾因此连错 16 条）。
    lines: list[str] = ["SPECIFICATION:", spec.strip(), "", "SENTENCE INDEX:"]
    for sentence in sentences:
        text = " ".join(sentence.text.split())[:240]
        lines.append(f"[S{sentence.id}] {text}")

    lines += ["", "PORTS:"]
    for port in ports:
        width = "" if port.width == 1 else f"  [{port.width - 1}:0]"
        lines.append(f"- {port.direction} {port.name}{width}")

    if table_hints:
        lines += ["", "PARSED TABLE EVIDENCE (authoritative — use it directly):"]
        lines += list(table_hints)

    if strategy == "decompose":
        lines += [DECOMPOSE_GUIDANCE]
    lines += ["", "Return the contract DSL now."]
    return "\n".join(lines)


def merge_usage(total: dict, usage: dict | None) -> None:
    """把单轮用量累加进总数。重写轮次也要计入——那是真实消耗。"""

    if not usage:
        return
    for key, value in usage.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = total.get(key, 0) + value


def extract_contract(
    client: LLMClient,
    *,
    model: str,
    task_id: str,
    spec: str,
    sentences: list,
    ports: list,
    table_hints: list[str] | None = None,
    max_attempts: int = 3,
    temperature: float = 0.0,
    top_p: float = 0.95,
    max_tokens: int = 2048,
    seed: int | None = 0,
    timeout_seconds: float | None = 300.0,
    strategy: str = "direct",
) -> ExtractResult:
    """抽取契约；审计不过就带错误重写，最多 max_attempts 轮。

    strategy: "direct"（默认，单次直读）| "decompose"（高负担题的
    分步读法：状态寄存器 -> 次态枚举 -> 输出，见 DECOMPOSE_GUIDANCE）。
    """

    started = time.monotonic()
    prompt = build_user_prompt(
        spec=spec, sentences=sentences, ports=ports, table_hints=table_hints,
        strategy=strategy,
    )
    messages: list[dict] = [
        {"role": "system", "content": CONTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]

    contract = Contract(task_id=task_id)
    errors: list[str] = []
    responses: list[str] = []
    usage_total: dict = {}

    for attempt in range(1, max_attempts + 1):
        response = client.generate(
            model=model,
            messages=messages,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            seed=seed,
            timeout_seconds=timeout_seconds,
        )
        merge_usage(usage_total, getattr(response, "usage", None))
        responses.append(getattr(response, "text", "") or "")
        contract, parse_errors = parse_contract(responses[-1], task_id=task_id)
        issues = audit(
            contract,
            ports=ports,
            n_sentences=len(sentences),
            # 必须传：否则"复位类型/电平与题面矛盾"这两条检查形同虚设
            sentences=sentences,
            **spec_audit_context(spec),
        )
        errors = list(parse_errors) + [
            issue["message"] for issue in issues if issue["severity"] == "error"
        ]
        if not errors:
            return ExtractResult(
                contract=contract,
                attempts=attempt,
                ok=True,
                errors=[],
                responses=responses,
                elapsed_seconds=round(time.monotonic() - started, 3),
                prompt=prompt,
                usage=dict(usage_total),
            )
        feedback = (
            "The contract was rejected. Fix exactly these problems "
            "and return the complete corrected DSL:\n"
            + "\n".join(f"- {message}" for message in errors[:12])
        )
        messages = messages + [
            {"role": "assistant", "content": responses[-1]},
            {"role": "user", "content": feedback},
        ]

    return ExtractResult(
        contract=contract,
        attempts=max_attempts,
        ok=False,
        errors=errors,
        responses=responses,
        elapsed_seconds=round(time.monotonic() - started, 3),
        prompt=prompt,
        usage=dict(usage_total),
    )
