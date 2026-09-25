"""用最新审计规则回扫已产出的契约，统计各层命中情况。

用途：新增审计规则后，确认「能抓到人工发现的错」且「不误伤 golden 契约」。
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENT_DIR))

from understand.contract import audit  # noqa: E402
from understand.derive import (  # noqa: E402
    extract_spec_pattern,
    fsm_structure,
    moore_output_issues,
    pattern_window_issues,
)
from understand.evaluate_contract import load_contract  # noqa: E402
from understand.extract import spec_audit_context  # noqa: E402
from understand.sentences import slice_prompt  # noqa: E402
from understand.tables import parse_table  # noqa: E402

DEFAULT_DATASET = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用最新审计规则回扫契约目录")
    ap.add_argument("--dirs", required=True, help="逗号分隔的契约目录")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--errors-only", action="store_true", help="只列出有 error 的题")
    args = ap.parse_args(argv)

    layers: Counter = Counter()
    total = clean = 0
    for dirname in [d.strip() for d in args.dirs.split(",") if d.strip()]:
        directory = Path(dirname)
        for path in sorted(directory.glob("*.json")):
            if path.name.startswith("_"):
                continue
            task_id = path.stem
            prompt_path = args.dataset_dir / f"{task_id}_prompt.txt"
            if not prompt_path.is_file():
                continue
            text = prompt_path.read_text(encoding="utf-8", errors="replace")
            sentences, ports = slice_prompt(text)
            contract = load_contract(path)
            inputs = [p.name for p in ports if p.direction == "input"]
            outputs = [p.name for p in ports if p.direction == "output"]
            tables = [
                parse_table(s.text, inputs, outputs) for s in sentences if s.kind == "table"
            ]
            issues = audit(
                contract,
                ports=ports,
                n_sentences=len(sentences),
                sentences=sentences,
                **spec_audit_context(text),
            )
            # 工具链里的两个语义校验器也要一起回扫，否则它们的误报无人发现
            issues = issues + moore_output_issues(fsm_structure(tables, ports), contract, ports)
            if extract_spec_pattern(text):
                issues = issues + pattern_window_issues(text, contract, ports)
            errors = [i for i in issues if i["severity"] == "error"]
            warnings = [i for i in issues if i["severity"] == "warning"]
            total += 1
            if not errors:
                clean += 1
            for issue in errors:
                layers[issue["layer"]] += 1
            if errors or not args.errors_only:
                print(f"{path.parent.name}/{task_id:<28} E{len(errors)} W{len(warnings)}")
                for issue in errors:
                    print(f"    E[{issue['layer']}] {issue['message'][:110]}")
                for issue in warnings:
                    print(f"    W[{issue['layer']}] {issue['message'][:110]}")

    print(f"\n共 {total} 份契约，无 error {clean} 份")
    print("error 按层分布:", dict(layers.most_common()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
