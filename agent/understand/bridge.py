"""读题流水线：题面 → 行为契约 → 可直接喂给写码步的规格文本。

四段式（工具定义见 `understand/toolchain.py`）：

    read      句切片 / 端口 / 表格解析 / 分类 / tag / 阅读负担      零 token
    derive    表格→契约、FSM 结构、位模式抽取、化简（自证后采用）    零 token
    extract   模型把散文转成契约 + 六层审计 + 重写 + 低置信下钻      需模型
    validate  六层审计、Moore 输出校验、位模式校验                  零 token

规则能确定的题零 token 出契约；出不来才花模型调用。两条来源产出的是同一种
契约，走同一套审计。

三条设计约束：
    1. **不引入依赖**：本模块（以及整个 `understand/`）只用标准库，
       接进主链路不会给 `requirements.txt` 增加任何东西。
    2. **不可信的契约不吐出来**：规则自证不过、或审计报错的契约一律
       如实返回 `ok=False` 并附理由，由调用方决定怎么兜底
       （主链路目前是"写码步只依据题面原文实现"）。
    3. **产物写在调用方给的目录里**（通常是该题的 run 目录），
       **不往 `outputs/` 顶层新增目录**——避免和跑分结果目录混在一起。

用法（主链路里见 `agent/pipeline.py` 的 `_read_spec`）：
    from understand.bridge import ChatAdapter, build_spec

    bridge = build_spec(task_id, prompt, client=ChatAdapter(client), model=...)
    code_spec = bridge.spec_text if bridge.ok else <调用方的兜底规格>
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from understand.contract import render_dsl  # noqa: E402
from understand.extract import StubResponse  # noqa: E402
from understand.tags import ZH_TAG  # noqa: E402
from understand.toolchain import ToolContext, run_task  # noqa: E402

STYLE_ZH = {"combinational": "组合逻辑", "sequential": "时序逻辑", "latch": "锁存器"}
CLOCK_FIELD = {"none": "无", "": "无"}
RESET_PORT_NAME = re.compile(
    r"^(?:a?reset\w*|a?rst\w*|s?rst\w*|resetn?|reset_n)$", re.IGNORECASE
)
SOURCE_ZH = {
    "table": "确定性工具链（表格直接推导）",
    "minimize": "确定性工具链（化简后，已自证与原表逐组合一致）",
    "model": "模型读题（经六层审计，不过则带错误重写）",
}


class ChatAdapter:
    """把 `agent/agent/llm.py` 的 `chat(system, user)` 适配成契约抽取要的 `generate(**kwargs)`。

    understand 包只认最小协议（不绑定具体客户端），所以这里做一层薄转换。
    多轮重写历史被折叠进 user 文本，信息不丢——这是模型能看到自己上一轮输出的原因。
    """

    def __init__(self, inner: object) -> None:
        self.inner = inner

    def generate(
        self,
        *,
        model: str | None = None,
        messages: list[dict],
        temperature: float = 0.0,
        top_p: float | None = None,
        max_tokens: int = 2048,
        seed: int | None = None,
        reasoning_effort: str | None = None,
        timeout_seconds: float | None = None,
        **_: object,
    ) -> StubResponse:
        system = ""
        parts: list[str] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content", "")
            if role == "system":
                system = content
            elif role == "assistant":
                parts.append("PREVIOUS OUTPUT:\n" + content)
            else:
                parts.append(content)

        response = self.inner.chat(  # type: ignore[attr-defined]
            system,
            "\n\n".join(parts),
            temperature=temperature,
            max_tokens=max_tokens,
            tag="understand.contract",
        )

        usage = getattr(response, "usage", None)
        usage_dict: dict = {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = getattr(usage, key, None)
            if isinstance(value, int):
                usage_dict[key] = value
        elapsed = getattr(usage, "elapsed_sec", None)
        if isinstance(elapsed, (int, float)):
            usage_dict["elapsed_sec"] = float(elapsed)

        return StubResponse(
            text=getattr(response, "text", "") or "",
            model=getattr(response, "model", model or ""),
            elapsed_seconds=float(usage_dict.get("elapsed_sec", 0.0)),
            usage=usage_dict,
        )


@dataclass
class BridgeResult:
    """工具链产出。`ok=False` 时 `notes` 里一定有原因，不允许静默失败。"""

    ok: bool = False
    spec_text: str = ""
    source: str = ""                 # table | minimize | model
    verified: bool = False           # 正确性有确定性依据（表格推导/化简自证），模型来源恒为 False
    n_commands: int = 0
    n_attempts: int = 0              # 模型读题的轮次（含重写）
    drill: dict = field(default_factory=dict)  # 下钻结果（触发条件、细化/证据不足的信号）
    usage: dict = field(default_factory=dict)
    ports: list = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    artifacts: dict = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    context: ToolContext | None = None

    def dump(self, run_dir: Path) -> None:
        """把契约的三种形态写进 run 目录，供人工审计与溯源。"""

        if self.context is None:
            return
        run_dir.mkdir(parents=True, exist_ok=True)

        # 模型读题的每一轮原始输出都留档——包括被审计打回的那几轮。
        # 失败时更要留：否则"读题失败"只剩一句结论，无从追责。
        responses = list(self.context.artifacts.get("_model_responses") or [])
        if responses:
            (run_dir / "contract_model_raw.txt").write_text(
                "\n\n".join(
                    f"===== attempt {index} =====\n{text}"
                    for index, text in enumerate(responses, 1)
                ),
                encoding="utf-8",
            )

        drill_responses = list(self.context.artifacts.get("_drill_responses") or [])
        if drill_responses:
            (run_dir / "contract_drill_raw.txt").write_text(
                "\n\n".join(
                    f"===== drill attempt {index} =====\n{text}"
                    for index, text in enumerate(drill_responses, 1)
                ),
                encoding="utf-8",
            )

        if not self.ok:
            return

        contract = self.context.contract
        if contract is not None:
            (run_dir / "contract.json").write_text(
                json.dumps(contract.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            (run_dir / "contract.dsl").write_text(render_dsl(contract), encoding="utf-8")
        (run_dir / "contract_spec.md").write_text(self.spec_text, encoding="utf-8")
        (run_dir / "contract_report.json").write_text(
            json.dumps(
                {
                    "source": self.source,
                    "verified": self.verified,
                    "n_commands": self.n_commands,
                    "model_attempts": self.n_attempts,
                    "model_usage": self.usage,
                    "model_errors": self.context.artifacts.get("model_errors", []),
                    "drill": self.drill,
                    "ports": [
                        {"name": p.name, "direction": p.direction, "width": p.width}
                        for p in self.ports
                    ],
                    "classification": getattr(self.context.classification, "primary", ""),
                    "spec_forms": self.context.spec_forms,
                    "effort": getattr(self.context.load, "effort", ""),
                    "notes": self.notes,
                    "audit_errors": self.context.artifacts.get("audit", []),
                    "audit_warnings": self.context.artifacts.get("audit_warnings", []),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


def build_spec(
    task_id: str,
    prompt: str,
    *,
    client: object | None = None,
    model: str = "",
    max_attempts: int = 3,
    timeout_seconds: float = 180.0,
) -> BridgeResult:
    """跑一遍读题流水线并渲染规格文本。

    段序：预读 → 确定性推导 →（推导不出来才走）模型读题 → 审计 → 渲染。
    `client=None` 时模型段不执行，跑的就只是零 token 的那几段——
    这也是"确定性优先"的开关：能用规则确定的事不花模型调用。
    """

    started = time.monotonic()
    result = BridgeResult()
    context = ToolContext(
        task_id=task_id,
        prompt=prompt,
        client=client,
        model=model,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
    )

    if client is None:
        # 留痕：区分「没开模型段」和「模型段跑了但没过」，否则报告里两者长得一样
        context.note("模型读题段未启用（未提供客户端），本次只有规则段生效")

    try:
        run_task(context, with_model=client is not None)
    except Exception as exc:  # 工具链自身出问题也不能把主链路带崩
        result.notes.append(f"工具链执行异常：{type(exc).__name__}: {exc}")
        result.elapsed_seconds = round(time.monotonic() - started, 3)
        return result

    result.context = context
    result.ports = context.ports
    result.notes.extend(context.notes)
    # 关键 artifacts 透传到 BridgeResult，供 meta 留痕（read_strategy 等）。
    # 之前没拷贝，pipeline 拿到的一直是空 dict，read_strategy 被默认成 direct。
    for key in ("read_strategy", "model_attempts", "model_ok", "model_elapsed"):
        if key in context.artifacts:
            result.artifacts[key] = context.artifacts[key]
    result.n_attempts = int(context.artifacts.get("model_attempts", 0) or 0)
    result.drill = dict(context.artifacts.get("drill", {}) or {})
    # 下钻的消耗也要计入，否则这一步的 token 在汇总里会凭空消失
    usage = dict(context.artifacts.get("model_usage", {}) or {})
    for key, value in (context.artifacts.get("drill_usage", {}) or {}).items():
        usage[key] = usage.get(key, 0) + value
    result.usage = usage

    if context.contract is None or not context.contract.signals:
        result.notes.append("读题流水线未产出契约（散文题或表格不可推导），写码步将只依据题面原文")
        result.elapsed_seconds = round(time.monotonic() - started, 3)
        return result

    contract = context.contract
    errors = context.artifacts.get("audit", [])
    if errors:
        # 审计不过的契约不喂给写码步：宁可让写码步只看题面，
        # 也不给模型一份已知有错的规格（错误的"结构化"比没有结构更误导）
        result.notes.append(
            "契约未通过六层审计，放弃使用：" + "；".join(
                issue.get("message", "")[:80] for issue in errors[:2]
            )
        )
        result.elapsed_seconds = round(time.monotonic() - started, 3)
        return result

    result.ok = True
    result.source = context.artifacts.get("contract_source", "table")
    result.verified = bool(context.artifacts.get("minimize_verified", False)) or (
        result.source == "table"
    ) or (result.source == "truth_conditions") or (result.source == "fsm_contract")
    result.n_commands = sum(len(signal.commands) for signal in contract.signals.values())
    result.spec_text = render_spec_markdown(context)
    result.elapsed_seconds = round(time.monotonic() - started, 3)
    return result


def render_spec_markdown(context: ToolContext) -> str:
    """把契约渲染成写码步可直接消费的规格文本。

    渲染成**散文 + 表格**而不是原始契约 DSL，是因为写码步的提示词
    （`agent/prompts.py` 的 `CONTRACT_SYSTEM` / `CONTRACT_TEMPLATE`）预期
    `<specification>` 是一份带接口表和逐条行为规则的规格，而不是 DSL 原文；
    这样做也让规格本身可读、可人工复核。
    """

    contract = context.contract
    classification = context.classification
    load = context.load
    lines: list[str] = []

    lines.append("## 接口（模块名用 TopModule，端口名/方向/位宽必须完全一致）")
    lines.append("")
    lines.append("| 方向 | 名称 | 位宽 |")
    lines.append("| --- | --- | --- |")
    for port in context.ports:
        width = port.width if port.width and port.width > 0 else 1
        lines.append(f"| {port.direction} | {port.name} | {width} |")
    lines.append("")
    # 这一段是实测补出来的：契约天然呈现为"有序条件 + 赋值"，很容易引导模型写成
    # if/else 链；而 if/else 属于过程赋值，`output f` 这种网络类型会被 iverilog 拒绝
    # （`f is not a ...`）。必须显式交代声明方式，否则契约本身正确、代码却编译不过。
    lines.append("**实现要求**：")
    lines.append("")
    lines.append(
        "- 组合逻辑优先用 `assign` 直接写出布尔表达式——上面的每一条条件本身就是表达式；"
    )
    lines.append(
        "- 若改用 `always` 块，被它驱动的**输出端口必须声明为 `output logic`**"
        "（SystemVerilog）或 `output reg`（Verilog-2001），否则无法通过编译；"
    )
    lines.append("- 组合块内用阻塞赋值 `=`，时序块内用非阻塞赋值 `<=`；")
    lines.append("- 组合逻辑必须覆盖所有分支（if 配 else / case 配 default），避免推断出锁存器。")
    lines.append("")

    lines.append("## 题型")
    lines.append("")
    lines.append(
        f"- 电路类型：`{classification.primary}`（判据 {classification.basis}，"
        f"置信度 {classification.confidence}）"
    )
    if context.spec_forms:
        lines.append(f"- 描述形式：{'、'.join(context.spec_forms)}")
    if classification.subtypes:
        lines.append(f"- 功能标签：{'、'.join(classification.subtypes)}")
    lines.append(f"- 阅读负担：{load.effort}")
    lines.append("")

    # ---- 题面硬性规定与提醒（来自七维 tag，接入消费端）----
    # constraints 是题面对实现方式的硬性规定（如 one-hot、必须用 always 块），
    # pitfalls 是题面明示的易错点。这两类规则无法全部机检（比如"契约里是否
    # 真的用了 one-hot 编码"），所以交给写码步在生成时遵守、而不是只靠审计拦截。
    tags_obj = context.tags
    tag_lines: list[str] = []
    if tags_obj is not None:
        for item in getattr(tags_obj, "constraints", None) or []:
            tag_lines.append(f"- **硬性约束**：{ZH_TAG.get(item, item)}（`{item}`）")
        for item in getattr(tags_obj, "pitfalls", None) or []:
            tag_lines.append(f"- **易错点**：{ZH_TAG.get(item, item)} —— 实现与自查时优先核对")
        timing_zh = [ZH_TAG.get(x, x) for x in (getattr(tags_obj, "timing", None) or [])]
        if timing_zh:
            tag_lines.append(f"- **时序语义**：{'、'.join(timing_zh)}")
    if tag_lines:
        lines.append("## 题面硬性规定与提醒")
        lines.append("")
        lines.extend(tag_lines)
        lines.append("")

    # 接口声明了复位端口、但题面没写复位动作时，契约里逐信号的"复位：无"会被
    # 读成"这个端口不用管"。Prob136 就是这样丢了复位，200 个采样里错了 21 个。
    # 端口在接口表里是硬事实，所以这里必须给出默认动作，而不是留空。
    reset_ports = [
        port.name for port in context.ports
        if port.direction == "input" and RESET_PORT_NAME.match(port.name)
    ]
    reset_described = any(signal.reset != "none" for signal in contract.signals.values())
    reset_default = reset_ports and not reset_described
    if reset_default:
        names = "、".join(f"`{name}`" for name in reset_ports)
        lines.append("## 题面未写明的复位")
        lines.append("")
        lines.append(
            f"接口里有复位端口 {names}，但题面没有规定复位动作和复位值。"
            "按复位有效时回到**初始状态**（状态机的起始状态）处理，"
            "时序跟随题面的时钟约定；不要忽略这个端口，也不要让它悬空。"
        )
        lines.append("")

    lines.append("## 行为契约")
    lines.append("")
    lines.append(
        "下面是逐信号的行为描述。**每一行的条件按先后顺序判断，先命中先生效**"
        "（等价于 if / else-if 链）。"
    )
    lines.append("")

    for name, signal in contract.signals.items():
        in_ports = {p.name for p in context.ports}
        kind = "端口" if name in in_ports else "内部信号"
        clock = CLOCK_FIELD.get(signal.clock, signal.clock)
        if signal.clock != "none":
            clock = f"{signal.clock}（{signal.clock_edge or 'pos'} 沿）"
        reset = "无"
        if signal.reset == "none" and reset_default and signal.clock != "none":
            reset = f"题面未写明；接口有 {'、'.join(reset_ports)}，按回到初始状态处理"

        if signal.reset != "none":
            level = {"high": "高电平", "low": "低电平", "none": ""}.get(signal.reset_level, "")
            kind_zh = {"sync": "同步", "async": "异步", "none": ""}.get(signal.reset_kind, "")
            reset = f"{signal.reset}（{kind_zh} / {level}）"

        lines.append(f"### `{name}`（{kind}，{STYLE_ZH.get(signal.style, signal.style)}）")
        lines.append("")
        lines.append(f"- 时钟：{clock}")
        lines.append(f"- 复位：{reset}")
        lines.append("")
        for index, command in enumerate(signal.commands, 1):
            guard = command.guard or "无条件"
            evidence = ""
            if command.evidence:
                evidence = "  ← 题面 " + "、".join(f"S{sid}" for sid in command.evidence)
            lines.append(f"{index}. 当 `{guard}` 时 → `{command.action}`{evidence}")
        lines.append("")

    source = context.artifacts.get("contract_source", "table")
    lines.append("## 契约出处与可信度")
    lines.append("")
    if source in {"table", "minimize"}:
        lines.append(f"- 来源：{SOURCE_ZH.get(source, source)}，**未经模型生成**")
    else:
        attempts = int(context.artifacts.get("model_attempts", 0) or 0)
        lines.append(
            f"- 来源：{SOURCE_ZH.get(source, source)}，{attempts} 轮"
            "（含被审计打回后重写的轮次）"
        )
        lines.append("- 每条行为后的 `S` 编号指向题面原句，可逐条核对")
    if context.artifacts.get("cost"):
        cost = context.artifacts["cost"]
        lines.append(f"- 化简：枚举 {cost['enum']} 字面量 → 最简 {cost['minimized']} 字面量")
    if context.artifacts.get("minimize_verified"):
        lines.append("- 自证：最简形式与原表格**逐组合比对一致**")
    if context.artifacts.get("spec_pattern"):
        lines.append(f"- 题面要求检测的位模式：`{context.artifacts['spec_pattern']}`")
    lines.append("- 六层审计：0 错误")
    lines.append("")

    warnings = context.artifacts.get("audit_warnings", [])
    gaps = (context.artifacts.get("drill") or {}).get("gaps") or []
    if gaps or warnings or context.notes:
        lines.append("## 需要注意")
        lines.append("")
        for gap in gaps[:4]:
            lines.append(f"- 题面缺口（下钻时由模型标注）：{gap}")
        for issue in warnings[:6]:
            lines.append(f"- {issue.get('message', '')}")
        for note in context.notes[:6]:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)
