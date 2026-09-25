"""消融实验：分离弱模型「读题」与「写代码」两步的能力瓶颈。

背景
----
7B 模型走完整 agent（自己读题 → 自己写代码）在 6 题上 0/6。这有两种可能：
  (a) 读题步出错（spec 退化/幻觉），毒化了写码步；
  (b) 写码步本身就不行，即使给它正确的 spec 也写不出正确代码。

本脚本只测第 (b) 种：喂给模型一份**正确的读题分析**（由强模型 30B 产出、
且已被 30B agent 6/6 验证过的 spec），让被测模型**只做「写代码」这一步**，
然后用 iverilog 做真实判定。

对比基准
--------
- 条件 A（已有结果）：7B 自己读题 + 自己写代码 → 0/6
- 条件 B（本脚本）：正确 spec + 7B 写代码 → 本脚本产出

若 B 明显好于 A，说明瓶颈在读题；若 B 依旧很差，说明写码能力本身就是瓶颈。

注意
----
`--spec-dir` 指向的 `spec.md` 是当时读题步的产物。读题路径已在 2026-09-22
收敛为 `understand/` 契约流水线（规则优先 → 模型产契约 → 六层审计），
新跑出来的 `spec.md` 是契约渲染文本（接口表 + 行为契约）。本脚本照样能消费它
——这里只做「给定规格写代码」这一步，不关心规格是怎么产出的。

用法
----
python tools/ablation_step2.py --model Qwen/Qwen2.5-7B-Instruct \
       --spec-dir outputs/coder30b --limit 6 --tag ablation-7b-goodspec --verify
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 以文件方式运行（python tools/xxx.py）时 sys.path 里是 tools/，需把项目根加回去
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import LLMConfig, RunConfig
from agent.extract import ensure_module_name, extract_code, module_name_of
from agent.llm import LLMClient
from agent.pipeline import Problem
from agent.prompts import CONTRACT_SYSTEM, CONTRACT_TEMPLATE
from agent.runner import list_problems
from agent.verify import verify

logger = logging.getLogger("ablation")


def run_one(
    name: str,
    *,
    dataset_dir: Path,
    spec_dir: Path,
    out_dir: Path,
    client: LLMClient,
    do_verify: bool,
) -> dict:
    """给模型一份正确 spec，让它只做写码这一步。"""
    problem = Problem.from_dataset(dataset_dir, name)
    good_spec_path = spec_dir / name / "spec.md"
    if not good_spec_path.exists():
        return {"problem": name, "error": f"缺少正确 spec：{good_spec_path}"}
    good_spec = good_spec_path.read_text(encoding="utf-8")

    out = out_dir / name
    out.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    resp = client.chat(
        CONTRACT_SYSTEM,
        CONTRACT_TEMPLATE.format(problem=problem.prompt, spec=good_spec),
        tag="code",
    )
    elapsed = round(time.perf_counter() - started, 3)

    code, original = ensure_module_name(extract_code(resp.text))
    code_path = out / "top_module.sv"
    code_path.write_text(code, encoding="utf-8")

    rec: dict = {
        "problem": name,
        "model": client.cfg.model,
        "mode": "ablation_step2_with_good_spec",
        "spec_source": str(good_spec_path),
        "elapsed_sec": elapsed,
        "usage": resp.usage.as_dict(),
        "module_name": module_name_of(code),
        "original_module_name": original,
        "verify": {},
        "error": "",
    }

    if do_verify:
        if problem.test_path and problem.ref_path:
            rec["verify"] = verify(problem.test_path, problem.ref_path, code_path).as_dict()
        else:
            rec["verify"] = {"stage": "none", "log": "缺少 _test.sv / _ref.sv，跳过校验"}

    (out / "meta.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info(
        "[%s] 阶段=%s 用时=%.2fs",
        name,
        rec["verify"].get("stage", "-"),
        elapsed,
    )
    return rec


def main() -> int:
    p = argparse.ArgumentParser(description="消融实验：正确 spec + 模型只做写码")
    p.add_argument("--model", required=True, help="被测模型，如 Qwen/Qwen2.5-7B-Instruct")
    p.add_argument("--spec-dir", type=Path, default=Path("outputs/coder30b"),
                   help="正确 spec 的来源目录（默认 30B 产出）")
    p.add_argument("--dataset-dir", type=Path, default=None)
    p.add_argument("--out-dir", type=Path, default=Path("outputs"))
    p.add_argument("--tag", default="ablation-step2", help="输出子目录标签")
    p.add_argument("--limit", type=int, default=6, help="只跑前 N 题，0 表示全部")
    p.add_argument("--concurrency", type=int, default=6)
    p.add_argument("--verify", action="store_true", help="用 iverilog 判定")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    run_cfg = RunConfig()
    llm_cfg = LLMConfig()
    llm_cfg.model = args.model
    dataset_dir = (args.dataset_dir or Path(run_cfg.dataset_dir)).resolve()

    names = list_problems(dataset_dir)
    if args.limit:
        names = names[: args.limit]

    # verify() 在临时工作目录里调用 iverilog，因此产物路径必须是绝对路径，
    # 否则会出现 "No such file or directory" 的假阴性失败。
    out_dir = (args.out_dir / args.tag).resolve()
    spec_dir = args.spec_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    logger.info("消融实验：%s 用正确 spec 只做写码，共 %d 题，校验=%s",
                args.model, len(names), args.verify)

    client = LLMClient(llm_cfg)
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futs = [
            pool.submit(
                run_one,
                n,
                dataset_dir=dataset_dir,
                spec_dir=spec_dir,
                out_dir=out_dir,
                client=client,
                do_verify=args.verify,
            )
            for n in names
        ]
        records = [f.result() for f in futs]

    records.sort(key=lambda r: r["problem"])
    summary = {
        "experiment": "ablation_step2_with_good_spec",
        "model": args.model,
        "spec_source": str(args.spec_dir),
        "n": len(records),
        "passed": sum(1 for r in records if r["verify"].get("stage") == "pass"),
        "compiled": sum(1 for r in records if r["verify"].get("compiled")),
        "records": records,
    }
    (args.out_dir / f"summary_{args.tag}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[消融] {args.model} 用正确spec写码：可编译 {summary['compiled']}/{len(records)}，"
        f"仿真通过 {summary['passed']}/{len(records)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
