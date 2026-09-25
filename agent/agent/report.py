"""把 outputs/ 下的多份 summary_*.json 汇总成一张对比表。

用法：
    python -m agent.report                     # 扫 outputs/ 下所有 summary
    python -m agent.report --dir outputs
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import DEFAULT_OUTPUT_DIR


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _row(tag: str, data: dict) -> list[str]:
    v = data.get("verify") or {}
    n = data.get("total", 0) or 1
    compiled = v.get("compiled", 0)
    passed = v.get("passed", 0)
    return [
        tag,
        str(data.get("total", 0)),
        f"{compiled}/{n}",
        f"{passed}/{n}",
        f"{passed / n:.1%}",
        f"{data.get('total_elapsed_sec', 0):.1f}",
        f"{data.get('total_elapsed_sec', 0) / n:.1f}",
        str(data.get("total_tokens", 0)),
    ]


HEADERS = ["配置", "题数", "可编译", "仿真通过", "通过率", "总墙钟(s)", "均墙钟(s)", "tokens"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="汇总评测结果")
    ap.add_argument("--dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = ap.parse_args(argv)

    files = sorted(args.dir.glob("summary_*.json"))
    if not files:
        print(f"{args.dir} 下没有 summary_*.json")
        return 1

    rows = [_row(p.stem.replace("summary_", ""), _load(p)) for p in files]

    widths = [max(len(HEADERS[i]), *(len(r[i]) for r in rows)) for i in range(len(HEADERS))]
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(HEADERS))
    print(line)
    print("-" * len(line))
    for r in rows:
        print("  ".join(r[i].ljust(widths[i]) for i in range(len(HEADERS))))

    # 逐题明细，便于定位失败题
    for p in files:
        data = _load(p)
        tag = p.stem.replace("summary_", "")
        failed = [r["problem"] for r in data.get("results", []) if r.get("verify", {}).get("stage") != "pass"]
        if failed:
            print(f"\n[{tag}] 未通过仿真（{len(failed)} 题）：{', '.join(failed[:20])}"
                  + (" …" if len(failed) > 20 else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
