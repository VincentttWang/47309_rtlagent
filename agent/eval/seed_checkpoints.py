"""给评测基准种子化 check_points（机器预填，人工核对接口）。

对全部 30 题从 ref.sv 提取机器可核对事实（复位端口/复位风格/输出宽度）；
对 root-cause 分析过的题注入诊断笔记。所有 check_points 的 reviewed 均为
false —— 人工逐题核对后才算数，本脚本只负责把起点从空白变成"待确认清单"。

ref 只在评测侧使用（读题流水线运行时仍然禁止触碰 ref）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
BENCH_PATH = AGENT_DIR / "eval" / "read_benchmark.json"
DATA = AGENT_DIR.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"

# stride3/failfix/cxfix 三轮批量回归的根因结论（只收走模型读题的题）
DIAGNOSIS: dict[str, list[str]] = {
    "Prob034_dff8": [
        "ref 无复位端口，靠 initial q = 8'h0 初始化 —— 曾失配 1/41（time 5 前期望 q=00，产物未初始化）",
        "反例 FIRST_MISMATCH: d=xx, expected q=00, actual q=xx；核对点：initial 初始化值",
    ],
    "Prob064_vector3": [
        "曾 125/126 全错：多输出拼接拆分语义丢失（四个输出赋了同一个全拼接）",
        "已由 prose_direct 拼接拆分家族修复，契约与 ref 逐位一致",
    ],
    "Prob127_lemmings1": [
        "曾 134/229：契约复位动作写错（areset -> walk_left=0，应复位到左走状态）",
        "读题提示词补复位语义规则后收敛到 9/229 —— 剩余失配看 g/b/c 逐位语义",
    ],
    "Prob133_2014_q3fsm": ["曾 380/1414：复杂 Moore FSM，模型读题整段实现，属 decompose 目标"],
    "Prob142_lemmings2": ["曾 259/441：lemmings 系列，跳墙分支与落地行为，属 decompose 目标"],
}


def ref_facts(task_id: str) -> dict:
    """从 ref.sv 提取机器可核对事实（复位端口、风格、输出位宽）。"""
    ref = (DATA / f"{task_id}_ref.sv").read_text(encoding="utf-8", errors="replace")
    facts: dict = {}
    rst = re.search(r"\b(input\s+)?(logic|wire|reg)?\s*(aresetn?|resetn?|areset|reset)\b", ref)
    if rst:
        facts["reset_port"] = rst.group(3)
        facts["reset_style"] = (
            "async" if re.search(r"posedge\s+" + re.escape(rst.group(3)), ref) else "sync-or-absent"
        )
    outs = re.findall(r"output\s+(?:logic|reg|wire)?\s*(?:\[(\d+):0\])?\s*(\w+)", ref)
    facts["outputs"] = {name: (int(hi) + 1 if hi else 1) for hi, name in outs}
    m = re.search(r"initial\b[^;]*?(\w+)\s*=\s*([^;]+);", ref, re.S)
    if m:
        facts["initial"] = f"{m.group(1)} = {m.group(2).strip()}"
    return facts


def main() -> None:
    bench = json.loads(BENCH_PATH.read_text(encoding="utf-8"))
    seeded = 0
    for item in bench["items"]:
        tid = item["task_id"]
        facts = ref_facts(tid)
        cp = item.get("check_points")
        if isinstance(cp, list):
            # 机器预填统一用 dict 形态；旧 list 形态（应为空）直接丢弃
            cp = dict.fromkeys(cp, "待人工确认") if cp else {}
        if not isinstance(cp, dict):
            cp = {}
        item["check_points"] = cp
        cp["ref_facts"] = facts
        cp["ref_facts_note"] = "机器从 ref.sv 提取，人工核对 ref_facts 后再补行为事实"
        if tid in DIAGNOSIS:
            cp["diagnosis_notes"] = DIAGNOSIS[tid]
        item["reviewed"] = False
        seeded += 1
    bench["seed_note"] = (
        "check_points 由 eval/seed_checkpoints.py 机器预填（ref_facts + 诊断笔记），"
        "全部 reviewed=false。人工核对流程见 docs/读题评测基准.md。"
    )
    BENCH_PATH.write_text(
        json.dumps(bench, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"已种子化 {seeded} 题（reviewed 均为 false），诊断笔记 {len(DIAGNOSIS)} 题")


if __name__ == "__main__":
    main()
