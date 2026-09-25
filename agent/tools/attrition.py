"""失败归因工具：用 thinking 判断 agent 的提升空间在哪（理解层 vs 表达层）。

读某 tag 下各题 meta.json 的步骤思考链（reasoning），对未通过（verify.stage != pass）
的题做启发式分类：

  理解层  —— thinking 本身就误解题意 / 逻辑错乱 / 不确定。工具（DSL、lint、修复循环）
            救不了，需更大模型或更好的 spec 提示词。
  表达层  —— thinking 推理正确，但代码写出 wire/reg、位序、端口、边界等细节错。
            DSL 规范化 / 写码步 RTL lint / 修复循环可救，无需换模型。

本脚本**纯本地、不发起任何网络请求**，只分析已落盘的 meta.json 与 thinking/。
归因采用透明的关键词启发式 + 摘录，便于人工复核；不替你下最终结论。

用法：
  python tools/attrition.py --tag 8b-dsl-zh
  python tools/attrition.py --tag 8b-dsl-en --out outputs/attrition_8b-dsl-en.json
  python tools/attrition.py --dir outputs/8b-dsl-zh
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# ---------- 启发式标记 ----------
# 表达层（代码侧细节错，常出现在编译错误里）
_EXPR_ERR = [
    r"wire", r"reg\b", r"\bport", r"bit\s?width", r"bitwidth", r"declaration",
    r"undeclared", r"undefined", r"net type", r"multiple driver", r"syntax error",
    r"expecting", r"near \"", r"unknown type", r"range", r"assignment",
]
# 理解层（thinking 自身暴露的困惑 / 不确定 / 误解）
_COMP_MARK = [
    r"not sure", r"unsure", r"i'?m confused", r"confusing", r"don'?t understand",
    r"unclear", r"maybe i", r"perhaps", r"i guess", r"not certain", r"hard to tell",
    r"ambiguous",
]
# 自纠（thinking 里模型自己发现并纠正——好信号，通常表达层可救）
_SELF_CORRECT = [
    r"actually", r"wait,", r"correction", r"on second thought", r"let me reconsider",
    r"i should (instead|use|rather)", r"rethinking", r"i was wrong", r"instead of",
]

_EXPR_RE = [re.compile(p, re.I) for p in _EXPR_ERR]
_COMP_RE = [re.compile(p, re.I) for p in _COMP_MARK]
_SELF_RE = [re.compile(p, re.I) for p in _SELF_CORRECT]


def _hits(patterns: list[re.Pattern], text: str) -> list[str]:
    return [p.pattern for p in patterns if p.search(text or "")]


def _excerpt(text: str, n: int = 600) -> str:
    text = (text or "").strip()
    if len(text) <= n:
        return text
    return text[: n // 2] + "\n…(已截断)…\n" + text[-n // 2 :]


def classify(stage: str, compiled: bool, simulated: bool, mismatches: int,
             read_think: str, code_think: str, error_log: str) -> tuple[str, list[str]]:
    """返回 (layer, signals)。layer ∈ {理解层, 表达层, 逻辑/边界(疑表达层), 未知(无thinking), 混合}。"""
    signals: list[str] = []
    has_think = bool(read_think or code_think)

    if stage == "pass":
        return "通过", signals

    expr_hits = _hits(_EXPR_RE, error_log)
    comp_hits = _hits(_COMP_RE, read_think + "\n" + code_think)
    self_hits = _hits(_SELF_RE, read_think + "\n" + code_think)

    if not has_think:
        return "未知(无thinking)", ["meta.json 无 reasoning 字段（旧运行或模型未返回思考链）"]

    if not compiled:
        # 编译失败：表达层错（wire/reg/端口…）与理解层错都可导致
        if comp_hits and expr_hits:
            signals += [f"理解层信号:{comp_hits}", f"表达层信号:{expr_hits}"]
            return "混合", signals
        if comp_hits:
            signals += [f"理解层信号:{comp_hits}"]
            return "理解层", signals
        if expr_hits:
            signals += [f"表达层信号:{expr_hits}"]
            if self_hits:
                signals += [f"自纠信号:{self_hits}"]
            return "表达层", signals
        signals += ["编译失败但无明确标记（请人工看 thinking）"]
        return "未知", signals

    # 能编译但仿真不匹配：功能/边界层
    if simulated and mismatches > 0:
        if comp_hits:
            signals += [f"理解层信号:{comp_hits}"]
            return "理解层", signals
        signals += ["功能不匹配，thinking 未显困惑→疑似边界/逻辑细节(表达层)"]
        if self_hits:
            signals += [f"自纠信号:{self_hits}"]
        return "逻辑/边界(疑表达层)", signals

    signals += ["无法归类（请人工看 thinking）"]
    return "未知", signals


def analyze_tag(out_dir: Path) -> dict:
    problems = sorted(p for p in out_dir.iterdir() if p.is_dir() and (p / "meta.json").exists())
    rows = []
    for p in problems:
        meta = json.loads((p / "meta.json").read_text(encoding="utf-8"))
        v = meta.get("verify", {}) or {}
        stage = v.get("stage", "none")
        compiled = bool(v.get("compiled"))
        simulated = bool(v.get("simulated"))
        mismatches = int(v.get("mismatches", 0) or 0)
        steps = meta.get("steps", []) or []
        read_think = next((s.get("reasoning", "") for s in steps if s.get("step") == "read"), "")
        code_think = next((s.get("reasoning", "") for s in steps if s.get("step") == "code"), "")
        has_think = bool(read_think or code_think)
        layer, signals = classify(stage, compiled, simulated, mismatches, read_think, code_think, v.get("log", ""))
        rows.append({
            "problem": p.name,
            "stage": stage,
            "compiled": compiled,
            "simulated": simulated,
            "mismatches": mismatches,
            "has_thinking": has_think,
            "read_thinking_len": len(read_think or ""),
            "code_thinking_len": len(code_think or ""),
            "layer": layer,
            "signals": signals,
            "read_thinking_excerpt": _excerpt(read_think) if not compiled or mismatches else "",
            "code_thinking_excerpt": _excerpt(code_think) if not compiled or mismatches else "",
        })

    total = len(rows)
    passed = sum(1 for r in rows if r["stage"] == "pass")
    failed = [r for r in rows if r["stage"] != "pass"]
    layer_counts: dict[str, int] = {}
    for r in failed:
        layer_counts[r["layer"]] = layer_counts.get(r["layer"], 0) + 1

    summary = {
        "tag": out_dir.name,
        "total": total,
        "passed": passed,
        "failed": len(failed),
        "failed_layer_counts": layer_counts,
        "rescueable_by_tools": sum(
            c for k, c in layer_counts.items()
            if "表达层" in k or "逻辑/边界" in k or "混合" in k
        ),
        "needs_bigger_model": sum(c for k, c in layer_counts.items() if k == "理解层"),
        "no_thinking": sum(c for k, c in layer_counts.items() if "无thinking" in k),
    }
    return {"summary": summary, "problems": rows}


def _print_human(summary: dict, rows: list[dict]) -> None:
    print(f"\n=== 失败归因报告 · tag={summary['tag']} ===")
    print(f"总题数 {summary['total']} | 通过 {summary['passed']} | 失败 {summary['failed']}")
    print(f"失败分层: {summary['failed_layer_counts']}")
    print(f"→ 工具可救(表达层/边界/混合): {summary['rescueable_by_tools']}")
    print(f"→ 需更大模型/改提示(理解层): {summary['needs_bigger_model']}")
    print(f"→ 无 thinking 无法判断: {summary['no_thinking']}")
    print("-" * 70)
    for r in rows:
        if r["stage"] == "pass":
            continue
        print(f"[{r['problem']}] stage={r['stage']} layer={r['layer']}")
        for s in r["signals"]:
            print(f"    · {s}")
        if r["read_thinking_excerpt"]:
            print(f"    read thinking: {r['read_thinking_excerpt'][:200].replace(chr(10), ' ')}…")
        if r["code_thinking_excerpt"]:
            print(f"    code thinking: {r['code_thinking_excerpt'][:200].replace(chr(10), ' ')}…")


def main() -> int:
    ap = argparse.ArgumentParser(description="用 thinking 做失败归因（理解层 vs 表达层）")
    ap.add_argument("--tag", help="outputs 下的结果目录名，如 8b-dsl-zh")
    ap.add_argument("--dir", type=Path, help="直接指定结果目录（优先于 --tag）")
    ap.add_argument("--out", type=Path, help="归因报告 JSON 输出路径（默认 outputs/attrition_<tag>.json）")
    ap.add_argument("--human", action="store_true", help="同时打印可读摘要到 stdout")
    args = ap.parse_args()

    if args.dir:
        out_dir = args.dir
    elif args.tag:
        out_dir = Path(__file__).resolve().parents[1] / "outputs" / args.tag
    else:
        print("错误：需提供 --tag 或 --dir", file=sys.stderr)
        return 2
    if not out_dir.is_dir():
        print(f"错误：目录不存在 {out_dir}", file=sys.stderr)
        return 2

    rep = analyze_tag(out_dir)
    out_path = args.out or (out_dir.parent / f"attrition_{out_dir.name}.json")
    out_path.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"归因报告已写出: {out_path}")
    if args.human or True:
        _print_human(rep["summary"], rep["problems"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
