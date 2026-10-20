"""补充审计：散文直译家族在 156 题上的实际采纳情况。

对每题调用 prose_direct_contract（只读题面 + 端口，不调模型），
记录是否采纳、命中的是哪个家族，用来判断某条规则是否只服务一道题。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
sys.path.insert(0, str(AGENT_DIR))
DATASET = Path(r"C:/Users/86151/AppData/Local/Temp/fpga_probe")

from understand.prose_direct import prose_direct_contract  # noqa: E402
from understand.sentences import slice_prompt  # noqa: E402


def main() -> int:
    accepted, rejected, errors = [], [], []
    for path in sorted(DATASET.glob("Prob*")):
        prompt_file = path / "prompt.txt"
        if not prompt_file.exists():
            continue
        prompt = prompt_file.read_text(encoding="utf-8", errors="replace")
        try:
            sentences, ports = slice_prompt(prompt)
            contract, notes = prose_direct_contract(path.name, prompt, ports, sentences)
        except Exception as error:
            errors.append({"task": path.name, "error": f"{type(error).__name__}: {error}"})
            continue
        if contract is None:
            rejected.append({"task": path.name, "reason": notes[-1] if notes else ""})
            continue
        accepted.append({
            "task": path.name,
            "signals": {
                name: [f"{c.guard} -> {c.action}" for c in sig.commands]
                for name, sig in contract.signals.items()
            },
            "raws": sorted({c.raw for sig in contract.signals.values() for c in sig.commands}),
        })

    print(f"采纳 {len(accepted)} 题 / 拒绝 {len(rejected)} 题 / 异常 {len(errors)} 题\n")
    for item in accepted:
        print(f"[采纳] {item['task']}")
        print(f"       依据: {', '.join(item['raws'])}")
        for name, commands in item["signals"].items():
            head = commands[:2]
            print(f"       {name}: {'; '.join(head)}{' ...' if len(commands) > 2 else ''}")
    for item in errors:
        print(f"[异常] {item['task']}: {item['error']}")

    Path(__file__).with_name("audit_prose_accept.json").write_text(
        json.dumps({"accepted": accepted, "rejected": rejected, "errors": errors},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
