"""从 `_ref.sv` 反推客观事实，作为 tag / 分类的 golden。

合规边界（重要）：
    本脚本只在离线验证时运行，产物 `golden.json` 只用于事后比对。
    运行时（`agent/understand/` 内的任何模块）不得读取 `_ref.sv`，
    也不得把 golden 内容送进模型输入。这就是它单独放在 tools/ 下的原因。

能反推出的只有三类确定事实：
    端口（名/方向/位宽）  —— 参考实现必须与题面一致，否则测试台跑不过
    逻辑风格（组合/时序） —— 同上
    复位类型（同步/异步） —— 从 always 敏感性表判断
反推不出的（不要用它验证）：
    描述形式、实现约束、易错点、阅读负担 —— 这些是题面属性，参考实现里没有。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_OUT = REPO_ROOT / "agent" / "outputs" / "golden" / "golden.json"

MODULE_DECL = re.compile(
    r"\bmodule\s+(?P<name>\w+)\s*(?:#\s*\([^;]*?\))?\s*(?P<header>\([^;]*?\))?\s*;",
    re.DOTALL,
)
PORT_DECL = re.compile(r"\b(?P<dir>input|output|inout)\b(?P<rest>[^;,)]*)", re.IGNORECASE)
ALWAYS_BLOCK = re.compile(
    r"\balways(?:_ff|_comb|_latch)?\s*@?\s*\((?P<sens>[^)]*)\)", re.IGNORECASE
)
EDGE_EVENT = re.compile(r"(?:pos|neg)edge\s+(?P<sig>\w+)", re.IGNORECASE)
RANGE = re.compile(r"\[\s*(?P<msb>[^:\]]+?)\s*:\s*(?P<lsb>[^:\]]+?)\s*\]")
RESET_NAME = re.compile(r"reset|rst|clr|areset|sreset|\bar\b", re.IGNORECASE)
# 复位端口名不一定是 reset/rst/clr：VerilogEval 里有叫 r、resetn、ar 的。
# 只认前一个正则会让这些题的 golden 误判成"无复位"。
RESET_PORT = re.compile(
    r"^(?:reset|rst|clr|areset|sreset|ar|r|resetn|nreset|sclr|sync_reset)$", re.IGNORECASE
)
# 只取被驱动信号的声明，避免把注释里的文字当成端口
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)


def _range_width(text: str) -> int | None:
    """[7:0] → 8；[WIDTH-1:0] → None（参数化，反推不出）。"""

    match = RANGE.search(text)
    if not match:
        return 1
    msb, lsb = match.group("msb").strip(), match.group("lsb").strip()
    if msb.isdigit() and lsb.isdigit():
        return abs(int(msb) - int(lsb)) + 1
    return None


def _collect_ports(segment: str) -> list[dict]:
    ports: list[dict] = []
    for match in PORT_DECL.finditer(segment):
        direction = match.group("dir").lower()
        rest = match.group("rest")
        width = _range_width(rest)
        naked = RANGE.sub(" ", rest)
        naked = re.sub(
            r"\b(?:wire|reg|logic|bit|var|signed|unsigned|byte|shortint|int|integer)\b",
            " ",
            naked,
            flags=re.IGNORECASE,
        )
        for name in re.findall(r"[A-Za-z_]\w*", naked):
            ports.append({"name": name, "direction": direction, "width": width})
    return ports


def parse_reference(source: str) -> dict:
    """反推一个参考实现。返回端口、逻辑风格、复位类型。"""

    clean = COMMENT.sub(" ", source)
    decl = MODULE_DECL.search(clean)
    header = decl.group("header") if decl and decl.group("header") else ""
    body_start = decl.end() if decl else 0
    body = clean[body_start:]

    ports = _collect_ports(header) + _collect_ports(body)
    # 同名端口以 ANSI 头声明为准，去重
    merged: dict[str, dict] = {}
    for port in ports:
        merged.setdefault(port["name"], port)

    always_sensitivity = [m.group("sens") for m in ALWAYS_BLOCK.finditer(clean)]
    sequential = any(
        EDGE_EVENT.search(sens) for sens in always_sensitivity
    ) or bool(re.search(r"\balways_ff\b", clean))

    reset_kind = None
    for sens in always_sensitivity:
        edges = [m.group("sig") for m in EDGE_EVENT.finditer(sens)]
        if len(edges) >= 2 and any(RESET_NAME.search(sig) for sig in edges[1:]):
            reset_kind = "async"
            break
    if reset_kind is None and sequential:
        # 同步复位：敏感性表里只有时钟，但块内对某个复位候选信号做了 if 判断
        candidates = [p["name"] for p in merged.values() if RESET_PORT.match(p["name"])]
        for name in candidates:
            if re.search(rf"\bif\s*\(\s*!?\s*{re.escape(name)}\b", clean, re.IGNORECASE):
                reset_kind = "sync"
                break

    return {
        "module": decl.group("name") if decl else None,
        "ports": list(merged.values()),
        "n_ports": len(merged),
        "style": "sequential" if sequential else "combinational",
        "reset_kind": reset_kind,
        "n_always_blocks": len(always_sensitivity),
        "has_case": bool(re.search(r"\bcase[xz]?\b", clean, re.IGNORECASE)),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从 _ref.sv 反推 golden")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    refs = sorted(args.dataset_dir.glob("Prob*_ref.sv"))
    golden: dict[str, dict] = {}
    failures: list[dict] = []
    for path in refs:
        task_id = path.name[: -len("_ref.sv")]
        try:
            golden[task_id] = parse_reference(path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            failures.append({"task_id": task_id, "error": f"{type(exc).__name__}: {exc}"})

    seq = sum(1 for g in golden.values() if g["style"] == "sequential")
    no_port = [t for t, g in golden.items() if g["n_ports"] == 0]
    param_width = sum(
        1 for g in golden.values() for p in g["ports"] if p["width"] is None
    )
    resets = {
        "async": sum(1 for g in golden.values() if g["reset_kind"] == "async"),
        "sync": sum(1 for g in golden.values() if g["reset_kind"] == "sync"),
        "none": sum(1 for g in golden.values() if g["reset_kind"] is None),
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"golden": golden, "failures": failures}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[golden] {args.out}")
    print(f"  参考实现 {len(golden)} 份，解析失败 {len(failures)}")
    print(f"  时序 {seq} / 组合 {len(golden) - seq}")
    print(f"  复位：异步 {resets['async']}、同步 {resets['sync']}、无 {resets['none']}")
    print(f"  端口反推不出（参数化位宽）{param_width} 个")
    if no_port:
        print(f"  端口数为 0 的题 {len(no_port)}：{no_port[:6]}")
    for failure in failures[:5]:
        print(f"  ! {failure['task_id']}: {failure['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
