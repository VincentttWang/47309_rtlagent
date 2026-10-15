from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from fpga_agent.diagnostics import classify_failure
from fpga_agent.models import VivadoTools
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.verilog_eval import EvaluationBundle, PublicRTLTask
from fpga_agent.vivado import verify_rtl, verify_rtl_structure
from fpga_agent.vivado_lint import run_public_lint
from fpga_agent.trace import record


VERILOG_EVAL_FAIL_PATTERNS = (
    r"(?mi)^Mismatches:\s*[1-9]\d*\s+in\s+\d+\s+samples",
    r"(?m)^TIMEOUT\s*$",
    r"\$fatal",
)


def evaluate_public_candidate(
    *,
    task: PublicRTLTask,
    candidate_file: Path,
    run_dir: Path,
    tools: VivadoTools,
    part: str = "xczu3eg-sbva484-1-e",
    clock_period_ns: float = 5.0,
    compile_timeout: float = 120.0,
    simulation_timeout: float = 120.0,
    synthesis_timeout: float = 600.0,
    total_timeout: float | None = None,
    semantic_ir: dict | None = None,
    self_testbench_file: Path | None = None,
    self_test_repair_eligible: bool = False,
    accepted_plan: dict | None = None,
    lint_enabled: bool = True,
) -> dict:
    """Evaluate only information available to a competition agent.

    The signature intentionally accepts ``PublicRTLTask`` rather than an
    ``EvaluationBundle``.  Reference RTL, official testbenches, mismatch counts,
    and expected/actual oracle values therefore cannot enter a repair round.
    """

    started = time.monotonic()
    run_dir.mkdir(parents=True, exist_ok=True)
    candidate_bytes = candidate_file.read_bytes()
    source = candidate_bytes.decode("utf-8", errors="replace")
    staged_candidate = run_dir / "candidate.sv"
    if candidate_file.resolve() != staged_candidate.resolve():
        shutil.copyfile(candidate_file, staged_candidate)
    task.write_json(run_dir / "public_task.json")

    static = check_candidate(
        source,
        task.prompt,
        task.design_top,
        semantic_ir=semantic_ir,
        check_reset_contract=True,
        accepted_plan=accepted_plan,
    )
    static.write_json(run_dir / "static_check.json")
    evaluation: dict = {
        "task_id": task.task_id,
        "feedback_scope": "public_agent",
        "repair_eligible": True,
        "candidate_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
        "static_check": static.to_dict(),
        "verification": None,
        "self_test": None,
        "lint": {"status": "not_run", "advisory_only": True, "findings": []},
        "failure": None,
        "passed": False,
        "stop_reason": "static_check_failed" if not static.passed else "not_started",
    }
    if static.passed:
        if self_testbench_file is not None:
            self_testbench_file = self_testbench_file.resolve()
            verification = verify_rtl(
                tools=tools,
                rtl_file=staged_candidate,
                testbench_file=self_testbench_file,
                support_files=[],
                design_top=task.design_top,
                testbench_top="fpga_agent_selftest",
                run_dir=run_dir,
                task_id=task.task_id,
                part=part,
                clock_name="auto",
                clock_period_ns=clock_period_ns,
                pass_marker="SELFTEST_PASS",
                simulation_fail_patterns=(r"(?mi)^\s*SELFTEST_FAIL", r"\$fatal",
                                          r"(?mi)^\s*(?:ERROR|FATAL):"),
                compile_timeout=compile_timeout,
                simulation_timeout=simulation_timeout,
                synthesis_timeout=synthesis_timeout,
                total_timeout=total_timeout,
            )
            evaluation["self_test"] = {
                "source": "generated_from_public_prompt_only",
                "testbench_file": str(self_testbench_file),
                "repair_eligible": self_test_repair_eligible,
                "status": "passed" if verification.passed else "failed",
            }
            original_failure = classify_failure(verification)
            evaluation["tool_diagnosis"] = asdict(original_failure) if original_failure else None
            isolated_test_failure = False
            if (
                (verification.stop_reason.startswith(("compile_", "elaborate_"))
                or (not verification.passed and not self_test_repair_eligible)
                or (original_failure and original_failure.category == "verification_incomplete"))
                and not (original_failure and original_failure.failure_class in {"environment", "timeout"})
            ):
                # A model-written test is advisory: it cannot trigger RTL repair
                # because candidate and test may share the same misunderstanding.
                # Compiler-invalid tests are also discarded.  In both cases the
                # DUT is checked independently and the advisory result is logged.
                structure = verify_rtl_structure(
                    tools=tools,
                    rtl_file=staged_candidate,
                    design_top=task.design_top,
                    run_dir=run_dir / "dut_only_fallback",
                    task_id=task.task_id,
                    part=part,
                    clock_name="auto",
                    clock_period_ns=clock_period_ns,
                    compile_timeout=compile_timeout,
                    synthesis_timeout=synthesis_timeout,
                    total_timeout=(None if total_timeout is None else
                                   max(0.0, total_timeout - (time.monotonic() - started))),
                )
                if structure.passed:
                    evaluation["self_test"]["status"] = (
                        "invalid_discarded"
                        if verification.stop_reason.startswith(("compile_", "elaborate_"))
                        else "advisory_failed"
                    )
                    evaluation["self_test"]["diagnostic"] = verification.stop_reason
                    isolated_test_failure = True
                # If the isolated DUT also fails, use its own diagnostic for RTL
                # repair instead of accidentally blaming the combined testbench.
                verification = structure
        else:
            verification = verify_rtl_structure(
                tools=tools,
                rtl_file=staged_candidate,
                design_top=task.design_top,
                run_dir=run_dir,
                task_id=task.task_id,
                part=part,
                clock_name="auto",
                clock_period_ns=clock_period_ns,
                compile_timeout=compile_timeout,
                synthesis_timeout=synthesis_timeout,
                total_timeout=total_timeout,
            )
        failure = classify_failure(verification)
        if failure:
            record("public_tool_diagnosis", stage=failure.stage,
                   failure_class=failure.failure_class, repair_target=failure.repair_target,
                   rtl_repair_allowed=failure.rtl_repair_allowed,
                   first_causal_message=failure.first_causal_message,
                   candidate_sha256=evaluation["candidate_sha256"],
                   artifact=str(run_dir / "evaluation.json"))
        # DUT-only isolation establishes that a combined compile/elaboration
        # error does not authorize changing a structurally valid DUT.
        if self_testbench_file is not None and isolated_test_failure and original_failure:
            diagnosis = evaluation["tool_diagnosis"]
            diagnosis.update(repair_target="testbench", rtl_repair_allowed=False,
                             failure_class=("testbench" if original_failure.stage in {"compile", "elaborate"}
                                            else "inconclusive"),
                             dut_isolation_passed=True)
        version = verification.toolchain.get("installation_version", "")
        compile_ok = verification.stages.get("compile")
        elaborate_ok = verification.stages.get("elaborate")
        remaining = (300.0 if total_timeout is None else
                     max(0.0, total_timeout - (time.monotonic() - started)))
        # Diagnosis-on-failure only: no extra process for an already passing DUT.
        # Old/unsupported reports cannot become lint evidence or change verdicts.
        if (lint_enabled and tools is not None and not verification.passed and failure
                and failure.rtl_repair_allowed and compile_ok and compile_ok.passed
                and elaborate_ok and elaborate_ok.passed and str(version).startswith("2026.1")
                and remaining >= 100):
            evaluation["lint"] = run_public_lint(tools=tools, source=staged_candidate,
                design_top=task.design_top, part=part, run_dir=run_dir / "rtl_lint",
                timeout_seconds=min(90.0, remaining * 0.1))
        evaluation.update(
            {
                "verification": verification.to_dict(),
                "failure": asdict(failure) if failure else None,
                "passed": verification.passed,
                "stop_reason": verification.stop_reason,
            }
        )
    test_status = (evaluation.get("self_test") or {}).get("status")
    evaluation["behavioral_verification"] = (
        "public_self_test_passed" if test_status == "passed"
        else "public_self_test_failed" if test_status in ("failed", "advisory_failed")
        else "unverified"
    )
    evaluation["validation_scope"] = "public_self_test" if test_status == "passed" else "structural_only"
    if self_testbench_file:
        inventory_file = self_testbench_file.parent / "coverage_inventory.json"
        if inventory_file.is_file():
            inventory = json.loads(inventory_file.read_text(encoding="utf-8"))
            evaluation["coverage_evidence"] = {"inventory_file": str(inventory_file),
                "checks": [{"check": check, "status": "passed_in_suite" if test_status == "passed" else "not_confirmed"}
                           for check in inventory.get("selected_checks", [])],
                "whole_spec_coverage": "not_proven"}
    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()
    structural_basis = {"schema": 1, "prompt_sha256": hashlib.sha256(task.prompt.encode()).hexdigest(),
                        "top": task.design_top, "part": part, "clock_period_ns": clock_period_ns,
                        "tools": asdict(tools) if tools is not None else None,
                        "toolchain": (evaluation.get("verification") or {}).get("toolchain"),
                        "compile_timeout": compile_timeout, "synthesis_timeout": synthesis_timeout}
    evaluation["structural_key"] = fingerprint(structural_basis)
    evaluation["verification_key"] = fingerprint({**structural_basis,
        "test_sha256": hashlib.sha256(self_testbench_file.read_bytes()).hexdigest() if self_testbench_file else None,
        "test_repair_eligible": self_test_repair_eligible,
        "simulation_timeout": simulation_timeout, "semantic_ir": semantic_ir, "accepted_plan": accepted_plan})
    evaluation["wall_time_seconds"] = round(time.monotonic() - started, 3)
    (run_dir / "evaluation.json").write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return evaluation


def score_candidate_with_private_oracle(
    *,
    bundle: EvaluationBundle,
    candidate_file: Path,
    run_dir: Path,
    tools: VivadoTools,
    part: str = "xczu3eg-sbva484-1-e",
    clock_period_ns: float = 5.0,
    compile_timeout: float = 120.0,
    simulation_timeout: float = 120.0,
    synthesis_timeout: float = 600.0,
    total_timeout: float | None = None,
    semantic_ir: dict | None = None,
) -> dict:
    """Score one final candidate with private assets; never use for repair."""
    started = time.monotonic()
    run_dir.mkdir(parents=True, exist_ok=True)
    candidate_bytes = candidate_file.read_bytes()
    source = candidate_bytes.decode("utf-8", errors="replace")
    staged_candidate = run_dir / "candidate.sv"
    if candidate_file.resolve() != staged_candidate.resolve():
        shutil.copyfile(candidate_file, staged_candidate)
    bundle.public.write_json(run_dir / "public_task.json")

    static = check_candidate(
        source,
        bundle.public.prompt,
        bundle.public.design_top,
        semantic_ir=semantic_ir,
    )
    static.write_json(run_dir / "static_check.json")
    evaluation: dict = {
        "task_id": bundle.public.task_id,
        "feedback_scope": "private_final_score",
        "repair_eligible": False,
        "candidate_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
        "static_check": static.to_dict(),
        "verification": None,
        "failure": None,
        "passed": False,
        "stop_reason": "static_check_failed" if not static.passed else "not_started",
    }
    if static.passed:
        testbench = bundle.materialize_vivado_testbench(run_dir / "testbench_vivado.sv")
        compatibility = json.loads((run_dir / "testbench_compatibility.json").read_text(encoding="utf-8"))
        evaluation["testbench_compatibility"] = compatibility
        evaluation["grading_variant"] = (
            "watchdog_adjusted_local_verification"
            if compatibility.get("watchdog_timing", {}).get("status") == "extended"
            else "original_stimulus_local_verification"
        )
        verification = verify_rtl(
            tools=tools,
            rtl_file=staged_candidate,
            testbench_file=testbench,
            support_files=[bundle.reference_rtl],
            design_top=bundle.public.design_top,
            testbench_top=bundle.testbench_top,
            run_dir=run_dir,
            task_id=bundle.public.task_id,
            part=part,
            clock_name="auto",
            clock_period_ns=clock_period_ns,
            pass_marker="Mismatches: 0 in",
            simulation_fail_patterns=VERILOG_EVAL_FAIL_PATTERNS,
            compile_timeout=compile_timeout,
            simulation_timeout=simulation_timeout,
            synthesis_timeout=synthesis_timeout,
            total_timeout=total_timeout,
        )
        failure = classify_failure(verification)
        evaluation.update(
            {
                "verification": verification.to_dict(),
                "failure": asdict(failure) if failure else None,
                "passed": verification.passed,
                "stop_reason": verification.stop_reason,
            }
        )
    evaluation["wall_time_seconds"] = round(time.monotonic() - started, 3)
    (run_dir / "evaluation.json").write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return evaluation
