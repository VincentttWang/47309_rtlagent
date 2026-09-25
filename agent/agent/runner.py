"""批量运行：并发跑题集，汇总结果。

落盘结构：
    outputs/
    ├── <mode>/
    │   └── <problem>/
    │       ├── spec.md        (仅 agent 模式，读题产出的规格文本，契约渲染后的结果)
    │       ├── top_module.sv
    │       └── meta.json
    └── summary_<mode>.json
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from .config import LLMConfig, RunConfig
from .llm import LLMClient
from .pipeline import Problem, SolveResult, single_baseline, single_solve

logger = logging.getLogger(__name__)


def list_problems(dataset_dir: Path) -> list[str]:
    """从数据集目录枚举题名（去掉 _prompt.txt 后缀）。"""
    if not dataset_dir.exists():
        raise FileNotFoundError(f"数据集目录不存在：{dataset_dir}")
    names = sorted(p.name[: -len("_prompt.txt")] for p in dataset_dir.glob("*_prompt.txt"))
    return names


def run_batch(
    names: list[str],
    *,
    run_cfg: RunConfig,
    llm_cfg: LLMConfig,
    mode: str = "agent",
    do_verify: bool = False,
    spec_lang: str = "zh",
) -> list[SolveResult]:
    """并发跑一批题。mode: agent | baseline

    tag 用于区分不同模型/配置的评测结果，默认与 mode 同名。
    spec_lang 控制写码提示词语言；读题走 understand/ 读题流水线，没有开关。
    """
    tag = (getattr(run_cfg, "tag", "") or mode).strip()
    client = LLMClient(llm_cfg)
    base_out = Path(run_cfg.output_dir) / tag
    results: list[SolveResult] = []

    def _one(name: str) -> SolveResult:
        problem = Problem.from_dataset(Path(run_cfg.dataset_dir), name)
        out_dir = base_out / name
        try:
            if mode == "baseline":
                return single_baseline(
                    problem,
                    client,
                    out_dir,
                    do_verify=do_verify,
                    verify_backend=run_cfg.verify_backend,
                    vivado_bin_dir=run_cfg.vivado_bin_dir,
                )
            return single_solve(
                problem,
                client,
                out_dir,
                max_repair_rounds=run_cfg.max_repair_rounds,
                do_verify=do_verify,
                spec_lang=spec_lang,
                verify_backend=run_cfg.verify_backend,
                vivado_bin_dir=run_cfg.vivado_bin_dir,
            )
        except Exception as exc:  # noqa: BLE001 - 单题失败不影响整批
            logger.exception("[%s] 求解失败", name)
            failed = SolveResult(problem=name, model=llm_cfg.model or "dry-run", mode=mode, error=str(exc))
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "meta.json").write_text(
                json.dumps(failed.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return failed

    workers = max(1, min(run_cfg.concurrency, len(names) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_one, n): n for n in names}
        for fut in as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: r.problem)
    _write_summary(results, Path(run_cfg.output_dir), tag)
    return results


def _verify_stats(results: list[SolveResult]) -> dict:
    verified = [r for r in results if r.verify.get("stage")]
    if not verified:
        return {}
    total = len(verified)
    compiled = sum(1 for r in verified if r.verify.get("compiled"))
    passed = sum(1 for r in verified if r.verify.get("stage") == "pass")
    return {
        "verified": total,
        "compiled": compiled,
        "passed": passed,
        "compile_rate": round(compiled / total, 4),
        "pass_rate": round(passed / total, 4),
        "total_repair_rounds": sum(r.repair_rounds for r in results),
    }


def _write_summary(results: list[SolveResult], out_root: Path, mode: str) -> None:
    out_root.mkdir(parents=True, exist_ok=True)
    ok = [r for r in results if not r.error and r.code_path]
    summary = {
        "mode": mode,
        "model": results[0].model if results else "",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(results),
        "succeeded": len(ok),
        "failed": len(results) - len(ok),
        "total_elapsed_sec": round(sum(r.total_elapsed_sec for r in results), 3),
        "total_tokens": sum(r.total_tokens for r in results),
        "verify": _verify_stats(results),
        "results": [r.as_dict() for r in results],
    }
    path = out_root / f"summary_{mode}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("汇总已写入 %s（成功 %d/%d）", path, len(ok), len(results))
