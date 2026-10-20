"""审计：规则是否只对某几道题的题面措辞成立。

对每一题读 prompt，逐个"措辞锚点"与确定性解析器单独测试，统计命中题集。
命中题数很少（1~2 题）且产出具体逻辑的规则，视为针对单题的过拟合。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"
sys.path.insert(0, str(AGENT_DIR))

DATASET = Path(r"C:/Users/86151/AppData/Local/Temp/fpga_probe")


def load_tasks() -> dict[str, str]:
    tasks = {}
    for path in sorted(DATASET.glob("Prob*")):
        prompt = path / "prompt.txt"
        if prompt.exists():
            tasks[path.name] = prompt.read_text(encoding="utf-8", errors="replace")
    return tasks


def prose_patterns() -> dict[str, re.Pattern]:
    from understand import prose_direct as pd

    return {
        "1 常量": pd._CONST,
        "2 导线拷贝": pd._WIRE,
        "3 单门": pd._GATE,
        "5 偶校验": pd._PARITY_EVEN,
        "6 人口计数": pd._POPCOUNT,
        "7 字节序反转": pd._REVERSE_BYTE,
        "7 位序反转": pd._REVERSE_BIT,
        "8 二选一": pd._MUX2,
        "9 半加器": pd._HALF_ADDER,
        "9 全加器": pd._FULL_ADDER,
        "9 N位加法器": pd._NBIT_ADDER,
        "10 符号扩展": pd._SIGN_EXT,
    }


def public_parsers(tasks: dict[str, str]) -> dict[str, list[str]]:
    from fpga_agent.public_binary_matrix import explicit_binary_matrix
    from fpga_agent.public_vector_contracts import (
        public_priority_direction,
        vector_behavior_evidence,
    )
    from fpga_agent.design_contract import extract_design_contract
    from fpga_agent.fsm_table import extract_explicit_moore_table

    hits: dict[str, list[str]] = {}

    def note(key: str, task: str) -> None:
        hits.setdefault(key, []).append(task)

    for task, prompt in tasks.items():
        contract = extract_design_contract(prompt)
        checks = {
            "二进制矩阵": lambda: explicit_binary_matrix(contract, prompt),
            "优先级方向": lambda: public_priority_direction(prompt),
            "向量行为证据": lambda: vector_behavior_evidence(prompt) or None,
            "Moore状态表": lambda: extract_explicit_moore_table(prompt, contract),
        }
        for key, fn in checks.items():
            try:
                if fn():
                    note(key, task)
            except Exception as error:  # 解析器自身失败不算命中
                note(f"{key} [异常 {type(error).__name__}]", task)
    return hits


def main() -> int:
    tasks = load_tasks()
    print(f"题目数: {len(tasks)}\n")

    print("=" * 78)
    print("A. understand/prose_direct.py 措辞锚点（单条正则单独测）")
    print("   注：按输出名直译的门组（out_and/out_or/...）不走文本匹配，未列入")
    print("=" * 78)
    rows = []
    for label, pattern in prose_patterns().items():
        # prose_direct 内部先把题面压成单行再匹配，这里必须一致。
        found = [task for task, text in tasks.items() if pattern.search(" ".join(text.split()))]
        rows.append((len(found), label, found))
    for count, label, found in sorted(rows, reverse=True):
        tag = "  <<< 仅单题" if count == 1 else ("  <<< 极窄" if count == 2 else "")
        names = ", ".join(t.split("_")[0] for t in found[:8])
        more = f" ...+{len(found) - 8}" if len(found) > 8 else ""
        print(f"  {count:>3} 题  {label:<16} {names}{more}{tag}")

    print()
    print("=" * 78)
    print("B. fpga_agent/public_*.py 解析器（实际调用）")
    print("=" * 78)
    hits = public_parsers(tasks)
    for key, found in sorted(hits.items(), key=lambda item: -len(item[1])):
        tag = "  <<< 仅单题" if len(found) == 1 else ("  <<< 极窄" if len(found) == 2 else "")
        names = ", ".join(t.split("_")[0] for t in found[:8])
        more = f" ...+{len(found) - 8}" if len(found) > 8 else ""
        print(f"  {len(found):>3} 题  {key:<24} {names}{more}{tag}")

    json.dump(
        {
            "prose": {label: found for _, label, found in rows},
            "public": hits,
        },
        Path(__file__).with_name("audit_specialization.json").open("w", encoding="utf-8"),
        ensure_ascii=False,
        indent=2,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
