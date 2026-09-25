"""导出「题面原文 + 模型契约」并排对照，供人工逐条核对。

人工核对是唯一能验证「语义正确性」的手段——审计只查格式与引用，
语义比对只对有 golden 的表驱动题可用。散文题必须人看。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENT_DIR))

from understand.sentences import slice_prompt  # noqa: E402

DEFAULT_DATASET = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_RUN = AGENT_DIR / "outputs" / "contracts" / "prose_run"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导出题面与契约的人工核对对照表")
    ap.add_argument("--tasks", required=True, help="逗号分隔的 task_id")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--run-dir", type=Path, default=DEFAULT_RUN)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    blocks: list[str] = []
    for task_id in [t.strip() for t in args.tasks.split(",") if t.strip()]:
        prompt_path = args.dataset_dir / f"{task_id}_prompt.txt"
        dsl_path = args.run_dir / f"{task_id}.dsl"
        json_path = args.run_dir / f"{task_id}.json"

        blocks.append(f"\n{'=' * 90}\n## {task_id}\n{'=' * 90}\n")

        if not prompt_path.exists():
            blocks.append("(题面缺失)\n")
            continue

        raw = prompt_path.read_text(encoding="utf-8", errors="replace")
        sentences, ports = slice_prompt(raw)

        blocks.append("### 端口（解析所得）\n```")
        for p in ports:
            blocks.append(f"  {p.direction:<7} {p.name:<12} width={p.width}")
        blocks.append("```\n")

        blocks.append("### 句子索引（程序切片）\n```")
        for s in sentences:
            text = " ".join(s.text.split())
            if len(text) > 200:
                text = text[:200] + " …"
            blocks.append(f"  [S{s.id}] ({s.kind}) {text}")
        blocks.append("```\n")

        blocks.append("### 题面原文（未加工，含端口 bullet 与表格）\n```text")
        blocks.append(raw.rstrip())
        blocks.append("```\n")

        if dsl_path.exists():
            blocks.append("### 模型契约（DSL）\n```text")
            blocks.append(dsl_path.read_text(encoding="utf-8", errors="replace").strip())
            blocks.append("```\n")
        else:
            blocks.append("### 模型契约：**(缺失)**\n")

        if json_path.exists():
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            blocks.append("### 审计记录\n```json")
            blocks.append(json.dumps(payload.get("audit", {}), ensure_ascii=False, indent=1))
            blocks.append("```\n")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(blocks), encoding="utf-8")
    print(f"[导出] {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
