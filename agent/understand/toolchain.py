"""题型 → 工具链的路由与执行。

把"每种分类下面该调哪些工具"从散落的代码变成**一张可读的注册表**：

    read     所有题都跑，零 token：切片、表格、分类、tag、阅读负担、句子归属
    derive   按题型路由，零 token：表格→契约 / FSM 结构 / 布尔表达式
    extract  需要模型：散文 → 契约（只在 derive 出不来时才用）
    validate 对任何契约都能跑，零 token：六层审计 / Moore 输出 / 模式窗口

三条设计纪律：
    1. **零 token 优先**：derive 能确定就不调模型。
    2. **拒绝要留痕**：工具拒绝时写明理由，不允许静默跳过。
    3. **能力缺口写进报告**：未实现的工具在 `PENDING_TOOLS` 里列明原因，
       不假装覆盖。

用法：
    cd agent && python -m understand.toolchain --all          # 全量规划与覆盖报告
    cd agent && python -m understand.toolchain --task-id Prob148_2013_q2afsm --contract-dir outputs/contracts/prose_run
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

AGENT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENT_DIR))

from understand.attribution import attribute  # noqa: E402
from understand.classify import assess_load, classify  # noqa: E402
from understand.contract import Command, Contract, SignalContract, audit  # noqa: E402
from understand.truth_conditions import truth_conditions_contract  # noqa: E402
from understand.fsm_contract import fsm_contract  # noqa: E402
from understand.prose_direct import prose_direct_contract  # noqa: E402
from understand.derive import (  # noqa: E402
    BOOL_SENTENCE,
    bool_expr_candidate,
    extract_spec_pattern,
    fsm_structure,
    moore_output_issues,
    pattern_window_issues,
)
from understand.drilldown import drill_down, drill_targets  # noqa: E402
from understand.sentences import slice_prompt  # noqa: E402
from understand.table_contract import contract_from_tables  # noqa: E402
from understand.tables import parse_table  # noqa: E402
from understand.tags import extract_tags, spec_reset_level  # noqa: E402

DEFAULT_DATASET = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"

STAGE_ORDER = {"read": 0, "derive": 1, "extract": 2, "validate": 3}
DERIVE_TOOLS = {"table_contract", "minimize_contract", "fsm_structure",
                "bool_expr", "spec_pattern"}
VALIDATE_TOOLS = {"audit", "moore_check", "pattern_check"}


# --------------------------------------------------------------------- 上下文

@dataclass
class ToolContext:
    task_id: str
    prompt: str
    ports: list = field(default_factory=list)
    sentences: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    classification: Any = None
    load: Any = None
    tags: Any = None
    attribution: Any = None
    contract: Any = None                      # 待校验/已产出的契约
    artifacts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)  # 拒绝理由、降级说明
    # 模型读题段的运行参数。client 为 None 时该段不执行，并留下拒绝理由。
    client: Any = None
    model: str = ""
    max_attempts: int = 3
    timeout_seconds: float = 180.0

    def note(self, text: str) -> None:
        self.notes.append(text)

    @property
    def table_kinds(self) -> list[str]:
        return [t.kind for t in self.tables]

    @property
    def spec_forms(self) -> list[str]:
        return list(getattr(self.tags, "spec_forms", []) or [])


@dataclass
class Tool:
    name: str
    stage: str
    description: str
    requirement: str          # 人可读的触发条件，直接进报告
    fn: Callable[[ToolContext], None]
    needs_model: bool = False
    applies: Callable[[ToolContext], bool] = lambda _ctx: True


# ------------------------------------------------------------------ read 工具

def _read_sentences(ctx: ToolContext) -> None:
    ctx.sentences, ctx.ports = slice_prompt(ctx.prompt)
    ctx.artifacts["n_sentences"] = len(ctx.sentences)
    ctx.artifacts["n_ports"] = len(ctx.ports)


def _read_tables(ctx: ToolContext) -> None:
    inputs = [p.name for p in ctx.ports if p.direction == "input"]
    outputs = [p.name for p in ctx.ports if p.direction == "output"]
    ctx.tables = [
        parse_table(s.text, inputs, outputs) for s in ctx.sentences if s.kind == "table"
    ]
    ctx.artifacts["n_tables"] = len(ctx.tables)
    ctx.artifacts["table_kinds"] = ctx.table_kinds


def _read_classify(ctx: ToolContext) -> None:
    ctx.classification = classify(ctx.prompt, ctx.table_kinds)


def _read_load(ctx: ToolContext) -> None:
    # 口径与 cli.py 完全一致：只统计散文句（表格是结构化的、本来就好读）
    prose = [s.text for s in ctx.sentences if s.kind == "text"]
    ctx.load = assess_load(
        ctx.prompt,
        n_sentences=len(prose),
        n_prose_chars=sum(len(t) for t in prose),
        n_tables=len(ctx.tables),
        n_subtypes=len(ctx.classification.subtypes),
    )


def _read_tags(ctx: ToolContext) -> None:
    ctx.tags = extract_tags(
        ctx.prompt,
        circuit_type=ctx.classification.primary,
        table_kinds=ctx.table_kinds,
        ports=ctx.ports,
    )


def _read_attribution(ctx: ToolContext) -> None:
    ctx.attribution = attribute(ctx.sentences, ctx.ports)


# ---------------------------------------------------------------- derive 工具

def _derive_table_contract(ctx: ToolContext) -> None:
    contract, skipped = contract_from_tables(ctx.task_id, ctx.prompt, ctx.ports, ctx.sentences)
    if contract.signals:
        ctx.contract = contract
        ctx.artifacts["contract_source"] = "table"
        ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())
        return
    ctx.note("表驱动未能产出契约：" + ("；".join(skipped[:2]) if skipped else "无可用表格"))


def _derive_fsm_structure(ctx: ToolContext) -> None:
    structure = fsm_structure(ctx.tables, ctx.ports)
    if structure is None:
        ctx.note("状态图/转移表未解析出可用结构")
        return
    ctx.artifacts["fsm"] = {
        "kind": structure["kind"],
        "states": structure["states"],
        "n_transitions": len(structure["transitions"]),
        "output_style": structure["output_style"],
    }
    ctx.artifacts["_fsm_full"] = structure


def _derive_minimize(ctx: ToolContext) -> None:
    """把表驱动得到的枚举契约替换成等价的**最简**形式。

    采用条件很严：**先自证与枚举逐组合等价，再比成本**。
    两个条件缺一不可——化简猜错是静默的（Prob050 的模型就是这么错的），
    而化简变长是白忙（异或类函数的 SOP 无法压缩）。
    """

    from understand.minimize import contract_cost, minimize_text, verify

    enumerated = ctx.contract
    if enumerated is None:
        return
    contract, reports = minimize_text(ctx.task_id, ctx.prompt, ctx.ports, ctx.sentences)
    if not contract.signals:
        for report in reports:
            for note in report.notes:
                ctx.note(f"化简未采用：{note}")
        return

    ok, notes = verify(ctx.task_id, contract, enumerated, ctx.ports, ctx.sentences)
    ctx.artifacts["minimize_verified"] = ok
    if not ok:
        ctx.note("最简形式未能自证与枚举等价，不采用：" + "；".join(notes[:1]))
        return

    enum_cost = contract_cost(enumerated)
    min_cost = contract_cost(contract)
    ctx.artifacts["cost"] = {"enum": enum_cost, "minimized": min_cost}
    if min_cost >= enum_cost:
        ctx.note(f"最简形式 {min_cost} 字面量，枚举 {enum_cost} 个——并不更省，保留枚举")
        return

    ctx.contract = contract
    ctx.artifacts["contract_source"] = "minimize"
    ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())
    for report in reports:
        for note in report.notes:
            ctx.note(f"化简：{note}")


def _derive_spec_pattern(ctx: ToolContext) -> None:
    """抽出题面要求检测的位模式。

    单独成一个工具而不是塞进校验器：**"题面要求检测 1101 这种串行模式"本身就是一种读法**
    （需要滑窗/移位寄存器状态机），与"有状态转移表"是不同的入口。
    Prob151 就是这样一道题：没有表格，靠 `pattern 1101` 才认得出它是串行检测。
    """

    pattern = extract_spec_pattern(ctx.prompt)
    if pattern:
        ctx.artifacts["spec_pattern"] = pattern


def _derive_bool_expr(ctx: ToolContext) -> None:
    result = bool_expr_candidate(ctx.prompt, ctx.sentences, ctx.ports)
    if not result["applies"]:
        return
    ctx.artifacts["bool_expr"] = {
        "candidates": result["candidates"],
        "refusals": result["refusals"],
    }
    if result["refusals"]:
        # 有拒绝就整体不直译（如 Prob131 的子模块陷阱）——不能只挑安全的几条，
        # 因为拒绝理由针对的是"这些式子属于谁"这个问题本身。
        for reason in result["refusals"]:
            ctx.note(f"布尔表达式未采信：{reason}")
        return
    if not result["candidates"]:
        return
    # 无拒绝：直译成契约。题面给的布尔式就是被驱动信号的定义——
    # 组合逻辑、无条件赋值（WHEN true）。表达式的标识符合法性
    # 不在这里重复校验，交给 validate 段的六层审计兜底。
    contract = Contract(task_id=ctx.task_id)
    for cand in result["candidates"]:
        signal = SignalContract(name=cand["signal"], style="combinational")
        signal.commands.append(
            Command(
                guard="true",
                action=f"{cand['signal']} = {cand['expression']}",
                evidence=list(cand.get("evidence") or []),
            )
        )
        contract.signals[cand["signal"]] = signal
    ctx.contract = contract
    ctx.artifacts["contract_source"] = "bool_expr"
    ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())


def _derive_truth_conditions(ctx: ToolContext) -> None:
    """把 "logic-1 when 2, 7, or 15 appears" 型枚举展开成契约（含无关项化简与自证）。"""

    contract, notes = truth_conditions_contract(
        ctx.task_id, ctx.prompt, ctx.ports, ctx.sentences
    )
    if contract is None or not contract.signals:
        ctx.note("真值条件枚举未采信：" + ("；".join(notes[:1]) if notes else "原因未知"))
        return
    ctx.contract = contract
    ctx.artifacts["contract_source"] = "truth_conditions"
    ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())
    for note in notes:
        ctx.note(note)


def _derive_fsm_contract(ctx: ToolContext) -> None:
    """从已抽出的 FSM 结构生成行为契约（状态转移 + Moore/Mealy 输出 + 复位）。"""

    fsm = ctx.artifacts.get("_fsm_full")
    if not fsm:
        ctx.note("FSM 契约未采信：结构缺失")
        return
    contract, notes = fsm_contract(
        ctx.task_id, ctx.prompt, ctx.ports, ctx.sentences, fsm, ctx.tables
    )
    if contract is None or not contract.signals:
        ctx.note("FSM 契约未采信：" + ("；".join(notes) if notes else "原因未知"))
        return
    ctx.contract = contract
    ctx.artifacts["contract_source"] = "fsm_contract"
    ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())
    ctx.artifacts["fsm_states"] = len(fsm["states"])
    for note in notes:
        ctx.note(note)


def _derive_prose_direct(ctx: ToolContext) -> None:
    """一句话散文题（门级/拷贝/常量/位反转/加法器）的确定性直译。"""

    contract, notes = prose_direct_contract(
        ctx.task_id, ctx.prompt, ctx.ports, ctx.sentences
    )
    if contract is None or not contract.signals:
        ctx.note("prose 直译未采信：" + ("；".join(notes[-1:]) if notes else "原因未知"))
        return
    ctx.contract = contract
    ctx.artifacts["contract_source"] = "prose_direct"
    ctx.artifacts["n_commands"] = sum(len(s.commands) for s in contract.signals.values())
    for note in notes:
        ctx.note(note)


# ---------------------------------------------------------------- extract 工具

def _extract_model_contract(ctx: ToolContext) -> None:
    """模型读题：把散文描述转成契约 DSL。

    只在确定性推导出不来时才跑，且**不重复劳动**——表格已经解析好，
    作为权威证据（PARSED TABLE EVIDENCE）直接摆给模型，模型不需要自己数格子。
    审计不过时由 extract 内部带具体错误重写，重写轮次同样计入 token。
    """

    from understand.extract import extract_contract, render_table_evidence

    if ctx.client is None:
        ctx.note("模型读题未执行：未提供客户端")
        return

    # read_strategy 分层（待办 4）：高负担题走 decompose 分步读法，
    # 其余 direct 单次直读。分层依据是静态阅读负担，不花额外模型调用。
    effort = getattr(ctx.load, "effort", "") or ""
    strategy = "decompose" if effort == "high" else "direct"
    ctx.artifacts["read_strategy"] = strategy

    result = extract_contract(
        ctx.client,
        model=ctx.model,
        task_id=ctx.task_id,
        spec=ctx.prompt,
        sentences=ctx.sentences,
        ports=ctx.ports,
        table_hints=render_table_evidence(ctx.tables),
        max_attempts=ctx.max_attempts,
        timeout_seconds=ctx.timeout_seconds,
        strategy=strategy,
        # decompose 逐状态枚举次态，输出体量约为直读的 2-3 倍，
        # 2048 会被截断（Prob133 实测：状态枚到 2'd33 被腰斩、z 段丢失）
        max_tokens=4096 if strategy == "decompose" else 2048,
    )
    ctx.artifacts["model_attempts"] = result.attempts
    ctx.artifacts["model_ok"] = result.ok
    ctx.artifacts["model_elapsed"] = result.elapsed_seconds
    ctx.artifacts["model_usage"] = dict(result.usage)
    ctx.artifacts["_model_responses"] = list(result.responses)

    if result.ok:
        ctx.contract = result.contract
        ctx.artifacts["contract_source"] = "model"
        ctx.artifacts["n_commands"] = sum(
            len(signal.commands) for signal in result.contract.signals.values()
        )
        return

    ctx.artifacts["model_errors"] = result.errors[:8]
    ctx.note("模型读题未通过审计：" + ("；".join(result.errors[:2]) or "无错误信息"))

def _extract_drill_down(ctx: ToolContext) -> None:
    """低置信下钻：只对少数信号再读一轮，主契约的其余部分保持不动。

    触发条件见 drill_targets()：被驱动、题面没点名、契约描述过于单薄。
    范围收得紧是有意的——下钻是逐信号再调一次模型，条件一松就等于每题翻倍。
    """

    targets = drill_targets(ctx)
    if not targets:
        return
    if ctx.client is None:
        ctx.note("下钻未执行：未提供客户端")
        return

    result = drill_down(
        ctx.client,
        model=ctx.model,
        task_id=ctx.task_id,
        spec=ctx.prompt,
        sentences=ctx.sentences,
        ports=ctx.ports,
        contract=ctx.contract,
        targets=list(targets),
        reasons=targets,
        attribution=ctx.attribution,
        timeout_seconds=ctx.timeout_seconds,
    )
    ctx.artifacts["drill"] = result.to_dict()
    ctx.artifacts["_drill_responses"] = list(result.responses)

    # 下钻的消耗要计入总用量，否则 token 与墙钟统计会失真
    usage = ctx.artifacts.setdefault("drill_usage", {})
    for key, value in result.usage.items():
        usage[key] = usage.get(key, 0) + value

    if result.refined:
        ctx.contract = result.contract
        ctx.artifacts["n_commands"] = sum(
            len(signal.commands) for signal in result.contract.signals.values()
        )
        ctx.note("下钻细化了 " + "、".join(result.refined))
    if result.insufficient:
        ctx.note("下钻：模型判定题面证据不足以确定 " + "、".join(result.insufficient))
    if result.ignored:
        ctx.note("下钻：模型越界输出了 " + "、".join(result.ignored) + "，已忽略")
    if not result.ok:
        ctx.note("下钻未能产出可用结果：" + ("；".join(result.errors[:1]) or "原因未知"))

# -------------------------------------------------------------- validate 工具

def _validate_audit(ctx: ToolContext) -> None:
    if ctx.contract is None:
        return
    from understand.extract import spec_audit_context

    issues = audit(
        ctx.contract,
        ports=ctx.ports,
        n_sentences=len(ctx.sentences),
        sentences=ctx.sentences,
        **spec_audit_context(ctx.prompt),
    )
    ctx.artifacts["audit"] = [i for i in issues if i["severity"] == "error"]
    ctx.artifacts["audit_warnings"] = [i for i in issues if i["severity"] == "warning"]


def _validate_moore(ctx: ToolContext) -> None:
    if ctx.contract is None or "_fsm_full" not in ctx.artifacts:
        return
    issues = moore_output_issues(ctx.artifacts["_fsm_full"], ctx.contract, ctx.ports)
    ctx.artifacts["moore_issues"] = issues


def _validate_pattern(ctx: ToolContext) -> None:
    if ctx.contract is None:
        return
    pattern = ctx.artifacts.get("spec_pattern") or extract_spec_pattern(ctx.prompt)
    if not pattern:
        return
    ctx.artifacts["spec_pattern"] = pattern
    ctx.artifacts["pattern_issues"] = pattern_window_issues(ctx.prompt, ctx.contract, ctx.ports)


# ------------------------------------------------------------------- 注册表

TOOLS: list[Tool] = [
    Tool("sentences", "read", "句级切片与编号，抽出端口声明",
         "所有题", _read_sentences),
    Tool("tables", "read", "解析 ASCII 表格（波形/kmap/真值表/转移表/状态图/符号表）",
         "所有题", _read_tables),
    Tool("classify", "read", "主类型 + 子类型（语义优先、结构兜底）",
         "所有题", _read_classify),
    Tool("load", "read", "阅读负担，决定是否下钻",
         "所有题", _read_load),
    Tool("tags", "read", "七维 tag（描述形式/实现约束/原语/时序/易错点…）",
         "所有题", _read_tags),
    Tool("attribution", "read", "句 → 信号归属与完整性",
         "所有题", _read_attribution),

    Tool("table_contract", "derive", "表格直接算出契约（组合类）",
         "有 kmap/真值表/波形且非时序", _derive_table_contract,
         applies=lambda ctx: any(
             t.kind in {"kmap", "truth", "waveform"} and not t.stateful for t in ctx.tables
         )),
    Tool("fsm_structure", "derive", "抽 FSM 结构：状态集/转移/输出标注/Moore-Mealy",
         "有状态图或状态转移表", _derive_fsm_structure,
         applies=lambda ctx: any(
             t.kind in {"state_diagram", "state_transition"} for t in ctx.tables
         )),
    Tool("minimize_contract", "derive", "把枚举契约化简成等价最简式（含 XOR 识别）",
         "已产出表驱动枚举契约", _derive_minimize,
         applies=lambda ctx: ctx.contract is not None
         and any(t.kind in {"kmap", "truth", "waveform"} and not t.stateful for t in ctx.tables)),
    Tool("spec_pattern", "derive", "抽题面要求检测的位模式（串行模式读法的入口）",
         "题面含 pattern/sequence + 位串", _derive_spec_pattern,
         applies=lambda ctx: extract_spec_pattern(ctx.prompt) is not None),
    Tool("bool_expr", "derive", "布尔表达式直译候选（不安全则拒绝）",
         "题面含 boolean function", _derive_bool_expr,
         applies=lambda ctx: bool(BOOL_SENTENCE.search(ctx.prompt))),
    Tool("truth_conditions", "derive", "真值条件枚举展开成契约（含无关项化简与自证）",
         "题面是 logic-1 when <数字列表> 型枚举", _derive_truth_conditions,
         applies=lambda ctx: ctx.contract is None
         and "truth_conditions" in (ctx.spec_forms or [])),
    Tool("fsm_contract", "derive", "FSM 契约生成（转移表/图 -> 行为契约）",
         "已抽出 FSM 结构且尚无契约", _derive_fsm_contract,
         applies=lambda ctx: ctx.contract is None and "_fsm_full" in ctx.artifacts),
    Tool("prose_direct", "derive", "一句话散文题直译（门级/拷贝/常量/加法器）",
         "无表格且尚无契约", _derive_prose_direct,
         applies=lambda ctx: ctx.contract is None and not ctx.tables),

    Tool("model_contract", "extract", "模型从散文抽契约 DSL（带六层审计与重写）",
         "derive 未产出契约", _extract_model_contract, needs_model=True,
         applies=lambda ctx: ctx.contract is None),
    Tool("drill_down", "extract", "低置信信号下钻重读（只发该信号自己的句子）",
         "有契约且存在「未被点名 + 描述单薄」的输出", _extract_drill_down,
         needs_model=True,
         applies=lambda ctx: ctx.contract is not None and bool(drill_targets(ctx))),

    Tool("audit", "validate", "六层审计（溯源/完整/一致/时序/卫生/优先级）",
         "有契约", _validate_audit,
         applies=lambda ctx: ctx.contract is not None),
    Tool("moore_check", "validate", "Moore 输出不得带输入守卫",
         "有契约且已抽出 FSM 结构", _validate_moore,
         applies=lambda ctx: ctx.contract is not None and "_fsm_full" in ctx.artifacts),
    Tool("pattern_check", "validate", "契约滑窗实际模式 vs 题面要求",
         "有契约且题面含位模式", _validate_pattern,
         applies=lambda ctx: ctx.contract is not None
         and extract_spec_pattern(ctx.prompt) is not None),
]

# 已识别但**尚未实现**的工具。列在这里是为了让报告诚实显示覆盖缺口，
# 而不是让"没有输出"看起来像"不需要输出"。
PENDING_TOOLS: list[dict] = [
    {
        "name": "fsm_contract",
        "stage": "derive",
        "covers": 21,
        "blockers": [
            "Prob148 题面状态图本身有错（`A --r0=0,r1=0,r2=0--> D` 应为 r2=1），"
            "环境里的题目数据不可全信，直译会固化错误",
            "转移表（8 题）的 cells 不含转移列，需从 rows 重组，且列名变体多",
            "复位状态、状态编码、Moore 输出在无标注状态上的取值都需要外部约定",
        ],
        "plan": "先把结构抽出来做校验（已完成），再逐题确认数据质量后分小批上线",
    },
    {
        "name": "truth_conditions",
        "stage": "derive",
        "covers": 3,
        "blockers": ["'when 2,7,15 appears' 需先确定被比较的信号与位宽，题面表述变体多"],
        "plan": "收益仅 3 题，排在 fsm_contract 之后",
    },
    {
        "name": "lookup_table",
        "stage": "derive",
        "covers": 2,
        "blockers": ["值是自然语言（'left arrow'），需要额外的符号→编码映射约定"],
        "plan": "低优先",
    },
]


def plan(ctx: ToolContext) -> list[Tool]:
    """静态路由：read / derive / extract 三段里真正适用于这道题的工具。

    validate 段不在这里——它是否适用取决于 derive 有没有产出契约，属于运行时判断。
    """

    chosen = [
        tool
        for tool in TOOLS
        if tool.stage in {"read", "derive", "extract"} and tool.applies(ctx)
    ]
    return sorted(chosen, key=lambda tool: STAGE_ORDER[tool.stage])


def run_task(ctx: ToolContext, *, with_model: bool = False, client=None) -> ToolContext:
    """按阶段顺序执行。

    每个工具在**执行前**再判一次适用性——validate 段的适用条件依赖前序产物
    （比如 moore_check 要求既有契约、又抽出了 FSM 结构），计划阶段无从得知。
    """

    ran: list[str] = []
    for tool in sorted(TOOLS, key=lambda item: STAGE_ORDER[item.stage]):
        if tool.needs_model and not with_model:
            continue
        if not tool.applies(ctx):
            continue
        tool.fn(ctx)
        ran.append(tool.name)
    ctx.artifacts["_ran"] = ran
    return ctx


# ---------------------------------------------------------------------- CLI

def scan_all(dataset_dir: Path, limit: int = 0) -> dict:
    records: list[dict] = []
    tool_hits: Counter = Counter()
    combos: dict[str, Counter] = defaultdict(Counter)
    pending_hits: Counter = Counter()

    prompts = sorted(dataset_dir.glob("Prob*_prompt.txt"))
    if limit:
        prompts = prompts[:limit]

    for path in prompts:
        ctx = ToolContext(task_id=path.name[: -len("_prompt.txt")],
                          prompt=path.read_text(encoding="utf-8", errors="replace"))
        run_task(ctx)
        names = [t.name for t in plan(ctx)]              # 静态路由（read/derive/extract）
        ran = ctx.artifacts.get("_ran", [])              # 实际执行（含 validate）
        derive = [n for n in names if n in DERIVE_TOOLS]
        validate = [n for n in ran if n in VALIDATE_TOOLS]
        for name in names + validate:
            tool_hits[name] += 1
        combos[ctx.classification.primary]["+".join(sorted(derive)) or "(无确定性推导)"] += 1

        if "fsm_structure" in derive and not ctx.contract:
            # FSM 结构有了但契约没出来（缺编码映射 / 题面自相矛盾等被拒绝）
            pending_hits["fsm_contract"] += 1
        if ctx.artifacts.get("bool_expr", {}).get("refusals"):
            pending_hits["bool_expr 被拒"] += 1

        records.append(
            {
                "task_id": ctx.task_id,
                "primary": ctx.classification.primary,
                "spec_forms": ctx.spec_forms,
                "effort": ctx.load.effort,
                "tools": names,
                "derive_tools": derive,
                "validate_tools": validate,
                "contract_from": ctx.artifacts.get("contract_source"),
                "fsm": ctx.artifacts.get("fsm"),
                "bool_expr": ctx.artifacts.get("bool_expr"),
                "spec_pattern": ctx.artifacts.get("spec_pattern"),
                "notes": ctx.notes,
            }
        )

    deterministic = sum(1 for r in records if r["derive_tools"])
    # "table" 与 "minimize" 都是零 token 产出的契约；只数前者会漏掉被化简替换的那批
    contract_ready = sum(1 for r in records if r["contract_from"] in {"table", "minimize", "truth_conditions", "bool_expr", "fsm_contract", "prose_direct"})
    return {
        "n_tasks": len(records),
        "tool_hits": dict(tool_hits.most_common()),
        "derive_combo_by_primary": {k: dict(v.most_common()) for k, v in combos.items()},
        "n_with_derive": deterministic,
        "n_contract_from_table": contract_ready,
        "n_need_model": len(records) - contract_ready,
        "pending_hits": dict(pending_hits),
        "records": records,
    }


def print_report(summary: dict) -> None:
    print(f"题数 {summary['n_tasks']}")
    print("\n各工具触发次数:")
    for name, count in summary["tool_hits"].items():
        print(f"  {name:<16} {count}")

    print("\n按主类型的确定性推导组合:")
    for primary, combos in sorted(summary["derive_combo_by_primary"].items()):
        total = sum(combos.values())
        print(f"  [{primary}] 共 {total} 题")
        for combo, count in sorted(combos.items(), key=lambda kv: -kv[1]):
            print(f"      {combo:<34} {count}")

    print("\n覆盖:")
    print(f"  有确定性推导工具        {summary['n_with_derive']}/{summary['n_tasks']}")
    print(f"  零 token 直接出契约     {summary['n_contract_from_table']}/{summary['n_tasks']}")
    print(f"  需模型兜底             {summary['n_need_model']}/{summary['n_tasks']}")
    if summary["pending_hits"]:
        print(f"  已识别但未实现的工具覆盖: {summary['pending_hits']}")

    notes = [(r["task_id"], n) for r in summary["records"] for n in r["notes"]]
    if notes:
        print(f"\n拒绝/降级记录 {len(notes)} 条（前 8）:")
        for task_id, note in notes[:8]:
            print(f"  {task_id:<28} {note[:88]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="题型 → 工具链路由")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--task-id")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--contract-dir", type=Path, default=None,
                    help="校验已有契约（配合 --task-id）")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    if args.all or not args.task_id:
        summary = scan_all(args.dataset_dir, args.limit)
        print_report(summary)
        out = args.out or AGENT_DIR / "outputs" / "understand_scan" / "toolchain.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[报告] {out}")
        return 0

    prompt_path = args.dataset_dir / f"{args.task_id}_prompt.txt"
    ctx = ToolContext(task_id=args.task_id,
                      prompt=prompt_path.read_text(encoding="utf-8", errors="replace"))
    if args.contract_dir:
        from understand.evaluate_contract import load_contract

        path = args.contract_dir / f"{args.task_id}.json"
        if path.is_file():
            ctx.contract = load_contract(path)
    run_task(ctx)

    print(f"任务 {ctx.task_id}")
    print("工具链（按执行顺序）:")
    for tool in plan(ctx):
        flag = " [需模型]" if tool.needs_model else ""
        print(f"  {STAGE_ORDER[tool.stage]} {tool.stage:<9} {tool.name:<16}{flag}  ← {tool.requirement}")
    print("\n产物:")
    for key, value in ctx.artifacts.items():
        if key.startswith("_"):
            continue
        print(f"  {key} = {json.dumps(value, ensure_ascii=False)[:160]}")
    if ctx.notes:
        print("\n拒绝/降级:")
        for note in ctx.notes:
            print(f"  - {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
