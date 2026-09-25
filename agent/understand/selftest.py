"""格式扰动自检：验证"分类不依赖表格结构"。

背景：表格结构解析依赖正则，题目格式一变就可能解析失败。设计上要求
**分类由题面语义词决定，结构只提供证据**，所以除"删掉语义词"外，
任何表格格式扰动都不应改变分类结论。本脚本把这个不变式变成可自动检测的东西。

用法：
    cd agent && python -m understand.selftest
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from understand.classify import classify
from understand.sentences import PortDecl, Sentence, slice_prompt
from understand.tables import parse_table

# 复位/时序类用例需要自己的端口表，不能沿用下面那组 sel/a/b/out
SEQ_PORTS = [
    PortDecl("clk", "input", 1, 0),
    PortDecl("areset", "input", 1, 0),
    PortDecl("en", "input", 1, 0),
    PortDecl("d", "input", 1, 0),
    PortDecl("q", "output", 1, 0),
]


REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"

CASES = (
    "Prob050_kmap1",       # 卡诺图
    "Prob090_circuit1",    # 波形
    "Prob119_fsm3",        # 状态转移表
    "Prob109_fsm1",        # 状态图（Moore 记法）
    "Prob088_ece241_2014_q5b",  # 状态图（Mealy 记法）
    "Prob069_truthtable1", # 真值表
)


def pipeline(text: str) -> tuple[str, str, list[str]]:
    sentences, ports = slice_prompt(text)
    ins = [p.name for p in ports if p.direction == "input"]
    outs = [p.name for p in ports if p.direction == "output"]
    kinds = []
    for sent in sentences:
        if sent.kind != "table":
            continue
        kinds.append(parse_table(sent.text, ins, outs).kind)
    result = classify(text, kinds)
    return result.primary, result.basis, result.warnings


def mutations(text: str) -> dict[str, str]:
    """一组格式扰动。baseline 之外的扰动都不该改变分类。"""

    out = {"baseline": text}
    out["无竖线"] = text.replace("|", " ")
    out["多余空格"] = re.sub(r"[ \t]+", "   ", text)
    out["删表头"] = _drop_table_header(text)
    out["换分隔为逗号"] = text.replace("|", ",")
    out["删语义词"] = _drop_keywords(text)
    return out


def _drop_table_header(text: str) -> str:
    """删掉表格的第一行（通常是表头）。"""

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        is_table = (
            "|" in line
            or re.match(r"^\s*\d+\s*(?:ns|ps|us|ms|s)\s+\S+", line)
            or ("--" in line and "->" in line)
        )
        if is_table:
            start = max(0, idx - 2)
            return "\n".join(lines[:start] + lines[idx:])
    return text


def _drop_keywords(text: str) -> str:
    """删掉题型语义词——这是唯一允许改变分类的扰动。"""

    return re.sub(
        r"\b(?:Karnaugh|k-map|truth table|simulation waveforms?|waveforms?|"
        r"state machines?|finite[- ]state|Mealy|Moore)\b",
        "circuit",
        text,
        flags=re.IGNORECASE,
    )


AUDIT_CASES: tuple[tuple[str, str, set[str]], ...] = (
    (
        "正常契约",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a          [S3]
  WHEN sel=1: out = b          [S4]
""",
        set(),
    ),
    (
        "缺溯源引用",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a
""",
        {"soundness"},
    ),
    (
        "引用越界",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a          [S99]
""",
        {"soundness"},
    ),
    (
        "组合信号带时钟",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: clk pos
  RESET: none
  WHEN sel=0: out = a          [S3]
""",
        {"timing"},
    ),
    (
        "没有输出契约",
        """SIGNAL: a
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: a = a            [S3]
""",
        {"completeness"},
    ),
    (
        "引用未声明信号",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = zzz        [S3]
""",
        {"consistency"},
    ),
    (
        "时序信号缺时钟",
        """SIGNAL: out
  STYLE: sequential
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a          [S3]
""",
        {"timing"},
    ),
    # ---- 以下四条是 2026-09-20 人工逐条核对补出来的盲区 ----
    # 它们全部能骗过原先的五层审计，因此必须有回归用例锁住。
    (
        "重复守卫(死代码)",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a          [S3]
  WHEN sel=0: out = b          [S4]
""",
        {"priority"},
    ),
    (
        "兜底未置末",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN 1'b1: out = 0           [S3]
  WHEN sel=1: out = b          [S4]
""",
        {"priority"},
    ),
    (
        "复位电平自相矛盾",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: areset async high
  WHEN areset = 0: q = 0       [S3]
  WHEN en: q = d               [S4]
""",
        {"timing"},
        {"ports": SEQ_PORTS},
    ),
    (
        "复位类型与题面矛盾",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: areset sync
  WHEN areset = 1: q = 0       [S3]
  WHEN en: q = d               [S4]
""",
        {"timing"},
        {"ports": SEQ_PORTS, "timing_tags": ["reset_async"]},
    ),
    (
        "复位无动作",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: areset async high
  WHEN en: q = d               [S4]
""",
        {"completeness"},
        {"ports": SEQ_PORTS},
    ),
    (
        "枚举需求漏引",
        """SIGNAL: out
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN sel=0: out = a          [S3]
""",
        {"completeness"},
        {
            "sentences": [
                Sentence(3, "text", "(1) do the first thing.", 0, 0),
                Sentence(4, "text", "(2) do the second thing.", 0, 0),
            ]
        },
    ),
    (
        "非零复位被清零",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: reset sync high
  WHEN reset = 1: q = 0        [S3]
  WHEN else: q = 5             [S4]
""",
        {"timing"},
        {"ports": SEQ_PORTS, "timing_tags": ["reset_value_nonzero"]},
    ),
    (
        "非零复位动作正确",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: reset sync high
  WHEN reset = 1: q = 8'h34    [S3]
  WHEN else: q = 5             [S4]
""",
        set(),
        {"ports": SEQ_PORTS, "timing_tags": ["reset_value_nonzero"]},
    ),
    (
        "题面只写下降沿却声明上升沿",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: reset sync high
  WHEN reset = 1: q = 8'h34    [S3]
  WHEN else: q = 5             [S4]
""",
        {"timing"},
        {"ports": SEQ_PORTS, "timing_tags": ["edge_neg"]},
    ),
    (
        "下降沿声明与题面一致",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk neg
  RESET: reset sync high
  WHEN reset = 1: q = 8'h34    [S3]
  WHEN else: q = 5             [S4]
""",
        set(),
        {"ports": SEQ_PORTS, "timing_tags": ["edge_neg"]},
    ),
    (
        "题面电平与守卫矛盾",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: areset sync
  WHEN areset = 0: q = 0       [S3]
  WHEN en: q = d               [S4]
""",
        {"timing"},
        {"ports": SEQ_PORTS, "spec_reset_level": "high"},
    ),
    # 反向用例：else 分支的复位极性天然相反，绝不能判成电平矛盾。
    # Prob040 就因为这条栽过——它其实完全正确（已有 WHEN reset = 1 作为复位动作）。
    (
        "复位else分支不误报",
        """SIGNAL: q
  STYLE: sequential
  CLOCK: clk pos
  RESET: areset async high
  WHEN areset = 1: q = 0                    [S3]
  WHEN areset = 0 and en: q = d             [S4]
""",
        set(),
        {"ports": SEQ_PORTS, "spec_reset_level": "high"},
    ),
)


def check_audit() -> int:
    """契约审计自测：注入已知缺陷，确认对应层一定能抓到。"""

    from understand.contract import audit, parse_contract
    from understand.sentences import PortDecl

    ports = [
        PortDecl("sel", "input", 1, 0),
        PortDecl("a", "input", 1, 0),
        PortDecl("b", "input", 1, 0),
        PortDecl("out", "output", 1, 0),
    ]

    print("\n契约审计自测（注入缺陷 → 期望被哪一层抓到）")
    failures = 0
    for case in AUDIT_CASES:
        label, dsl, expected_layers = case[0], case[1], case[2]
        extra_kwargs = case[3] if len(case) > 3 else {}
        contract, parse_errors = parse_contract(dsl, task_id="selftest")
        kwargs = {"ports": ports, "n_sentences": 10, **extra_kwargs}
        issues = audit(contract, **kwargs)
        hit = {issue["layer"] for issue in issues if issue["severity"] == "error"}
        hit |= {issue["layer"] for issue in issues if issue["severity"] == "warning"}
        missing = expected_layers - hit
        extra = expected_layers and not expected_layers & hit
        status = "通过" if not missing and not extra else "未通过"
        if status == "未通过":
            failures += 1
        print(
            f"  {label:<16} 解析错{len(parse_errors)} 命中层={sorted(hit)} "
            f"期望={sorted(expected_layers) or ['无']}  {status}"
        )
    print(f"  审计自测失败项 = {failures}")
    return failures


MOORE_FSM = {
    "kind": "state_diagram",
    "states": ["A", "B", "C"],
    "transitions": [
        {"from": "B", "input": "r0=1", "to": "B", "output": "g0=1", "scope": "state"},
        {"from": "B", "input": "r0=0", "to": "A", "output": "g0=1", "scope": "state"},
        {"from": "C", "input": "r1=1", "to": "C", "output": "g1=1", "scope": "state"},
        {"from": "C", "input": "r1=0", "to": "A", "output": "g1=1", "scope": "state"},
    ],
    "output_style": "moore",
    "annotated_states": ["B", "B", "C", "C"],
}

MOORE_PORTS = [
    PortDecl("clk", "input", 1, 0),
    PortDecl("r", "input", 3, 0),
    PortDecl("g", "output", 3, 0),
]

WINDOW_PORTS = [
    PortDecl("clk", "input", 1, 0),
    PortDecl("data", "input", 1, 0),
    PortDecl("state", "output", 2, 0),
]

# (标签, 契约 DSL, 期望是否报错)
DERIVE_CASES = [
    (
        "Moore输出带输入守卫",
        """SIGNAL: g
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN (r[0] == 1): g = 3'b100     [S1]
  WHEN TRUE: g = 3'b000            [S2]
""",
        True,
    ),
    (
        "Moore输出只看状态(正确)",
        """SIGNAL: g
  STYLE: combinational
  CLOCK: none
  RESET: none
  WHEN (state == 2'd1): g = 3'b100  [S1]
  WHEN TRUE: g = 3'b000             [S2]
""",
        False,
    ),
    (
        "滑窗顺序错(1011)",
        """SIGNAL: state
  STYLE: sequential
  CLOCK: clk pos
  RESET: none
  WHEN (state == 2'd0) && (data == 1'b1) && (prev == 1'b1) && (prev2 == 1'b0) && (prev3 == 1'b1): state = 2'd1    [S1]
  WHEN (state == 2'd0): prev = data    [S2]
  WHEN (state == 2'd0): prev2 = prev   [S3]
  WHEN (state == 2'd0): prev3 = prev2  [S4]
""",
        True,
    ),
    (
        "滑窗顺序对(1101)",
        """SIGNAL: state
  STYLE: sequential
  CLOCK: clk pos
  RESET: none
  WHEN (state == 2'd0) && (data == 1'b1) && (prev == 1'b0) && (prev2 == 1'b1) && (prev3 == 1'b1): state = 2'd1    [S1]
  WHEN (state == 2'd0): prev = data    [S2]
  WHEN (state == 2'd0): prev2 = prev   [S3]
  WHEN (state == 2'd0): prev3 = prev2  [S4]
""",
        False,
    ),
]

SPEC_WITH_PATTERN = "The state machine is started when the pattern 1101 is detected."


def check_derive() -> int:
    """语义校验器自测：Moore 输出与滑窗模式。

    这两个校验器补的是 2026-09-20 人工核对留下的盲区（Prob148 / Prob151）。
    它们能抓到的东西六层审计一条都抓不到，所以**必须**同时锁住正向和反向——
    误报会让整套校验失去可信度。
    """

    from understand.contract import parse_contract
    from understand.derive import moore_output_issues, pattern_window_issues

    print("\n语义校验器自测（Moore 输出 / 滑窗模式）")
    failures = 0
    for label, dsl, expect_error in DERIVE_CASES:
        contract, _ = parse_contract(dsl, task_id="selftest")
        ports = MOORE_PORTS if "g" in dsl.splitlines()[0] else WINDOW_PORTS
        issues = moore_output_issues(MOORE_FSM, contract, ports) if ports is MOORE_PORTS else []
        issues += pattern_window_issues(SPEC_WITH_PATTERN, contract, ports)
        errors = [i for i in issues if i["severity"] == "error"]
        ok = bool(errors) == expect_error
        if not ok:
            failures += 1
        print(
            f"  {label:<22} 报错={bool(errors)} 期望={expect_error}  "
            f"{'通过' if ok else '未通过'}"
        )
        for issue in errors:
            print(f"        → {issue['message'][:84]}")
    print(f"  语义校验自测失败项 = {failures}")
    return failures


def check_bool_expr_refusal() -> int:
    """布尔表达式工具：必须能拒绝"描述子模块"的题面（Prob131 的教训）。"""

    from understand.derive import bool_expr_candidate
    from understand.sentences import Sentence

    ports = [
        PortDecl("x", "input", 1, 0),
        PortDecl("y", "input", 1, 0),
        PortDecl("z", "output", 1, 0),
    ]
    sentence = Sentence(0, "text", "The module should implement the boolean function z = (x^y) & x.", 0, 0)

    print("\n拒绝能力自测（工具必须敢于拒绝，且只在该拒绝时拒绝）")
    failures = 0
    cases = [
        ("布尔表达式·普通题面", sentence.text, False),
        ("布尔表达式·含子模块", sentence.text + " The module is implemented with two A submodules.", True),
        ("布尔表达式·含实例化", sentence.text + " Instantiate module A twice.", True),
    ]
    for label, prompt, expect_refusal in cases:
        result = bool_expr_candidate(prompt, [sentence], ports)
        refused = bool(result["refusals"])
        ok = refused == expect_refusal
        if not ok:
            failures += 1
        print(f"  {label:<24} 拒绝={refused} 期望={expect_refusal}  {'通过' if ok else '未通过'}")

    # 表格驱动与化简必须共用同一道子模块防线：Prob131 的波形属于子模块 B，
    # 顶层 z 是 A/B 组合出来的，函数不同——早先整条表驱动链路都漏了这道防线。
    from understand.minimize import minimize_text
    from understand.table_contract import contract_from_tables
    from understand.sentences import Sentence

    wave = Sentence(
        0, "table", "  time  x  y  z\n  0ns   0  0  1\n  5ns   1  0  0\n  10ns  0  1  0\n  15ns  1  1  1",
        0, 0,
    )
    plain = "The module should implement a combinational circuit."
    hier = "Module A implements the function. The module is implemented with two A submodules."
    for label, text, expect_refusal in (
        ("表驱动·普通题面", plain, False),
        ("表驱动·含子模块", hier, True),
        ("化简·普通题面", plain, False),
        ("化简·含子模块", hier, True),
    ):
        if label.startswith("表驱动"):
            built, reasons = contract_from_tables("selftest", text, ports, [wave])
            refused = not built.signals
        else:
            built, reports = minimize_text("selftest", text, ports, [wave])
            refused = not built.signals
        ok = refused == expect_refusal
        if not ok:
            failures += 1
        print(f"  {label:<24} 拒绝={refused} 期望={expect_refusal}  {'通过' if ok else '未通过'}")

    # 采用规则：无自证不采用、不比枚举更省不采用
    from understand.minimize import should_adopt

    for label, proof, mine, enum, expect in (
        ("自证通过且更省→采用", True, 6, 24, True),
        ("未自证→不采用", False, 6, 24, False),
        ("无基准→不采用", True, 6, None, False),
        ("不比枚举更省→不采用", True, 30, 24, False),
        ("与枚举同长→不采用", True, 24, 24, False),
    ):
        adopted, _ = should_adopt(proof, mine, enum)
        ok = adopted == expect
        if not ok:
            failures += 1
        print(f"  {label:<24} 采用={adopted} 期望={expect}  {'通过' if ok else '未通过'}")

    print(f"  拒绝能力自测失败项 = {failures}")
    return failures


# (标签, 指定项, 无关项, 变量表, 期望的字面量上界, 期望形式)
BOOLMIN_CASES = [
    ("常量 0", set(), set(), ["a"], 0, "sop"),
    ("a AND b", {3}, set(), ["a", "b"], 2, "sop"),
    ("三变量多数", {3, 5, 6, 7}, set(), ["a", "b", "c"], 6, "sop"),
    ("二变量异或", {1, 2}, set(), ["a", "b"], 3, "xor"),
    ("四变量异或", {1, 2, 4, 7, 8, 11, 13, 14}, set(), ["a", "b", "c", "d"], 7, "xor"),
    ("异或的取反", {0, 3, 5, 6}, set(), ["a", "b", "c"], 6, "xor"),
    ("无关项吸收", {0}, {1, 2}, ["a", "b"], 1, "sop"),
]


def check_boolmin() -> int:
    """化简引擎自测。

    断言用**逐组合语义等价 + 字面量上界**，不用字符串比对——
    无关项存在时最简式本来就不唯一（`~a` 与 `~b` 可以都对），按字符串比会得出假结论。
    XOR 类必须走异或形式：两级与或式对异或无法压缩，硬套 SOP 比逐格枚举还长。
    """

    from understand.boolmin import best_expr, evaluate, xor_form

    print("\n化简引擎自测（语义等价 + 字面量上界 + 规范形选择）")
    failures = 0
    for label, ones, dcs, names, bound, form in BOOLMIN_CASES:
        expr, chosen = best_expr(ones, dcs, names)
        literals = 0 if expr in {"1'b0", "1'b1"} else sum(
            len([lit for lit in part.split("&") if lit.strip()]) for part in expr.split(" | ")
        ) + (expr.count("^") if "^" in expr else 0)
        bad = sum(
            1
            for index in range(1 << len(names))
            if index not in dcs
            and evaluate(
                expr,
                {n: (index >> (len(names) - 1 - i)) & 1 for i, n in enumerate(names)},
                names,
            )
            != (1 if index in ones else 0)
        )
        ok = bad == 0 and chosen == form and literals <= bound
        if not ok:
            failures += 1
        print(f"  {label:<14} {expr:<32} 形式={chosen:<4} 字面量={literals:<3} "
              f"{'通过' if ok else f'未通过(等价错{bad})'}")

    # 反向用例：非异或函数不能被硬套成异或
    xor_missed = xor_form({3}, set(), ["a", "b"])
    if xor_missed is not None:
        failures += 1
    print(f"  非异或函数不误判为 XOR  结果={xor_missed}  "
          f"{'通过' if xor_missed is None else '未通过'}")
    print(f"  化简引擎失败项 = {failures}")
    return failures


def check_drill() -> int:
    """下钻触发条件：正向（该触发）与反向（不该触发）都要有。

    条件一松就等于每题多花一次模型调用；一紧则危险信号永远补不到。
    所以两个方向都必须锁住，不能只测正向。
    """

    from types import SimpleNamespace

    from understand.contract import Command, Contract, SignalContract
    from understand.drilldown import drill_targets

    def make_ctx(*, unmentioned: list[str], commands: list[str], effort: str = "low"):
        contract = Contract(task_id="selftest")
        signal = SignalContract(name="out")
        for guard in commands:
            signal.commands.append(Command(guard=guard, action="out = 1", evidence=[1]))
        contract.signals["out"] = signal
        attribution = SimpleNamespace(unmentioned_outputs=list(unmentioned))
        return SimpleNamespace(
            contract=contract,
            attribution=attribution,
            load=SimpleNamespace(effort=effort),
        )

    cases = [
        (
            "未被点名 + 描述单薄",
            make_ctx(unmentioned=["out"], commands=[""], effort="medium"),
            ["out"],
        ),
        ("已被点名", make_ctx(unmentioned=[], commands=[""], effort="medium"), []),
        (
            "未被点名但描述充分",
            make_ctx(unmentioned=["out"], commands=["a=1", "b=1", "c=1"], effort="medium"),
            [],
        ),
        (
            "长文本题放宽",
            make_ctx(unmentioned=["out"], commands=["a=1", "b=1", "c=1"], effort="high"),
            ["out"],
        ),
        # 短题不下钻：题面一句话就把功能说全了，再问一遍只是白花调用
        ("短题不下钻", make_ctx(unmentioned=["out"], commands=[""], effort="low"), []),
        ("无契约不下钻", SimpleNamespace(contract=None, attribution=None, load=None), []),
    ]

    print("\n下钻触发条件自测（正向 + 反向）")
    failures = 0
    for label, ctx, expected in cases:
        got = sorted(drill_targets(ctx))
        ok = got == sorted(expected)
        if not ok:
            failures += 1
        print(f"  {label:<22} 触发={got}  期望={sorted(expected)}  {'通过' if ok else '未通过'}")
    print(f"  下钻触发条件失败项 = {failures}")

    # 「证据不足」必须带理由：模型很容易拿它躲开难写的信号，
    # 而不带理由的回答无法区分"真读不懂"和"不想写"。
    from understand.drilldown import GAP, _parse_insufficient

    print("\n下钻应答解析自测")
    parse_cases = [
        (
            "带理由的证据不足",
            "INSUFFICIENT EVIDENCE FOR: out — the text never states the reset value",
            ["out"],
            [],
        ),
        ("无理由的证据不足", "INSUFFICIENT EVIDENCE FOR: out", [], ["out"]),
        ("理由过短", "INSUFFICIENT EVIDENCE FOR: out — unclear", [], ["out"]),
    ]
    for label, text, want_ok, want_bad in parse_cases:
        accepted, unreasoned = _parse_insufficient(text, {"out"})
        ok = accepted == want_ok and unreasoned == want_bad
        if not ok:
            failures += 1
        print(f"  {label:<18} 认账={accepted} 驳回={unreasoned}  {'通过' if ok else '未通过'}")

    gap_text = "SIGNAL: out\n  WHEN true: out = $countones(in)   [S4]\n  # GAP: reset value not given"
    gaps = GAP.findall(gap_text)
    ok = gaps == ["reset value not given"]
    if not ok:
        failures += 1
    print(f"  {'缺口标注解析':<16} {gaps}  {'通过' if ok else '未通过'}")

    print(f"  下钻自测失败项 = {failures}")
    return failures


def check_truth_conditions() -> int:
    """真值条件枚举展开：正向出契约且自证通过，反向（越界 / 交叠）必须拒绝。"""

    from understand.sentences import PortDecl, Sentence
    from understand.truth_conditions import truth_conditions_contract

    print("\n真值条件枚举展开自测（正向 + 反向）")
    ports = [
        PortDecl("a", "input", 1, 0),
        PortDecl("b", "input", 1, 0),
        PortDecl("c", "input", 1, 0),
        PortDecl("d", "input", 1, 0),
        PortDecl("out_sop", "output", 1, 0),
        PortDecl("out_pos", "output", 1, 0),
    ]
    good = (
        "generates a logic-1 when 2, 7, or 15 appears on the inputs, and a "
        "logic-0 when 0, 1, 4, 5, 6, 9, 10, 13, or 14 appears. The input "
        "conditions for the numbers 3, 8, 11, and 12 never occur in this system."
    )
    sentences = [Sentence(0, "text", good, 0, 0)]
    failures = 0

    contract, notes = truth_conditions_contract("t", good, ports, sentences)
    ok = contract is not None and set(contract.signals) == {"out_sop", "out_pos"}
    if not ok:
        failures += 1
    sig = list(contract.signals) if contract else None
    print(f"  正向展开出契约            {'通过' if ok else '未通过'}  signals={sig}")

    bad_range = "generates a logic-1 when 20 appears on the inputs"
    contract2, notes2 = truth_conditions_contract("t", bad_range, ports, sentences)
    ok2 = contract2 is None
    if not ok2:
        failures += 1
    print(f"  枚举值越界应拒绝          {'通过' if ok2 else '未通过'}  {notes2[:1]}")

    overlap = (
        "generates a logic-1 when 3 appears on the inputs, and a "
        "logic-0 when 3 or 5 appears."
    )
    contract3, notes3 = truth_conditions_contract("t", overlap, ports, sentences)
    ok3 = contract3 is None
    if not ok3:
        failures += 1
    print(f"  集合交叠应拒绝            {'通过' if ok3 else '未通过'}  {notes3[:1]}")

    print(f"  真值条件展开自测失败项 = {failures}")
    return failures


def check_fsm_contract() -> int:
    """FSM 契约生成：正向（时序 Moore / 组合式带编码）出契约，
    反向（题面转移自相矛盾 / 组合式缺编码映射）必须拒绝。"""

    from understand.sentences import PortDecl, Sentence
    from understand.tables import TableParse
    from understand.fsm_contract import fsm_contract

    print("\nFSM 契约生成自测（正向 + 反向）")
    failures = 0

    # ---- 正向 1：完整时序 Moore（符号状态 + 异步复位句）----
    ports = [
        PortDecl("clk", "input", 1, 0),
        PortDecl("areset", "input", 1, 0),
        PortDecl("in", "input", 1, 0),
        PortDecl("out", "output", 1, 0),
    ]
    sentences = [
        Sentence(0, "table", "  A (0) --0--> A\n  A (0) --1--> B\n"
                            "  B (0) --0--> A\n  B (1) --1--> B", 0, 0),
        Sentence(1, "text", "Reset is an active-high asynchronous reset to state A.", 0, 0),
    ]
    tables = [TableParse(kind="state_diagram")]
    fsm = {
        "kind": "state_diagram",
        "states": ["A", "B"],
        "output_style": "moore",
        "transitions": [
            {"from": "A", "input": "in=0", "to": "A", "output": "0", "scope": "state"},
            {"from": "A", "input": "in=1", "to": "B", "output": "0", "scope": "state"},
            {"from": "B", "input": "in=0", "to": "A", "output": "1", "scope": "state"},
            {"from": "B", "input": "in=1", "to": "B", "output": "1", "scope": "state"},
        ],
    }
    c, notes = fsm_contract("t", "prompt", ports, sentences, fsm, tables)
    ok = (
        c is not None
        and "state" in c.signals
        and c.signals["state"].reset == "areset"
        and c.signals["state"].reset_kind == "async"
        and c.signals["state"].commands[0].action == "state = A"
        and any(cmd.action == "out = 1'b1" and cmd.guard == "(state == B)"
                for cmd in c.signals["out"].commands)
        and all(cmd.evidence for sig in c.signals.values() for cmd in sig.commands)
    )
    if not ok:
        failures += 1
    print(f"  时序 Moore 出契约（复位+输出+溯源）  {'通过' if ok else '未通过'}  {notes[:1]}")

    # ---- 反向 1：同状态同条件指向不同次态，必须拒绝 ----
    fsm_bad = dict(fsm)
    fsm_bad["transitions"] = fsm["transitions"] + [
        {"from": "A", "input": "in=1", "to": "A", "output": "0", "scope": "state"},
    ]
    c2, notes2 = fsm_contract("t", "prompt", ports, sentences, fsm_bad, tables)
    ok2 = c2 is None and any("自相矛盾" in n for n in notes2)
    if not ok2:
        failures += 1
    print(f"  转移自相矛盾应拒绝        {'通过' if ok2 else '未通过'}  {notes2[:1]}")

    # ---- 反向 2：组合式子问题缺编码映射，必须拒绝 ----
    ports_cb = [
        PortDecl("y", "input", 3, 0),
        PortDecl("w", "input", 1, 0),
        PortDecl("Y1", "output", 1, 0),
    ]
    sentences_cb = [Sentence(0, "table", "  A (0) --0--> B", 0, 0)]
    fsm_cb = {
        "kind": "state_diagram",
        "states": ["A", "B", "C", "D", "E", "F"],
        "output_style": "moore",
        "transitions": [
            {"from": "A", "input": "0", "to": "B", "output": "0", "scope": "state"},
        ],
    }
    c3, notes3 = fsm_contract("t", "prompt", ports_cb, sentences_cb, fsm_cb)
    ok3 = c3 is None and any("编码无法从题面确定" in n for n in notes3)
    if not ok3:
        failures += 1
    print(f"  组合式缺编码映射应拒绝    {'通过' if ok3 else '未通过'}  {notes3[:1]}")

    # ---- 正向 2：组合式显式编码，next_state / 次态位出契约 ----
    prompt_enc = "Use the following one-hot state encoding: A=4'b0001, B=4'b0010, C=4'b0100, D=4'b1000."
    ports_enc = [
        PortDecl("in", "input", 1, 0),
        PortDecl("state", "input", 4, 0),
        PortDecl("next_state", "output", 4, 0),
        PortDecl("out", "output", 1, 0),
    ]
    sentences_enc = [Sentence(0, "table", "State | Next state", 0, 0)]
    fsm_enc = {
        "kind": "state_transition",
        "states": ["A", "B", "C", "D"],
        "output_style": "moore",
        "transitions": [
            {"from": "A", "input": "in=0", "to": "A", "output": "0", "scope": "state"},
            {"from": "A", "input": "in=1", "to": "B", "output": "0", "scope": "state"},
            {"from": "B", "input": "in=0", "to": "C", "output": "0", "scope": "state"},
            {"from": "B", "input": "in=1", "to": "B", "output": "0", "scope": "state"},
            {"from": "C", "input": "in=0", "to": "D", "output": "0", "scope": "state"},
            {"from": "C", "input": "in=1", "to": "D", "output": "0", "scope": "state"},
            {"from": "D", "input": "in=0", "to": "A", "output": "1", "scope": "state"},
            {"from": "D", "input": "in=1", "to": "B", "output": "1", "scope": "state"},
        ],
    }
    c4, notes4 = fsm_contract("t", prompt_enc, ports_enc, sentences_enc, fsm_enc)
    ok4 = (
        c4 is not None
        and "next_state" in c4.signals
        and any(cmd.guard == "(state[0] == 1) && (in == 1)"
                and cmd.action == "next_state = 4'b0010"
                for cmd in c4.signals["next_state"].commands)
        and any(cmd.action == "out = 1'b1" for cmd in c4.signals["out"].commands)
    )
    if not ok4:
        failures += 1
    print(f"  组合式带编码出契约        {'通过' if ok4 else '未通过'}  {notes4[:1]}")

    print(f"  FSM 契约生成自测失败项 = {failures}")
    return failures


def check_prose_direct() -> int:
    """一句话散文直译：正向出契约且过审计，反向（气泡门 / 覆盖不全）必须拒绝。"""

    from understand.sentences import PortDecl, Sentence
    from understand.prose_direct import prose_direct_contract
    from understand.contract import audit

    print("\nprose 直译自测（正向 + 反向）")
    failures = 0

    def run(ports, text):
        sentences = [Sentence(0, "text", text, 0, 0)]
        return prose_direct_contract("t", text, ports, sentences), sentences

    # 正向 1：NOR 门
    ports = [PortDecl("in1", "input", 1, 0), PortDecl("in2", "input", 1, 0),
             PortDecl("out", "output", 1, 0)]
    (c, notes), sents = run(ports, "The module should implement a 2-input NOR gate.")
    ok = c is not None and c.signals["out"].commands[0].action == "out = ~(in1 | in2)"
    if ok:
        issues = audit(c, ports=ports, n_sentences=1, sentences=sents)
        ok = not [i for i in issues if i.get("severity") == "error"]
    if not ok:
        failures += 1
    print(f"  NOR 门直译 + 审计         {'通过' if ok else '未通过'}  {notes[-1:]}")

    # 正向 2：按输出名的归约门组
    ports2 = [PortDecl("in", "input", 4, 0), PortDecl("out_and", "output", 1, 0),
              PortDecl("out_or", "output", 1, 0), PortDecl("out_xor", "output", 1, 0)]
    text2 = ("The module should implement a combinational circuit with four inputs, "
             "in[3:0]. There are 3 outputs: (1) out_and : output of a 4-input AND gate "
             "(2) out_or : output of a 4-input OR gate (3) out_xor : output of a "
             "4-input XOR gate.")
    (c2, notes2), sents2 = run(ports2, text2)
    ok2 = c2 is not None and set(c2.signals) == {"out_and", "out_or", "out_xor"} and \
        c2.signals["out_and"].commands[0].action == "out_and = &in"
    if ok2:
        issues2 = audit(c2, ports=ports2, n_sentences=1, sentences=sents2)
        ok2 = not [i for i in issues2 if i.get("severity") == "error"]
    if not ok2:
        failures += 1
    print(f"  归约门组直译 + 审计       {'通过' if ok2 else '未通过'}  {notes2[-1:]}")

    # 正向 3：带气泡的 AND 门（电路描述家族，气泡输入取反）
    ports3 = [PortDecl("in1", "input", 1, 0), PortDecl("in2", "input", 1, 0),
              PortDecl("out", "output", 1, 0)]
    text3 = ("Two inputs (in1 and in2) go to an AND gate, but the in2 input to the "
             "AND gate has a bubble. The output of the AND gate is connected to 'out'.")
    (c3, notes3), sents3 = run(ports3, text3)
    ok3 = c3 is not None and c3.signals["out"].commands[0].action == "out = (in1 & ~in2)"
    if ok3:
        issues3 = audit(c3, ports=ports3, n_sentences=1, sentences=sents3)
        ok3 = not [i for i in issues3 if i.get("severity") == "error"]
    if not ok3:
        failures += 1
    print(f"  气泡 AND 门直译 + 审计     {'通过' if ok3 else '未通过'}  {notes3[-1:]}")

    # 反向 2：含子模块的电路描述必须拒绝（Bubble 的门组语境不够也不能猜）
    ports4 = [PortDecl("a", "input", 1, 0), PortDecl("b", "input", 1, 0),
              PortDecl("out", "output", 1, 0), PortDecl("extra", "output", 1, 0)]
    (c4, notes4), _ = run(ports4, "The module should implement a 2-input NOR gate.")
    # 单门家族只认单输出：多出的输出无法归因，必须整体拒绝（不管走哪条拒绝路径）
    ok4 = c4 is None and bool(notes4)
    if not ok4:
        failures += 1
    print(f"  输出覆盖不全应拒绝        {'通过' if ok4 else '未通过'}  {notes4[-1:]}")

    # 正向 3：位序反转（拼接方向：低索引在前才是反转，写反了就是恒等）
    ports5 = [PortDecl("in", "input", 4, 0), PortDecl("out", "output", 4, 0)]
    (c5, notes5), _ = run(ports5, "The module should reverse the bit ordering of the "
                                 "input port and write the result to the output port.")
    ok5 = c5 is not None and c5.signals["out"].commands[0].action == \
        "out = {in[0], in[1], in[2], in[3]}"
    if not ok5:
        failures += 1
    print(f"  位序反转方向正确          {'通过' if ok5 else '未通过'}  {notes5[-1:]}")

    # 正向 4：优先编码器（有序守卫表达 LSB 优先级）
    ports6 = [PortDecl("in", "input", 4, 0), PortDecl("pos", "output", 2, 0)]
    text6 = ("The module should implement a priority encoder. For example, a 8-bit "
             "priority encoder given the input 8'b10010000 would output 3'd4, because "
             "bit[4] is first bit that is high. Build a 4-bit priority encoder. For "
             "this problem, if none of the input bits are high, output zero.")
    (c6, notes6), _ = run(ports6, text6)
    ok6 = c6 is not None and [c.guard for c in c6.signals["pos"].commands][:2] == \
        ["(in[0] == 1)", "(in[1] == 1)"] and \
        c6.signals["pos"].commands[-1].action == "pos = 2'd0"
    if not ok6:
        failures += 1
    print(f"  优先编码器有序守卫        {'通过' if ok6 else '未通过'}  {notes6[-1:]}")

    # 正向 5：导线连接表
    ports7 = [PortDecl("a", "input", 1, 0), PortDecl("b", "input", 1, 0),
              PortDecl("c", "input", 1, 0),
              PortDecl("w", "output", 1, 0), PortDecl("x", "output", 1, 0)]
    text7 = "The module should behave like wires that makes these connections: a -> w b -> x"
    (c7, notes7), _ = run(ports7, text7)
    ok7 = c7 is not None and c7.signals["w"].commands[0].action == "w = a" and \
        c7.signals["x"].commands[0].action == "x = b"
    if not ok7:
        failures += 1
    print(f"  导线连接表直译            {'通过' if ok7 else '未通过'}  {notes7[-1:]}")

    print(f"  prose 直译自测失败项 = {failures}")
    return failures


def check_rtl_static() -> int:
    """移植的静态检查：好产物零 issue，注入的典型错误必须被对应类别抓到。"""

    from agent.rtl_checks import check_candidate

    print("\n静态检查（rtl_checks）自测")
    failures = 0
    ports = "module TopModule(input a, input b, output out);"
    prompt = "The module should implement a 2-input AND gate."

    good = ports + " assign out = a & b; endmodule"
    r = check_candidate(good, prompt, "TopModule")
    errs = [i for i in r.issues if i.severity == "error"]
    ok = not errs
    if not ok:
        failures += 1
    print(f"  合法产物零 error           {'通过' if ok else '未通过'}  {[i.code for i in errs]}")

    # 评测器模块混入
    bad1 = good + " module RefModule(); endmodule"
    r1 = check_candidate(bad1, prompt, "TopModule")
    ok1 = any(i.code == "forbidden_evaluator_module" for i in r1.issues)
    if not ok1:
        failures += 1
    print(f"  评测器模块混入被抓         {'通过' if ok1 else '未通过'}")

    # 顶层缺失
    r2 = check_candidate("module Other(); endmodule", prompt, "TopModule")
    ok2 = any(i.code == "missing_top" for i in r2.issues)
    if not ok2:
        failures += 1
    print(f"  顶层模块缺失被抓           {'通过' if ok2 else '未通过'}")

    # Markdown 围栏残留
    r3 = check_candidate("```verilog\\n" + good + "\\n```", prompt, "TopModule")
    ok3 = any(i.code == "markdown_fence" for i in r3.issues)
    if not ok3:
        failures += 1
    print(f"  Markdown 围栏残留被抓      {'通过' if ok3 else '未通过'}")

    print(f"  静态检查自测失败项 = {failures}")
    return failures


def check_always_discipline() -> int:
    """always 纪律检查：正反用例 + 三类"不应误报"的合法写法。"""

    from agent.always_checks import check_always_discipline as run

    print("\n时序纪律（always_checks）自测")
    failures = 0
    sync = [{"signal": "q", "port": "reset", "kind": "sync", "level": "high"}]
    async_ = [{"signal": "q", "port": "ar", "kind": "async", "level": "high"}]

    def check(label: str, expect: str | None, code: str, resets: list) -> None:
        nonlocal failures
        issues = [(i.severity, i.code) for i in run(code, resets)]
        codes = {c for _, c in issues}
        ok = (expect in codes) if expect else not any(
            s in ("error", "warning") for s, _ in issues
        )
        if not ok:
            failures += 1
        print(f"  {label:<30} {'通过' if ok else '未通过'}  {sorted(codes)}")

    # 正向：该抓到的
    check("时序块内阻塞赋值", "seq_blocking_assignment",
          "module TopModule(input clk, input d, output reg q);\n"
          "  always @(posedge clk) begin q = d; end\nendmodule", [])
    check("组合块内非阻塞赋值", "comb_nonblocking_assignment",
          "module TopModule(input a, output reg y);\n"
          "  always @(*) begin y <= a; end\nendmodule", [])
    check("契约 sync 而代码异步", "reset_style_mismatch",
          "module TopModule(input clk, input reset, output reg q);\n"
          "  always @(posedge clk or posedge reset) begin\n"
          "    if (reset) q <= 1'b0; else q <= 1'b1; end\nendmodule", sync)
    check("契约声明复位但代码没用", "missing_reset_handling",
          "module TopModule(input clk, input reset, output reg q);\n"
          "  always @(posedge clk) q <= 1'b1;\nendmodule", sync)

    # 反向：不该误报的
    check("SV always_comb 正常写法", None,
          "module TopModule(input [7:0] c, output reg [3:0] o);\n"
          "  always_comb begin if (c == 8'h45) o = 4'd0; else o = 4'd0; end\nendmodule", [])
    check("契约 async 且代码异步", None,
          "module TopModule(input clk, input ar, output reg q);\n"
          "  always @(posedge clk or posedge ar) begin\n"
          "    if (ar) q <= 1'b0; else q <= 1'b1; end\nendmodule", async_)
    check("契约 sync 且代码内部判断", None,
          "module TopModule(input clk, input reset, output reg q);\n"
          "  always @(posedge clk) begin if (reset) q <= 1'b0; else q <= 1'b1; end\nendmodule", sync)
    check("组合块里的比较运算", None,
          "module TopModule(input [3:0] a, input [3:0] b, output reg y);\n"
          "  always @(*) begin if (a <= b) y = 1'b1; else y = 1'b0; end\nendmodule", [])
    check("循环变量/带初值声明", None,
          "module TopModule(input clk, output reg [3:0] q);\n"
          "  always @(posedge clk) begin\n"
          "    for (int i = 0; i < 4; i = i + 1) begin q[i] <= 1'b0; end\n"
          "  end\nendmodule", [])

    print(f"  时序纪律自测失败项 = {failures}")
    return failures


def main() -> int:
    unexpected = 0
    for task_id in CASES:
        path = DATASET / f"{task_id}_prompt.txt"
        if not path.is_file():
            print(f"[跳过] 缺文件 {task_id}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        base_primary, base_basis, _ = pipeline(text)
        print(f"\n{task_id}  基准分类={base_primary} (依据 {base_basis})")
        for name, mutated in mutations(text).items():
            primary, basis, warnings = pipeline(mutated)
            changed = primary != base_primary
            allowed = name == "删语义词"
            flag = ""
            if changed and not allowed:
                flag = "  <-- 不该变！"
                unexpected += 1
            elif not changed:
                flag = "  稳定"
            else:
                flag = "  (预期变化)"
            print(f"  {name:<12} -> {primary:<14} 依据={basis:<9}{flag}")
            for w in warnings:
                print(f"      告警: {w}")

    print("\n结论：格式扰动导致分类意外变化的数量 =", unexpected)

    audit_failures = check_audit()
    derive_failures = check_derive()
    bool_failures = check_bool_expr_refusal()
    min_failures = check_boolmin()
    drill_failures = check_drill()
    tc_failures = check_truth_conditions()
    fsm_failures = check_fsm_contract()
    pd_failures = check_prose_direct()
    rtl_failures = check_rtl_static()
    discipline_failures = check_always_discipline()
    total = (
        audit_failures
        + derive_failures
        + bool_failures
        + min_failures
        + drill_failures
        + tc_failures
        + fsm_failures
        + pd_failures
        + rtl_failures
        + discipline_failures
    )
    return 0 if unexpected == 0 and total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
