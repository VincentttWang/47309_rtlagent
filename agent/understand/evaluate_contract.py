"""契约比对：候选契约 vs golden 契约（表驱动产物）。

比的是**结构指标**，不是语义等价：
    - 信号覆盖：golden 里的每个信号，候选有没有
    - 守卫召回：golden 的守卫，候选是否给出（归一化字符串比对）
    - 守卫数量比：候选 / golden，用来发现"漏了一大半"或"多出一堆"
    - 引用有效性：候选的 [S..] 是否都指向真实句号
    - 审计通过：候选能否过五层审计

为什么不做语义等价：同一个行为可以写成 `{a,b} == 2'b01` 或 `a==0 && b==1`，
字符串不同但等价。判定语义等价需要真值表求值器，那是另一个工程。
所以这里只给结构指标，语义正确性最终靠下游 pass@1 验证。

用法（在 agent/ 目录下）：
    python -m understand.evaluate_contract --stub
    python -m understand.evaluate_contract --candidate-dir outputs/contracts/model_run
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from understand.contract import Contract, Command, SignalContract, audit, render_dsl
from understand.extract import StubClient, extract_contract, spec_audit_context
from understand.sentences import slice_prompt
from understand.simcompare import semantic_diff


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_GOLDEN = REPO_ROOT / "agent" / "outputs" / "contracts" / "golden_table"
DEFAULT_OUT = REPO_ROOT / "agent" / "outputs" / "contracts" / "evaluation.json"


def _normalize(guard: str) -> str:
    return re.sub(r"\s+", "", guard).lower().replace("_", "")


def load_contract(path: Path) -> Contract:
    payload = json.loads(path.read_text(encoding="utf-8"))
    contract = Contract(task_id=payload.get("task_id", path.stem))
    for name, data in payload.get("signals", {}).items():
        signal = SignalContract(
            name=name,
            style=data.get("style", "combinational"),
            clock=data.get("clock", "none"),
            clock_edge=data.get("clock_edge", ""),
            reset=data.get("reset", "none"),
            reset_kind=data.get("reset_kind", "none"),
            reset_level=data.get("reset_level", "none"),
        )
        for item in data.get("commands", []):
            signal.commands.append(
                Command(
                    guard=item.get("guard", ""),
                    action=item.get("action", ""),
                    evidence=list(item.get("evidence", [])),
                )
            )
        contract.signals[name] = signal
    return contract


def compare(
    candidate: Contract, golden: Contract, n_sentences: int, issues: list[dict], ports: list
) -> dict:
    golden_signals = set(golden.signals)
    candidate_signals = set(candidate.signals)

    golden_guards = {
        (name, _normalize(cmd.guard))
        for name, signal in golden.signals.items()
        for cmd in signal.commands
    }
    candidate_guards = {
        (name, _normalize(cmd.guard))
        for name, signal in candidate.signals.items()
        for cmd in signal.commands
    }
    matched = golden_guards & candidate_guards

    bad_citations = 0
    for signal in candidate.signals.values():
        for cmd in signal.commands:
            if not cmd.evidence or any(not 0 <= sid < n_sentences for sid in cmd.evidence):
                bad_citations += 1

    # 语义比对：真值表求值，能识别 {b,c,a}==3'b001 与 b==0&&c==0&&a==1 等价
    diffs = semantic_diff(golden, candidate, ports)
    decidable = [d for d in diffs if not d.undecidable]
    semantic_recall = (
        sum(d.ratio for d in decidable) / len(decidable) if decidable else None
    )

    return {
        "semantic_recall": round(semantic_recall, 4) if semantic_recall is not None else None,
        "semantic_signals": [d.__dict__ for d in diffs],
        "golden_signals": sorted(golden_signals),
        "candidate_signals": sorted(candidate_signals),
        "missing_signals": sorted(golden_signals - candidate_signals),
        "extra_signals": sorted(candidate_signals - golden_signals),
        "golden_guards": len(golden_guards),
        "candidate_guards": len(candidate_guards),
        "matched_guards": len(matched),
        "guard_recall": round(len(matched) / len(golden_guards), 4) if golden_guards else None,
        "bad_citations": bad_citations,
        "audit_errors": sum(1 for i in issues if i["severity"] == "error"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="契约比对（结构指标）")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--golden-dir", type=Path, default=DEFAULT_GOLDEN)
    ap.add_argument("--candidate-dir", type=Path, help="模型产出的契约目录")
    ap.add_argument("--stub", action="store_true", help="用 golden 当桩答案，验证链路连通")
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    golden_files = sorted(args.golden_dir.glob("*.json"))
    if not golden_files:
        print(f"未找到 golden 契约：{args.golden_dir}")
        return 1

    records: list[dict] = []
    for path in golden_files:
        golden = load_contract(path)
        task_id = golden.task_id
        prompt_path = args.dataset_dir / f"{task_id}_prompt.txt"
        if not prompt_path.is_file():
            continue
        text = prompt_path.read_text(encoding="utf-8", errors="replace")
        sentences, ports = slice_prompt(text)

        if args.stub:
            golden_dsl = render_dsl(golden)
            client = StubClient(answer_fn=lambda _messages, dsl=golden_dsl: dsl)
            result = extract_contract(
                client,
                model="stub",
                task_id=task_id,
                spec=text,
                sentences=sentences,
                ports=ports,
                max_attempts=args.max_attempts,
            )
            candidate = result.contract
            attempts = result.attempts
        else:
            if not args.candidate_dir:
                ap.error("需要 --candidate-dir 或 --stub")
            candidate_path = args.candidate_dir / f"{task_id}.json"
            if not candidate_path.is_file():
                records.append({"task_id": task_id, "status": "missing_candidate"})
                continue
            candidate = load_contract(candidate_path)
            attempts = 1

        issues = audit(
            candidate,
            ports=ports,
            n_sentences=len(sentences),
            sentences=sentences,
            **spec_audit_context(text),
        )
        metrics = compare(candidate, golden, len(sentences), issues, ports)
        metrics.update({"task_id": task_id, "status": "ok", "attempts": attempts})
        records.append(metrics)

    scored = [r for r in records if r.get("status") == "ok"]
    full_match = sum(1 for r in scored if r["missing_signals"] == [] and r["guard_recall"] == 1.0)
    signal_ok = sum(1 for r in scored if not r["missing_signals"])
    recall = (
        sum(r["guard_recall"] or 0 for r in scored) / len(scored) if scored else 0.0
    )
    audit_clean = sum(1 for r in scored if r["audit_errors"] == 0)

    report = {
        "n_tasks": len(scored),
        "full_match": full_match,
        "signal_coverage_ok": signal_ok,
        "mean_guard_recall": round(recall, 4),
        "audit_clean": audit_clean,
        "records": records,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    mode = "stub（以 golden 为答案，验证链路连通）" if args.stub else f"真实候选 {args.candidate_dir}"
    print(f"[契约比对] {mode}")
    print(f"  参与比对 {len(scored)} 题")
    print(f"  信号全覆盖 {signal_ok}/{len(scored)}")
    print(f"  守卫完全匹配 {full_match}/{len(scored)}")
    print(f"  平均守卫召回（字符串比对）{recall * 100:.1f}%")
    semantic_values = [r["semantic_recall"] for r in scored if r.get("semantic_recall") is not None]
    semantic_mean = sum(semantic_values) / len(semantic_values) if semantic_values else 0.0
    perfect = sum(1 for v in semantic_values if v >= 0.999)
    print(f"  平均语义召回（真值表求值）{semantic_mean * 100:.1f}%")
    print(f"  语义完全一致 {perfect}/{len(semantic_values)} 题")
    print(f"  审计无错误 {audit_clean}/{len(scored)}")
    for record in scored:
        ratio = record.get("semantic_recall")
        if ratio is None or ratio < 0.999:
            print(
                f"    ! {record['task_id']:<28} 语义 {((ratio or 0) * 100):.0f}% "
                f"缺信号{record['missing_signals']}"
            )
    print(f"  报告 → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
