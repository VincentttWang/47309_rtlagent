"""两步主流程：读题 → 写 Verilog（可选：iverilog 校验 → 依据错误信息修复）。

single_solve()    对应 run.sh：走智能体，允许修复轮次。
single_baseline() 对应 run_baseline.sh：单次生成、不重试、不调用工具（赛题硬性要求）；
                  校验只用于测量，不改变其单次生成的性质。

读题只有一条路径：`understand/` 读题流水线
（预读 → 确定性推导 → 模型产契约 → 六层审计 → 渲染规格文本）→ 写码步。
读题产不出契约时，写码步直接依据题面原文实现，不再单独发一次散文读题调用。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import LLMConfig
from .extract import ensure_module_name, extract_code, looks_synthesizable, module_name_of
from .llm import LLMClient, Usage
from .prompts import (
    CONTRACT_SYSTEM,
    CONTRACT_SYSTEM_EN,
    CONTRACT_TEMPLATE,
    CONTRACT_TEMPLATE_EN,
    REPAIR_TEMPLATE,
)
from .verify import VerifyResult, verify
from .rtl_checks import check_candidate
from .always_checks import as_check_issues, check_always_discipline
from .deterministic_repair import apply_deterministic_repairs
from .knowledge import retrieve_guidance

logger = logging.getLogger(__name__)

MAX_ERROR_CHARS = 1500
# 读题步的最大重写轮次：模型产出的契约被审计打回后，带具体错误重来的次数
MAX_CONTRACT_ATTEMPTS = 3
CONTRACT_TIMEOUT_SEC = 180.0

# 读题未产出契约时给写码步的兜底规格。不写成"空规格"——明确指出缺什么，
# 写码步才会依据题面原文老实实现。失败原因留在 meta.json / contract_notes 里，
# 不塞进提示词（内部诊断对模型是噪声）。
FALLBACK_SPEC = """（本次读题未给出结构化契约）

没有可用的契约。请直接依据上面的原始题目实现，特别注意：
端口方向与位宽、复位方式与有效电平（同步/异步、高/低）、时序逻辑的时钟边沿。
"""

# 校验阶段的高低顺序，用于「修复改坏了就回滚」
_STAGE_RANK = {"none": 0, "compile": 1, "sim": 2, "synth": 3, "pass": 4}


def _rank(verify_dict: dict) -> int:
    return _STAGE_RANK.get(verify_dict.get("stage", "none"), 0)


@dataclass
class Problem:
    """一道题。数据来自 VerilogEval v2 的 spec-to-rtl。"""

    name: str
    prompt: str
    ref_path: Path | None = None
    test_path: Path | None = None

    @classmethod
    def from_dataset(cls, dataset_dir: Path, name: str) -> "Problem":
        base = dataset_dir / name
        prompt_path = base.with_name(f"{name}_prompt.txt")
        if not prompt_path.exists():
            raise FileNotFoundError(f"找不到题目文件：{prompt_path}")
        ref = base.with_name(f"{name}_ref.sv")
        test = base.with_name(f"{name}_test.sv")
        return cls(
            name=name,
            prompt=prompt_path.read_text(encoding="utf-8"),
            ref_path=ref if ref.exists() else None,
            test_path=test if test.exists() else None,
        )

    @classmethod
    def from_task_dir(cls, task_dir: Path, name: str = "") -> "Problem":
        prompt_path = task_dir / "prompt.txt"
        if not prompt_path.exists():
            raise FileNotFoundError(f"找不到题目文件：{prompt_path}")
        ref = task_dir / "ref.sv"
        test = task_dir / "tb.sv"
        if not test.exists():
            test = task_dir / "test.sv"
        return cls(
            name=name or task_dir.name,
            prompt=prompt_path.read_text(encoding="utf-8"),
            ref_path=ref if ref.exists() else None,
            test_path=test if test.exists() else None,
        )


@dataclass
class SolveResult:
    """单题求解结果，落盘为 meta.json。"""

    problem: str
    model: str
    mode: str  # "agent" | "baseline"
    spec_lang: str = "zh"  # 写码提示词语言：zh | en
    # 读题溯源字段
    contract_source: str = ""        # table | minimize | model（读题流水线）
    contract_verified: bool = False  # 是否通过自证（化简形式与原表逐组合一致）
    spec_fallback: bool = False      # 读题未产出契约 → 写码步只依据题面原文
    contract_notes: list[str] = field(default_factory=list)
    code_path: str = ""
    spec_path: str = ""
    module_name: str = ""
    original_module_name: str = ""
    synthesizable_hint: bool = False
    total_elapsed_sec: float = 0.0
    total_tokens: int = 0
    repair_rounds: int = 0
    verify: dict[str, Any] = field(default_factory=dict)
    # 静态检查（零 token，写码后 / 校验前）：error 级问题会拼进修复提示
    static_issues: list[dict] = field(default_factory=list)
    deterministic_fixes: list[str] = field(default_factory=list)
    # 读题契约里声明的复位（{signal, port, kind, level}）：产物复位风格的比对依据
    contract_resets: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _step_record(name: str, usage: Usage, reasoning: str = "") -> dict:
    """单步记录。reasoning 非空时一并写入（思考链，供人工观察 agent 效果）。"""
    rec = {"step": name, **usage.as_dict()}
    if reasoning:
        rec["reasoning"] = reasoning
    return rec


def _dump_thinking(out_dir: Path, step: str, reasoning: str) -> None:
    """把某步的思考链单独落盘到 out_dir/thinking/<step>.md，方便人工逐段查看。"""
    if not reasoning:
        return
    tdir = out_dir / "thinking"
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / f"{step}.md").write_text(reasoning, encoding="utf-8")


def _write_thinking_md(out_dir: Path, steps: list[dict]) -> None:
    """把所有带思考链的步骤聚合为 out_dir/thinking.md，供人工一次性阅读。"""
    blocks = [
        f"## {s['step']}\n\n{s['reasoning']}" for s in steps if s.get("reasoning")
    ]
    if blocks:
        (out_dir / "thinking.md").write_text("\n\n---\n\n".join(blocks), encoding="utf-8")


def _write_trace_jsonl(out_dir: Path, result: SolveResult) -> None:
    """输出赛事方要求的 trace.jsonl 评测记录。"""
    lines = []
    for s in result.steps:
        lines.append(json.dumps({
            "ts": round(time.time(), 3),
            "tool": s.get("step", "llm"),
            "tokens_in": s.get("prompt_tokens", 0),
            "tokens_out": s.get("completion_tokens", 0),
        }, ensure_ascii=False))
    if result.contract_source:
        lines.append(json.dumps({
            "ts": round(time.time(), 3),
            "tool": "contract",
            "source": result.contract_source,
            "verified": result.contract_verified,
        }, ensure_ascii=False))
    if result.verify:
        lines.append(json.dumps({
            "ts": round(time.time(), 3),
            "tool": "verify",
            "stage": result.verify.get("stage", ""),
            "excerpt": (result.verify.get("log", "") or "")[:1000],
        }, ensure_ascii=False))
    (out_dir / "trace.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _maybe_verify(
    problem: Problem, code_path: Path, backend: str = "iverilog",
    vivado_bin_dir: str = "",
) -> VerifyResult:
    """有官方测试台时才做本地校验。"""
    if not (problem.test_path and problem.ref_path):
        result = VerifyResult()
        result.log = "缺少 _test.sv / _ref.sv，跳过校验"
        return result
    return verify(
        problem.test_path, problem.ref_path, code_path,
        backend=backend, vivado_bin_dir=vivado_bin_dir or None,
        prompt=problem.prompt,
    )


def _condense(log: str) -> str:
    """把冗长的编译/仿真日志压成能给模型看的错误摘要。"""
    log = log.strip()
    if len(log) <= MAX_ERROR_CHARS:
        return log
    return "...(已截断)...\n" + log[-MAX_ERROR_CHARS:]


def _error_hint(v: VerifyResult) -> str:
    # 首个失配反例：具体的输入/期望/实际值比汇总数字可操作得多
    cx = [
        line.strip() for line in (v.log or "").splitlines()
        if "FIRST_MISMATCH" in line
    ]
    if not v.compiled:
        return "代码未能通过编译（iverilog -g2012），错误如下：\n" + _condense(v.log)
    if not v.simulated:
        return "代码可以编译，但仿真未能正常结束，日志如下：\n" + _condense(v.log)
    hint = (
        f"代码可以编译并仿真，但输出与参考实现不一致："
        f"{v.mismatches}/{v.samples} 个采样点不匹配。\n"
        "请重新审视功能描述，逐条对齐行为（尤其是复位值、边界条件、位宽）。"
    )
    if cx:
        hint += "\n首个失配时刻的具体反例（务必据此定位差异）：\n" + "\n".join(cx)
    return hint


def _write_code(code_path: Path, raw: str) -> tuple[str, str]:
    """提取 → 修正模块名 → 落盘，返回 (代码, 原始模块名)。"""
    code, original = ensure_module_name(extract_code(raw))
    code_path.write_text(code, encoding="utf-8")
    return code, original


def _code_templates(spec_lang: str) -> tuple[str, str]:
    """按语言选择写码模板。返回 (code_sys, code_tpl)。

    读题的提示词不在这里——它在 `understand/`（规则优先，出不来才走模型产契约）。
    本函数只管「拿到契约渲染出的规格文本之后怎么写代码」这一件事。
    """
    if spec_lang == "en":
        return CONTRACT_SYSTEM_EN, CONTRACT_TEMPLATE_EN
    return CONTRACT_SYSTEM, CONTRACT_TEMPLATE


def _contract_resets(bridge) -> list[dict]:
    """从读题结果里抽契约声明的复位（供产物复位风格比对）。

    只取"有端口名且给了 sync/async"的声明：这类声明才有可机检的约束力。
    """

    contract = getattr(getattr(bridge, "context", None), "contract", None)
    if contract is None:
        return []
    out: list[dict] = []
    for name, signal in (getattr(contract, "signals", {}) or {}).items():
        port = (getattr(signal, "reset", "") or "").strip()
        kind = (getattr(signal, "reset_kind", "") or "").strip()
        if not port or port.lower() == "none" or kind.lower() not in ("sync", "async"):
            continue
        out.append({
            "signal": name,
            "port": port,
            "kind": kind,
            "level": getattr(signal, "reset_level", "") or "",
        })
    return out


def _read_spec(
    problem: Problem,
    out_dir: Path,
    result: SolveResult,
    client: LLMClient,
) -> str:
    """读题：走 `understand/` 读题流水线，返回可直接喂给写码步的规格文本。

    流水线是「预读 → 确定性推导 → 模型产契约 → 六层审计 → 渲染」。
    规则能确定的题零 token 出契约，出不来才花模型调用；两条来源产出的是同一种
    契约，走同一套审计。

    产物（contract.json / contract.dsl / contract_spec.md / contract_report.json）
    写进该题的 run 目录，不往 `outputs/` 顶层新增目录，
    这样跑分聚合工具（report / attrition）不会把读题产物误当成跑分结果。

    契约产不出时返回兜底规格，写码步据此直接依据题面原文实现：
    读题失败说明连模型都产不出合格契约，再单独发一次读题调用只是多花一次
    调用与一段时间，不会让契约变得可用。
    """

    # 局部导入：不影响基线路径的启动开销
    from understand.bridge import ChatAdapter, build_spec

    bridge = build_spec(
        problem.name,
        problem.prompt,
        client=ChatAdapter(client),
        model=getattr(getattr(client, "cfg", None), "model", "") or "",
        max_attempts=MAX_CONTRACT_ATTEMPTS,
        timeout_seconds=CONTRACT_TIMEOUT_SEC,
    )
    result.contract_source = bridge.source
    result.contract_verified = bridge.verified
    result.contract_notes = list(bridge.notes)
    result.contract_resets = _contract_resets(bridge)
    bridge.dump(out_dir)

    if not bridge.ok:
        result.spec_fallback = True
        reason = bridge.notes[-1] if bridge.notes else "原因未知"
        logger.warning("[%s] 读题未产出契约，写码步只依据题面原文：%s", problem.name, reason)
        (out_dir / "spec.md").write_text(FALLBACK_SPEC, encoding="utf-8")
        result.spec_path = str(out_dir / "spec.md")
        result.steps.append(
            {
                "step": "read",
                "source": "fallback",
                "read_strategy": bridge.artifacts.get("read_strategy", "direct"),
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "elapsed_sec": bridge.elapsed_seconds,
            }
        )
        return FALLBACK_SPEC

    (out_dir / "spec.md").write_text(bridge.spec_text, encoding="utf-8")
    result.spec_path = str(out_dir / "spec.md")
    # 步骤记录保持与 Usage.as_dict() 同形，否则汇总时的 token 统计会漏掉这一步。
    # 模型读题的 token 必须计入——它是真实消耗。
    usage = bridge.usage
    result.steps.append(
        {
            "step": "read",
            "source": bridge.source,
            "read_strategy": bridge.artifacts.get("read_strategy", "direct"),
            "n_commands": bridge.n_commands,
            "verified": bridge.verified,
            "model_attempts": bridge.n_attempts,
            "drill": bridge.drill,
            "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
            "total_tokens": int(usage.get("total_tokens", 0) or 0),
            "elapsed_sec": bridge.elapsed_seconds,
        }
    )
    if bridge.source != "model":
        logger.info(
            "[%s] 契约由规则产出（源=%s，%d 条守卫，自证=%s，%.2fs，0 token）",
            problem.name, bridge.source, bridge.n_commands, bridge.verified,
            bridge.elapsed_seconds,
        )
    else:
        logger.info(
            "[%s] 契约由模型产出（%d 轮，%d 条守卫，%.2fs，%d token）",
            problem.name, bridge.n_attempts, bridge.n_commands,
            bridge.elapsed_seconds, int(usage.get("total_tokens", 0) or 0),
        )
    return bridge.spec_text


def single_solve(
    problem: Problem,
    client: LLMClient,
    out_dir: Path,
    *,
    max_repair_rounds: int = 0,
    do_verify: bool = False,
    budget_sec: float = 600.0,
    spec_lang: str = "zh",
    verify_backend: str = "iverilog",
    vivado_bin_dir: str = "",
) -> SolveResult:
    """两步 agent：读题（→ 契约）→ 写代码 →（可选）校验与修复。

    budget_sec 为单题墙钟预算，超出后不再进入新的修复轮次（对应评分项「墙钟效率」）。
    spec_lang: zh = 写码提示词用中文；en = 用英文。
    """
    started = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)

    result = SolveResult(problem=problem.name, model=client.cfg.model, mode="agent")
    result.spec_lang = spec_lang

    code_sys, code_tpl = _code_templates(spec_lang)

    # ---------------- Step 1：读题（understand/ 读题流水线） ---------------- #
    # 规则能确定的零 token 出契约，出不来才花模型调用；两条来源都过同一套六层审计。
    # 产不出契约时返回兜底规格，写码步据此依据题面原文实现。
    code_spec = _read_spec(problem, out_dir, result, client)

    # ---------------- Step 2：写代码 ---------------- #
    code_resp = client.chat(code_sys, code_tpl.format(problem=problem.prompt, spec=code_spec), tag="code")
    result.steps.append(_step_record("code", code_resp.usage, code_resp.reasoning))
    _dump_thinking(out_dir, "code", code_resp.reasoning)

    code_path = out_dir / "top_module.sv"
    code, original = _write_code(code_path, code_resp.text)
    result.code_path = str(code_path)
    result.module_name = module_name_of(code)
    result.original_module_name = original
    result.synthesizable_hint = looks_synthesizable(code)

    # ---------------- Step 2b：确定性静态检查（零 token） ---------------- #
    # 多驱动冲突 / 端口契约不符 / 评测器模块混入等，不必等编译失败才发现。
    static = check_candidate(code, problem.prompt, "TopModule")
    # 时序纪律（含"产物复位风格 vs 契约"）：契约审计管不到产物，这一层补上
    issues_all = list(static.issues) + as_check_issues(
        check_always_discipline(code, result.contract_resets)
    )
    result.static_issues = [
        {"severity": i.severity, "code": i.code, "message": i.message} for i in issues_all
    ]
    static_errors = [i for i in issues_all if i.severity == "error"]

    # 静态 error 先走确定性修复（零 token）：诊断驱动的窄变换，
    # 修完重跑静态检查，error 清零才采用，否则保留原代码。
    if static_errors:
        fixed = apply_deterministic_repairs(
            code,
            failure={"diagnostics": [i.message for i in static.issues]},
            static_issues=[],
        )
        if fixed.changed:
            recheck = check_candidate(fixed.source, problem.prompt, "TopModule")
            recheck_all = list(recheck.issues) + as_check_issues(
                check_always_discipline(fixed.source, result.contract_resets)
            )
            if not [i for i in recheck_all if i.severity == "error"]:
                code = fixed.source
                code_path.write_text(code, encoding="utf-8")
                result.deterministic_fixes = list(fixed.transformations)
                static = recheck
                static_errors = [i for i in recheck_all if i.severity == "error"]
                result.static_issues = [
                    {"severity": i.severity, "code": i.code, "message": i.message}
                    for i in recheck_all
                ]
                result.module_name = module_name_of(code)
                logger.info(
                    "[%s] 确定性修复 %d 处：%s", problem.name,
                    len(fixed.transformations), "; ".join(fixed.transformations),
                )

    # ---------------- Step 3：校验 + 修复（可选） ---------------- #
    if do_verify:
        result.verify = _maybe_verify(problem, code_path, backend=verify_backend, vivado_bin_dir=vivado_bin_dir).as_dict()

    # 记录当前最佳版本，避免修复轮次把已经能编译的代码改坏
    best = {
        "rank": _rank(result.verify),
        "code": code,
        "verify": dict(result.verify),
        "module": result.module_name,
        "original": result.original_module_name,
    }

    round_idx = 0
    while do_verify and round_idx < max_repair_rounds and best["rank"] < _STAGE_RANK["pass"]:
        if time.perf_counter() - started > budget_sec:
            logger.warning("[%s] 已达单题时间预算 %.0fs，停止修复", problem.name, budget_sec)
            break

        round_idx += 1
        hint = _error_hint(VerifyResult(**best["verify"]))
        kb_guidance = retrieve_guidance(
            best["verify"].get("log", "").splitlines(),
            category=str(best["verify"].get("stage", "")),
        )
        if kb_guidance:
            hint += "\n知识库命中（已知错误模式与修法）：\n" + "\n".join(
                f"- {g}" for g in kb_guidance
            )
        if static_errors:
            static_hint = "\n".join(
                f"- [静态检查-{i.code}] {i.message}" for i in static_errors
            )
            hint = (
                "静态检查发现以下结构问题（先于编译错误修复）：\n"
                + static_hint + "\n\n" + hint
            )
        logger.info("[%s] 第 %d 轮修复：%s", problem.name, round_idx, hint.splitlines()[0])

        repair_resp = client.chat(
            code_sys,
            REPAIR_TEMPLATE.format(problem=problem.prompt, code=best["code"], error=hint),
            tag=f"repair{round_idx}",
        )
        result.steps.append(_step_record(f"repair{round_idx}", repair_resp.usage, repair_resp.reasoning))
        _dump_thinking(out_dir, f"repair{round_idx}", repair_resp.reasoning)

        new_code = extract_code(repair_resp.text)
        if not new_code.strip() or "module" not in new_code:
            logger.warning("[%s] 修复轮次未产出有效代码，保留上一版", problem.name)
            break

        new_code, original = ensure_module_name(new_code)
        code_path.write_text(new_code, encoding="utf-8")
        new_verify = _maybe_verify(problem, code_path, backend=verify_backend, vivado_bin_dir=vivado_bin_dir).as_dict()

        if _rank(new_verify) >= best["rank"]:
            best = {
                "rank": _rank(new_verify),
                "code": new_code,
                "verify": new_verify,
                "module": module_name_of(new_code),
                "original": original,
            }
        else:
            logger.info("[%s] 第 %d 轮修复后校验等级下降，回滚", problem.name, round_idx)

    result.repair_rounds = round_idx
    if do_verify:
        # 最终以最佳版本落盘
        code_path.write_text(best["code"], encoding="utf-8")
        result.code_path = str(code_path)
        result.module_name = best["module"]
        result.original_module_name = best["original"]
        result.synthesizable_hint = looks_synthesizable(best["code"])
        result.verify = best["verify"]

    result.total_elapsed_sec = round(time.perf_counter() - started, 3)
    result.total_tokens = sum(s.get("total_tokens", 0) for s in result.steps)

    # 产出官方契约所需的 solution.v 与 trace.jsonl
    final_code = best["code"] if do_verify else code
    (out_dir / "solution.v").write_text(final_code, encoding="utf-8")

    (out_dir / "meta.json").write_text(
        json.dumps(result.as_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _write_thinking_md(out_dir, result.steps)
    _write_trace_jsonl(out_dir, result)
    logger.info(
        "[%s] 完成 用时=%.2fs 阶段=%s",
        problem.name,
        result.total_elapsed_sec,
        result.verify.get("stage", "未校验"),
    )
    return result


def single_baseline(
    problem: Problem,
    client: LLMClient,
    out_dir: Path,
    *,
    do_verify: bool = False,
    verify_backend: str = "iverilog",
    vivado_bin_dir: str = "",
) -> SolveResult:
    """基线：绕过智能体与技能包，提示词仅含题目本身，单次生成、不重试。"""
    from .prompts import BASELINE_SYSTEM, BASELINE_TEMPLATE  # 局部导入，保持基线路径独立

    started = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    result = SolveResult(problem=problem.name, model=client.cfg.model, mode="baseline")

    resp = client.chat(BASELINE_SYSTEM, BASELINE_TEMPLATE.format(problem=problem.prompt), tag="code")
    result.steps.append(_step_record("baseline", resp.usage, resp.reasoning))
    _dump_thinking(out_dir, "baseline", resp.reasoning)

    code_path = out_dir / "top_module.sv"
    code, original = _write_code(code_path, resp.text)
    result.code_path = str(code_path)
    result.module_name = module_name_of(code)
    result.original_module_name = original
    result.synthesizable_hint = looks_synthesizable(code)

    # 产出官方契约所需的 solution.v
    (out_dir / "solution.v").write_text(code, encoding="utf-8")

    if do_verify:
        result.verify = _maybe_verify(problem, code_path, backend=verify_backend, vivado_bin_dir=vivado_bin_dir).as_dict()

    result.total_elapsed_sec = round(time.perf_counter() - started, 3)
    result.total_tokens = sum(s.get("total_tokens", 0) for s in result.steps)

    (out_dir / "meta.json").write_text(
        json.dumps(result.as_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _write_thinking_md(out_dir, result.steps)
    _write_trace_jsonl(out_dir, result)
    return result
