"""Run the unmodified official baseline and grade it on a local Vivado host.

The upstream judge and score aggregator are loaded unchanged. Only executable
discovery, process launching/termination, and Vivado version discovery are
adapted for Windows. No Agent checks, cleanup, or repair enter this workflow.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from fpga_agent.config import resolve_vivado_tools, vivado_tool_metadata
from fpga_agent.process import run_command

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "tools" / "official_baseline"
COMMIT = "9df176717fec16751d02f4fb5c67dbd40a22fc15"
OFFICIAL_HASHES = {
    "baseline.py": "f2247cf375036af23d7ad2c2f485ff6d9c7fddee3fdedcd856bf4efc9d213d3f",
    "run_baseline.sh": "5c46c40d32c0cf4c4e1dc52ae12e60f8396a0deccafaa4e6f69d7316a3482e75",
    "veval-judge": "320089d096fa161921644feb205cc4e11a9a7da52f9669a78cf719fff000747c",
    "l3_synth.tcl": "3d9c9aa4d975f75af2d3189fd407c6452b293bff19c3aef13acb8db202951cb3",
    "score.py": "74dadf07df62db6d46689530d634de1cde903a99bcef3f76242f2300f162ff19",
}
COEFFICIENTS = {0: 0.0, 1: 0.2, 2: 0.7, 3: 1.0}


def verify_official_files() -> dict[str, str]:
    for name, expected in OFFICIAL_HASHES.items():
        path = (ROOT if name in {"baseline.py", "run_baseline.sh"} else VENDOR) / name
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Official file has changed: {path}")
    return dict(OFFICIAL_HASHES)


def load_source(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def make_judge(tools, *, compile_timeout=120, elab_timeout=300,
               sim_timeout=300, synth_timeout=900, part="xczu3eg-sbva484-1-e"):
    upstream = load_source("official_veval_judge", VENDOR / "veval-judge")
    tool_paths = {name: getattr(tools, name) for name in ("xvlog", "xelab", "xsim", "vivado")}

    def launch(command, cwd, log_fh, timeout, tag):
        actual = [str(tool_paths[command[0]]), *command[1:]]
        # Tcl paths use forward slashes on Windows as well as Linux.
        actual = [arg.replace("\\", "/") for arg in actual]
        log_fh.write(f"\n===== [{tag}] {' '.join(actual)} =====\n")
        log_fh.flush()
        result = run_command(actual, Path(cwd), timeout)
        log_fh.write(result.output)
        if result.timed_out:
            log_fh.write(f"\nTIMEOUT [{tag}] after {timeout}s\n")
        log_fh.flush()
        return (124 if result.timed_out else result.return_code,
                result.timed_out, result.elapsed_seconds)

    version_cache = []

    def version():
        if not version_cache:
            with tempfile.TemporaryDirectory(prefix="official_vivado_version_") as directory:
                result = run_command([str(tools.xvlog), "--version"], Path(directory), 60)
            import re
            match = re.search(r"v(\d{4}\.\d+)", result.output)
            version_cache.append(match.group(1) if match else "unknown")
        return version_cache[0]

    upstream.run = launch
    upstream.vivado_version = version

    def grade(task_id: str, dataset: Path, solution: Path, work: Path):
        started = time.monotonic()
        if not solution.is_file():
            raise FileNotFoundError(f"Missing baseline output: {solution}")
        if not solution.read_text(encoding="utf-8", errors="replace").strip():
            raw = {"level": 0, "verdict": "L0", "stages": {},
                   "mismatches": None, "samples": None, "note": "empty baseline output"}
        else:
            args = SimpleNamespace(
                dut=str(solution.resolve()),
                ref=str((dataset / f"{task_id}_ref.sv").resolve()),
                test=str((dataset / f"{task_id}_test.sv").resolve()),
                workdir=str(work.resolve()), clean=False, level=3, part=part,
                clock_ns=5.0, timeout_compile=compile_timeout,
                timeout_elab=elab_timeout, timeout_sim=sim_timeout,
                timeout_synth=synth_timeout,
            )
            raw = upstream.judge(args)
        verdict = raw.get("verdict")
        valid = verdict in {"L0", "L1", "L2", "L3"}
        level = raw.get("level") if valid else None
        return {
            "task_id": task_id, "level": level,
            "coefficient": COEFFICIENTS[level] if valid else None,
            "verdict": verdict,
            "tool_error": None if valid else raw.get("note", verdict),
            "elapsed_s": round(time.monotonic() - started, 2),
            "solution_sha256": hashlib.sha256(solution.read_bytes()).hexdigest(),
            "official_judge": raw,
        }

    return grade


def generate(task_id: str, dataset: Path, run_dir: Path):
    task_input = run_dir / "inputs" / task_id
    output = run_dir / "outputs" / task_id
    task_input.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(dataset / f"{task_id}_prompt.txt", task_input / "prompt.txt")
    # Invoke the official file once, in its own process. It sees only prompt.txt.
    result = run_command(
        [sys.executable, str(ROOT / "baseline.py"), str(task_input), str(output), "rtl"],
        ROOT, 390,
    )
    (output / "run.log").write_text(result.output, encoding="utf-8")
    if result.timed_out or result.return_code != 0:
        raise RuntimeError(f"Official baseline process failed: rc={result.return_code}, "
                           f"timeout={result.timed_out}; see {output / 'run.log'}")
    return {"elapsed_s": round(result.elapsed_seconds, 2), "calls": 1}


def write_summary(run_dir: Path, records: list[dict], metadata: dict):
    scorer = load_source("official_score", VENDOR / "score.py")
    summary = scorer.summarize({record["task_id"]: [record] for record in records})
    if not summary["scored_tasks"]:
        # The upstream aggregator uses a zero placeholder for an empty denominator.
        for field in ("set_score", "pass@1", "pass@5"):
            summary[field] = None
    summary["requested_samples_per_task"] = 1
    # One sample cannot estimate a five-sample result.
    summary["pass@5_estimated"] = False
    payload = {"metadata": metadata, "baseline": summary,
               "finished_tasks": len(records), "complete": len(records) == metadata["task_count"]}
    (run_dir / "score.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    with (run_dir / "results.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=("task_id", "verdict", "coefficient", "tool_error", "elapsed_s"), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--vivado-bin-dir", type=Path, required=True)
    parser.add_argument("--task-id", action="append")
    parser.add_argument("--score-only", action="store_true", help="Grade existing outputs; do not call a model")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--model", default="gpt-oss-20b")
    args = parser.parse_args(argv)
    hashes = verify_official_files()
    dataset, run_dir = args.dataset_dir.resolve(), args.out.resolve()
    task_ids = args.task_id or [path.name.removesuffix("_prompt.txt")
                               for path in sorted(dataset.glob("*_prompt.txt"))]
    if not task_ids or len(task_ids) != len(set(task_ids)):
        raise ValueError("No tasks found, or duplicate task IDs")
    for task_id in task_ids:
        if Path(task_id).name != task_id or "/" in task_id or "\\" in task_id:
            raise ValueError(f"Invalid task ID: {task_id}")
        for suffix in ("_prompt.txt", "_ref.sv", "_test.sv"):
            if not (dataset / f"{task_id}{suffix}").is_file():
                raise FileNotFoundError(dataset / f"{task_id}{suffix}")
        solution = run_dir / "outputs" / task_id / "solution.v"
        if args.score_only and not solution.is_file():
            raise FileNotFoundError(solution)
        if not args.score_only and (run_dir / "outputs" / task_id).exists():
            raise FileExistsError(f"Use a new output directory, or --score-only: {solution.parent}")
    tools = resolve_vivado_tools(args.vivado_bin_dir)
    if not args.score_only:
        os.environ["LLM_BASE_URL"] = args.base_url.rstrip("/")
        os.environ["MODEL_NAME"] = args.model
        os.environ["PYTHONUTF8"] = "1"
        with urllib.request.urlopen(os.environ["LLM_BASE_URL"] + "/models", timeout=15) as response:
            available = [model["id"] for model in json.load(response)["data"]]
        if args.model not in available:
            raise RuntimeError(f"Model {args.model} is not served: {available}")
    grade = make_judge(tools)
    metadata = {"source_commit": COMMIT, "official_hashes": hashes,
                "workflow": "official_baseline_local_vivado", "score_only": args.score_only,
                "model": args.model, "base_url": args.base_url,
                "vivado_bin_dir": str(args.vivado_bin_dir.resolve()),
                "toolchain": vivado_tool_metadata(tools),
                "task_count": len(task_ids), "samples_per_task": 1,
                "judge_adaptation": "process_launch_and_version_discovery_only"}
    (run_dir / "results").mkdir(parents=True, exist_ok=True)
    records = []
    print(f"Output: {run_dir}", flush=True)
    for index, task_id in enumerate(task_ids, 1):
        generation = None
        try:
            if not args.score_only:
                print(f"[{index}/{len(task_ids)}] {task_id}: official baseline generation", flush=True)
                generation = generate(task_id, dataset, run_dir)
            print(f"[{index}/{len(task_ids)}] {task_id}: local Vivado grading", flush=True)
            record = grade(task_id, dataset, run_dir / "outputs" / task_id / "solution.v",
                           run_dir / "logs" / task_id)
        except (Exception, SystemExit) as error:
            # Unexpected infrastructure failure must not count as a solved/failed design.
            record = {"task_id": task_id, "level": None, "verdict": "JUDGE_ERROR",
                      "coefficient": None, "tool_error": f"{type(error).__name__}: {error}",
                      "elapsed_s": 0}
        record["generation"] = generation
        (run_dir / "results" / f"baseline.{task_id}.s0.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        records.append(record)
        summary = write_summary(run_dir, records, metadata)
        print(f"[{index}/{len(task_ids)}] {task_id}: {record['verdict']}"
              f"{(' | ' + record['tool_error']) if record.get('tool_error') else ''}", flush=True)
    print(json.dumps({"score_file": str(run_dir / "score.json"),
                      "level_counts": summary["level_counts"],
                      "set_score": summary["set_score"],
                      "tool_errors": summary["tool_errors"]}, ensure_ascii=False, indent=2))
    return 2 if summary["tool_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
