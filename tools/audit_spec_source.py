"""统计 build_spec 在 156 题上的来源分布与准入结果（零模型调用）。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
sys.path.insert(0, str(AGENT_DIR))
DATASET = Path(r"C:/Users/86151/AppData/Local/Temp/fpga_probe")

from understand.bridge import build_spec  # noqa: E402


def main() -> int:
    rows = []
    for path in sorted(DATASET.glob("Prob*")):
        prompt_file = path / "prompt.txt"
        if not prompt_file.exists():
            continue
        prompt = prompt_file.read_text(encoding="utf-8", errors="replace")
        try:
            spec = build_spec(path.name, prompt)
            rows.append({
                "task": path.name,
                "ok": spec.ok,
                "source": spec.source,
                "verified": spec.verified,
                "commands": spec.n_commands,
                "chapters": len(spec.spec_text),
            })
        except Exception as error:
            rows.append({"task": path.name, "error": f"{type(error).__name__}: {error}"})

    counter = Counter(
        ("异常" if "error" in row else f"{row['source']}/{'verified' if row['verified'] else 'unverified'}")
        for row in rows
    )
    print(f"总题数 {len(rows)}")
    for key, count in counter.most_common():
        print(f"  {count:>3}  {key}")

    accepted = [row for row in rows if row.get("verified") and row.get("source") in {
        "table", "minimize", "truth_conditions", "fsm_contract"}]
    print(f"\n会被注入生成提示词的题（当前准入规则）: {len(accepted)}")
    print("  " + ", ".join(row["task"].split("_")[0] for row in accepted))

    prose = [row for row in rows if row.get("source") == "prose_direct"]
    print(f"\n散文直译产出契约的题: {len(prose)}（当前准入规则下不注入）")
    print("  " + ", ".join(row["task"].split("_")[0] for row in prose))

    Path(__file__).with_name("audit_spec_source.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
