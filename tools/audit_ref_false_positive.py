"""用官方参考解检验新增的通用检查是否误报。

参考解是题目给定的正确答案。如果某条检查在大量参考解上报警，
说明它不是通用规则，而是只对个别题成立。
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
sys.path.insert(0, str(AGENT_DIR))
DATASET = Path(r"C:/Users/86151/AppData/Local/Temp/fpga_probe")

from fpga_agent.rtl_checks import check_candidate  # noqa: E402

WATCH = {"literal_width_overflow", "case_coverage_gap", "reset_port_unused"}


def main() -> int:
    hits: dict[str, list[tuple[str, str]]] = defaultdict(list)
    all_codes: Counter = Counter()
    total = 0
    for path in sorted(DATASET.glob("Prob*")):
        ref = path / "ref.sv"
        prompt_file = path / "prompt.txt"
        top_file = path / "top.txt"
        if not (ref.exists() and prompt_file.exists()):
            continue
        total += 1
        prompt = prompt_file.read_text(encoding="utf-8", errors="replace")
        top = top_file.read_text(encoding="utf-8").strip() if top_file.exists() else path.name.split("_")[0].lower()
        try:
            result = check_candidate(ref.read_text(encoding="utf-8", errors="replace"), prompt, top)
        except Exception as error:
            hits["check_candidate 异常"].append((path.name, f"{type(error).__name__}: {error}"))
            continue
        for issue in result.issues:
            all_codes[issue.code] += 1
            if issue.code in WATCH:
                hits[issue.code].append((path.name, issue.message[:90]))

    print(f"参考解总数: {total}\n")
    print("新增检查在参考解上的报警：")
    for code in sorted(WATCH):
        items = hits.get(code, [])
        print(f"  {code:<24} {len(items):>3} 条")
        for task, message in items[:6]:
            print(f"      {task.split('_')[0]}  {message}")
    if hits.get("check_candidate 异常"):
        print("\n异常：")
        for task, message in hits["check_candidate 异常"][:5]:
            print(f"  {task}: {message}")

    print("\n全部 issue code 分布（参考解上应当越少越好）：")
    for code, count in all_codes.most_common(15):
        print(f"  {count:>4}  {code}")

    Path(__file__).with_name("audit_ref_false_positive.json").write_text(
        json.dumps({key: value for key, value in hits.items()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
