"""M2c 真实模型驱动：调用 OpenAI 兼容服务产出契约，落盘到候选目录。

用法（在 agent/ 目录下）：
    python -m understand.run_extract --limit 2          # 先试两题
    python -m understand.run_extract                    # 跑全部 golden 题
然后比对：
    python -m understand.evaluate_contract --candidate-dir outputs/contracts/model_run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from understand.bridge import ChatAdapter
from understand.extract import extract_contract
from understand.sentences import slice_prompt


REPO_ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = REPO_ROOT / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
DEFAULT_GOLDEN = AGENT_DIR / "outputs" / "contracts" / "golden_table"
DEFAULT_OUT = AGENT_DIR / "outputs" / "contracts" / "model_run"


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用真实模型产出契约")
    ap.add_argument("--env", type=Path, default=AGENT_DIR / ".env")
    ap.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--golden-dir", type=Path, default=DEFAULT_GOLDEN)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--tasks", help="逗号分隔的题号；不指定则用 golden 目录里的题")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default=None)
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args(argv)

    load_env(args.env)
    base_url = args.base_url or os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = args.model or os.environ.get("LLM_MODEL")
    if not (base_url and api_key and model):
        print("缺少 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL（检查 .env）")
        return 1

    os.environ["DRY_RUN"] = "0"  # 覆盖 .env，本次一定要真实调用
    sys.path.insert(0, str(AGENT_DIR))
    from agent.config import LLMConfig
    from agent.llm import LLMClient

    cfg = LLMConfig()
    cfg.dry_run = False
    cfg.base_url = base_url
    cfg.model = model
    cfg.timeout = int(args.timeout)
    client = ChatAdapter(LLMClient(cfg))
    print(f"[模型] {model} @ {base_url}")

    if args.tasks:
        task_ids = [item.strip() for item in args.tasks.split(",") if item.strip()]
    else:
        task_ids = [path.stem for path in sorted(args.golden_dir.glob("*.json"))]
    if args.limit:
        task_ids = task_ids[: args.limit]
    args.out.mkdir(parents=True, exist_ok=True)

    summary: list[dict] = []
    started = time.monotonic()
    for task_id in task_ids:
        prompt_path = args.dataset_dir / f"{task_id}_prompt.txt"
        if not prompt_path.is_file():
            continue
        text = prompt_path.read_text(encoding="utf-8", errors="replace")
        sentences, ports = slice_prompt(text)

        try:
            result = extract_contract(
                client,
                model=model,
                task_id=task_id,
                spec=text,
                sentences=sentences,
                ports=ports,
                max_attempts=args.max_attempts,
                max_tokens=args.max_tokens,
                timeout_seconds=args.timeout,
            )
        except Exception as exc:  # 单题失败不中断整批
            summary.append({"task_id": task_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            print(f"  {task_id:<28} 调用失败 {type(exc).__name__}")
            continue

        (args.out / f"{task_id}.json").write_text(
            json.dumps(result.contract.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (args.out / f"{task_id}.dsl").write_text(
            result.responses[-1] if result.responses else "", encoding="utf-8"
        )
        summary.append(
            {
                "task_id": task_id,
                "ok": result.ok,
                "attempts": result.attempts,
                "errors": result.errors[:6],
                "elapsed_seconds": result.elapsed_seconds,
            }
        )
        flag = "通过" if result.ok else "未通过"
        print(
            f"  {task_id:<28} {flag} 尝试{result.attempts} "
            f"{result.elapsed_seconds:>6.1f}s 错误{len(result.errors)}"
        )

    ok = sum(1 for item in summary if item.get("ok"))
    report = {
        "model": model,
        "n_tasks": len(summary),
        "audit_passed": ok,
        "total_seconds": round(time.monotonic() - started, 1),
        "records": summary,
    }
    (args.out / "_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"\n审计通过 {ok}/{len(summary)}，总耗时 {report['total_seconds']}s → {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
