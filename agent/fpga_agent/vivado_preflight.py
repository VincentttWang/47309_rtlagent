"""Opt-in toolchain regression using public fixtures only, never an LLM."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from fpga_agent.config import resolve_vivado_tools, vivado_tool_metadata
from fpga_agent.process import run_command
from fpga_agent.vivado import verify_rtl

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {"good": "all_passed", "compile_fail": "compile_failed",
            "simulation_fail": "simulate_failed", "synthesis_fail": "synthesize_failed"}


def version_probe_evidence(result, expected_version):
    # Informational Windows launchers can return 1 after printing a valid
    # version banner. This exception is confined to version probes; never
    # relax compile, simulation or synthesis exit-code checks.
    match = re.search(r"(?im)^\s*(?:vivado(?:\s+simulator)?|xvlog)\s+v(\d{4}\.\d+)\b", result.output)
    errors = bool(re.search(r"(?im)^\s*(?:ERROR|FATAL)\b|could not obtain.*license|license.*checkout.*fail", result.output))
    passed = (not result.timed_out and result.return_code in (0, 1) and not errors
              and match is not None and match.group(1) == expected_version)
    return {"return_code": result.return_code, "timed_out": result.timed_out,
            "elapsed_seconds": round(result.elapsed_seconds, 3),
            "reported_version": match.group(1) if match else None,
            "error_reported": errors, "passed": passed,
            "informational_nonzero_exit": passed and result.return_code != 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vivado-bin-dir", type=Path)
    parser.add_argument("--expected-version", default="2026.1")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--inspect-only", action="store_true", help="Read paths and installed version; launch no EDA tools.")
    args = parser.parse_args(argv)
    tools = resolve_vivado_tools(args.vivado_bin_dir)
    metadata = vivado_tool_metadata(tools)
    print(json.dumps(metadata, ensure_ascii=False, indent=2), flush=True)
    if args.inspect_only:
        return 0 if metadata["installation_version"] == args.expected_version else 2
    out = args.out or ROOT / "runs" / "vivado_preflight" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    # Refuse old xsim snapshots, DCP files or previous result evidence.
    out.mkdir(parents=True, exist_ok=False)
    summary = {"toolchain": metadata, "expected_version": args.expected_version,
               "model_calls": 0, "version_probes": {}, "cases": {}, "passed": False}
    try:
        for name, flag in (("vivado", "-version"), ("xvlog", "--version")):
            work = out / (name + "_version")
            work.mkdir()
            result = run_command([str(getattr(tools, name)), flag], work, 60)
            (work / "version.log").write_text(result.output, encoding="utf-8")
            probe = version_probe_evidence(result, args.expected_version)
            summary["version_probes"][name] = probe
            (work / "probe.json").write_text(json.dumps(probe, indent=2), encoding="utf-8")
            print(f"[VERSION] {name}: {probe['reported_version']}; rc={probe['return_code']}; timeout={probe['timed_out']}", flush=True)
            if not probe["passed"]:
                raise RuntimeError(f"{name} version check failed: rc={result.return_code}, timeout={result.timed_out}, "
                                   f"reported={probe['reported_version']}; see {work / 'version.log'}")
            if probe["informational_nonzero_exit"]:
                print(f"[NOTE] {name} printed the expected version with informational exit code 1; real EDA stages remain strict.", flush=True)
        for name, expected in EXPECTED.items():
            print(f"[CHECK] {name} expected {expected}", flush=True)
            case = ROOT / "examples" / name
            result = verify_rtl(tools=tools, rtl_file=case / "design.sv", testbench_file=case / "tb.sv",
                                design_top="TopModule", testbench_top="tb", run_dir=out / name,
                                task_id=name, clock_name="auto", clock_period_ns=5.0,
                                pass_marker="TEST_PASS", compile_timeout=180,
                                simulation_timeout=180, synthesis_timeout=900, total_timeout=1500)
            matched = result.stop_reason == expected
            if name == "good":
                matched = matched and result.passed and all(s.passed for s in result.stages.values())
            summary["cases"][name] = {"expected": expected, "actual": result.stop_reason, "matched": matched}
            print(f"[RESULT] {name}: {result.stop_reason}; matched={matched}", flush=True)
            if not matched:
                # Stop on license/environment failures rather than mislabeling RTL.
                raise RuntimeError(f"Preflight case {name} did not meet its expected verdict; inspect {out / name}")
        summary["passed"] = True
    except Exception as error:
        summary["error"] = f"{type(error).__name__}: {error}"
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Preflight passed={summary['passed']}; evidence: {out}", flush=True)
    return 0 if summary["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
