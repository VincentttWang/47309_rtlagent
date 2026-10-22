from __future__ import annotations

import hashlib
import copy
import json
import shutil
import time
import re
from dataclasses import asdict
from pathlib import Path

from fpga_agent.diagnostics import classify_failure
from fpga_agent.config import vivado_tool_metadata
from fpga_agent.models import VivadoTools
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.verilog_eval import EvaluationBundle, PublicRTLTask
from fpga_agent.vivado import verify_rtl, verify_rtl_structure, verify_rtl_synthesis, detect_clock_name
from fpga_agent.vivado_lint import run_public_lint
from fpga_agent.trace import record
from fpga_agent.verification_evidence import executed_points, scoped_behavior, scenario_observations


VERILOG_EVAL_FAIL_PATTERNS = (
    r"(?mi)^Mismatches:\s*[1-9]\d*\s+in\s+\d+\s+samples",
    r"(?m)^TIMEOUT\s*$",
    r"\$fatal",
)


def confirmed_width_diagnostics(static, verification, candidate):
    """Only same-DUT native + AMD diagnostics; never promote all warnings.

    This authorizes model diagnosis/repair, not a particular replacement or an
    assertion that every intentional truncation violates the specification.
    Explicit casts and arbitrary width/style warnings are not selected.
    """
    native={d.get('code') for d in static.frontend.get('diagnostics',[])}
    codes=set()
    if 'DiagCode(IndexOOB)' in native: codes.add('10-3705')
    if 'DiagCode(VectorLiteralOverflow)' in native: codes.add('10-8497')
    if not codes: return []
    messages=[]
    for name in ('compile','elaborate'):
        stage=verification.stages.get(name)
        if not stage or not stage.passed: continue
        text='\n'.join(stage.diagnostics)
        if stage.log_file and Path(stage.log_file).is_file():
            text+='\n'+Path(stage.log_file).read_text(encoding='utf-8',errors='replace')
        for line in text.splitlines():
            if (any('[VRFC '+code+']' in line for code in codes)
                    and re.search(r'\['+re.escape(str(candidate))+r':\d+\]',line)
                    and line not in messages): messages.append(line)
    return messages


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
    defer_synthesis: bool = False,
    public_interface_conflicts: list[dict] | None = None,
) -> dict:
    """Evaluate only information available to a competition agent.

    The signature intentionally accepts ``PublicRTLTask`` rather than an
    ``EvaluationBundle``.  Reference RTL, official testbenches, mismatch counts,
    and expected/actual oracle values therefore cannot enter a repair round.
    """

    started = time.monotonic()
    configured_test_authority = self_test_repair_eligible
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
        public_interface_conflicts=public_interface_conflicts,
    )
    static.write_json(run_dir / "static_check.json")
    if static.specification_conflicts:
        # Ambiguous public I/O cannot justify a generated oracle or an interface
        # rewrite. Check the candidate structurally, preserving its behavior.
        self_testbench_file = None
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
        relation_evidence = None
        synthesis_options = {"run_synthesis": False} if defer_synthesis else {}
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
                                          r"(?mi)^RELATION_LOG\s+\d+\s+SELFTEST_FAIL",
                                          r"(?mi)^\s*(?:ERROR|FATAL):"),
                compile_timeout=compile_timeout,
                simulation_timeout=simulation_timeout,
                synthesis_timeout=synthesis_timeout,
                total_timeout=total_timeout,
                **synthesis_options,
            )
            from fpga_agent.relation_checks import collect_bundle
            relation_evidence = collect_bundle(verification.to_dict(), self_testbench_file, task,
                evaluation['candidate_sha256'], run_dir/'relation_components')
            if relation_evidence is not None:
                # The suite-wide compatibility flag cannot grant authority to
                # a failed sibling. Only the actually failed assertions count.
                self_test_repair_eligible = bool(relation_evidence.get('failed')) or (
                    verification.passed and bool(relation_evidence.get('passed')))
                if relation_evidence.get('failed'):
                    verification.passed = False
                    verification.stop_reason = 'simulate_failed'
                    verification.stages['simulate'].status = 'failed'
                    verification.stages['simulate'].diagnostics = relation_evidence['trusted_diagnostics']
                evaluation['relation_evidence'] = relation_evidence
                evaluation['relation_scenario_executions'] = relation_evidence.get('scenario_executions', [])
                evaluation['advisory_relation_failures'] = relation_evidence.get('advisory_failures', [])
            evaluation["self_test"] = {
                "source": "generated_from_public_prompt_only",
                "testbench_file": str(self_testbench_file),
                "repair_eligible": self_test_repair_eligible,
                "status": "passed" if verification.passed else "failed",
            }
            evaluation['scenario_observations'] = scenario_observations(
                verification.to_dict(), testbench=self_testbench_file, task=task)
            original_failure = classify_failure(verification)
            evaluation["tool_diagnosis"] = asdict(original_failure) if original_failure else None
            # Preserve the executed public evidence before DUT-only isolation.
            # This is NOT an authorization to trust a model-written oracle.
            if (original_failure and original_failure.category == "functional_mismatch"
                    and all(verification.stages.get(name) and verification.stages[name].passed
                            for name in ("compile", "elaborate"))):
                evaluation["advisory_counterexample"] = {
                    "candidate_sha256": evaluation["candidate_sha256"],
                    "test_sha256": hashlib.sha256(self_testbench_file.read_bytes()).hexdigest(),
                    "failure": asdict(original_failure),
                    "verification": verification.to_dict(),
                }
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
                if defer_synthesis and relation_evidence and relation_evidence.get('status')=='observed':
                    # All source-bound components instantiate the same public
                    # DUT. Their successful compile/elaboration is reusable;
                    # an advisory oracle mismatch needs no second EDA process.
                    from fpga_agent.models import StageResult
                    structure=copy.deepcopy(verification)
                    structure.stages['simulate']=StageResult(name='simulate')
                    structure.highest_stage='elaborate'
                    structure.passed=True
                    structure.stop_reason='structure_checks_passed'
                    evaluation['structural_evidence_reused_from_relation_bundle']=True
                else:
                    structure = verify_rtl_structure(
                        tools=tools, rtl_file=staged_candidate, design_top=task.design_top,
                        run_dir=run_dir / "dut_only_fallback", task_id=task.task_id,
                        part=part, clock_name="auto", clock_period_ns=clock_period_ns,
                        compile_timeout=compile_timeout, synthesis_timeout=synthesis_timeout,
                        total_timeout=(None if total_timeout is None else
                                       max(0.0, total_timeout - (time.monotonic() - started))),
                        **synthesis_options)
                if structure.passed:
                    evaluation["self_test"]["status"] = (
                        "invalid_discarded"
                        if verification.stop_reason.startswith(("compile_", "elaborate_"))
                        else "unavailable"
                        if original_failure and original_failure.category == "verification_incomplete"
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
                **synthesis_options,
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
    evaluation["behavioral_verification"], evaluation["validation_scope"] = scoped_behavior(
        test_status, self_test_repair_eligible)
    evaluation["whole_spec_coverage"] = "not_proven"
    if static.specification_conflicts:
        evaluation.update(passed=False, stop_reason='specification_conflict', failure={
            'stage':'public_specification', 'category':'specification_conflict',
            'rtl_repair_allowed':False, 'repair_target':'specification',
            'diagnostics':['Unresolved public interface/behavior conflict; preserve candidate, do not delete behavior or silently rewrite the API.'],
            'conflicts':static.specification_conflicts})
    evaluation["requires_candidate_review"] = True
    if self_testbench_file:
        evaluation["executed_public_points"] = executed_points(
            evaluation.get("verification") or {}, testbench=self_testbench_file,
            candidate_sha256=evaluation["candidate_sha256"], authoritative=self_test_repair_eligible,task=task)
        inventory_file = self_testbench_file.parent / "coverage_inventory.json"
        if inventory_file.is_file():
            inventory = json.loads(inventory_file.read_text(encoding="utf-8"))
            evaluation["coverage_evidence"] = {"inventory_file": str(inventory_file),
                "checks": [{"check": check, "status": "passed_in_suite" if test_status == "passed" else "not_confirmed"}
                           for check in inventory.get("selected_checks", [])],
                "whole_spec_coverage": "not_proven"}
            evaluation['coverage_evidence']['output_coverage'] = dict(
                inventory.get('output_coverage', {}),
                execution_status='suite_passed' if test_status == 'passed' else 'not_confirmed')
            # Capability comes from the framework's complete, explicitly
            # labelled public input/output matrix, not a model coverage claim.
            # Other trusted tests may be correct but cover only some behavior.
            points = evaluation["executed_public_points"]
            evaluation["requires_candidate_review"] = not (
                test_status == "passed" and self_test_repair_eligible
                and inventory.get("selected_checks") == ["complete_public_karnaugh_map"]
                and points["status"] == "complete" and not points["failed"])
        relations = evaluation.get('relation_evidence')
        if relations is not None:
            evaluation['executed_public_points'] = dict(status=relations['status'],
                candidate_sha256=evaluation['candidate_sha256'],
                suite_sha256=hashlib.sha256(self_testbench_file.read_bytes()).hexdigest(),
                passed=relations['passed'], failed=relations['failed'],
                reason='individual_source_bound_assertions', whole_spec_coverage='not_proven')
            # Never review the combined default oracle as a whole. Failed
            # advisory components retain their own exact history and source.
            evaluation.pop('advisory_counterexample', None)
            if relations['failed']:
                evaluation['behavioral_verification'] = 'public_self_test_failed'
                evaluation['validation_scope'] = 'failed_confirmed_relations'
                if evaluation.get('failure'):
                    evaluation['failure']['relation_obligations']=[
                        {key:row[key] for key in ('component','id','output','selection','expected_expression',
                            'input_history','expected_value','evidence_quote','point_id') if key in row}
                        for row in relations['assertions'] if row['repair_eligible'] and row['status']=='failed'][:8]
            elif relations.get('advisory_failures') or relations.get('unresolved_components'):
                evaluation['behavioral_verification'] = 'mixed_checks_unresolved'
                evaluation['validation_scope'] = 'trusted_points_retained_advisory_points_unresolved'
            elif relations['passed']:
                evaluation['behavioral_verification'] = 'public_self_test_passed'
                evaluation['validation_scope'] = 'individual_public_relations_only'
            else:
                evaluation['behavioral_verification'] = 'unverified'
                evaluation['validation_scope'] = 'no_confirmed_relation_observation'
            if (inventory_file.is_file()
                    and inventory.get('selected_checks')==['complete_public_karnaugh_map']
                    and relations['assertions'] and all(row.get('repair_eligible') and row.get('status')=='passed'
                                                      for row in relations['assertions'])):
                evaluation['requires_candidate_review'] = False
    if static.passed and evaluation.get('verification') and not static.specification_conflicts:
        warnings=confirmed_width_diagnostics(static,verification,staged_candidate)
        evaluation['width_diagnostic_check_complete']=(static.frontend.get('status')=='parsed' and
            all(verification.stages.get(s) and verification.stages[s].passed for s in ('compile','elaborate')))
        if warnings:
            evaluation['confirmed_dut_diagnostics']=warnings
            if not (evaluation.get('failure') or {}).get('rtl_repair_allowed'):
                evaluation.update(passed=False,stop_reason='confirmed_dut_width_diagnostic',
                    requires_candidate_review=False,failure=dict(stage='elaborate',
                        category='elaboration_error',diagnostic_subtype='confirmed_width_or_index_warning',
                        failure_class='rtl',repair_target='rtl',
                        rtl_repair_allowed=True,diagnostics=warnings+[
                            'Diagnose these same-source AMD-confirmed width/index hazards against the public specification. '
                            'Preserve intentional semantics; do not blindly widen ports, delete behavior, or replace the design.'],
                        evidence_scope='same_candidate_native_and_amd_diagnostic'))
    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()
    structural_basis = {"schema": 2, "prompt_sha256": hashlib.sha256(task.prompt.encode()).hexdigest(),
                        "top": task.design_top, "part": part, "clock_period_ns": clock_period_ns,
                        "tools": asdict(tools) if tools is not None else None,
                        "compile_timeout": compile_timeout, "synthesis_timeout": synthesis_timeout,
                        "synthesis_policy": "delivery_gate" if defer_synthesis else "full"}
    evaluation["structural_key"] = fingerprint(structural_basis)
    evaluation["verification_key"] = fingerprint({**structural_basis,
        "test_sha256": hashlib.sha256(self_testbench_file.read_bytes()).hexdigest() if self_testbench_file else None,
        "test_repair_eligible": configured_test_authority,
        "simulation_timeout": simulation_timeout, "semantic_ir": semantic_ir, "accepted_plan": accepted_plan})
    evaluation["wall_time_seconds"] = round(time.monotonic() - started, 3)
    if defer_synthesis:
        evaluation["synthesis"] = {"status": "deferred", "passed": False,
                                   "reason": "delivery_gate_not_reached"}
    (run_dir / "evaluation.json").write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return evaluation


def complete_public_synthesis(
    *, evaluation: dict, task: PublicRTLTask, candidate_file: Path, run_dir: Path,
    tools: VivadoTools, part: str, clock_period_ns: float, synthesis_timeout: float,
    total_timeout: float, cache: dict,
) -> dict:
    """Delivery gate after existing public checks/reviews; cache successes in this run only.

    A missing or failed check is never promoted by synthesis. Cached evidence is
    tied to exact source bytes, top, target, clock constraints and tool metadata.
    """
    result = copy.deepcopy(evaluation)
    if not result.get("passed"):
        return result
    started = time.monotonic()
    run_dir.mkdir(parents=True, exist_ok=True)
    source_hash = hashlib.sha256(candidate_file.read_bytes()).hexdigest()
    if source_hash != result.get("candidate_sha256"):
        raise ValueError("Delivery synthesis candidate differs from public-check candidate")
    basis = {"schema": 1, "source_sha256": source_hash, "top": task.design_top,
             "part": part, "clock_name": detect_clock_name(candidate_file, "auto"),
             "clock_period_ns": clock_period_ns,
             "tools": {name: str(path) for name, path in asdict(tools).items()},
             "toolchain": vivado_tool_metadata(tools)}
    key = hashlib.sha256(json.dumps(basis, sort_keys=True, default=str).encode()).hexdigest()
    cached = cache.get(key) if total_timeout > 0 else None
    if cached is not None:
        evidence = copy.deepcopy(cached)
        reused = True
    else:
        verification = verify_rtl_synthesis(
            tools=tools, rtl_file=candidate_file, design_top=task.design_top,
            run_dir=run_dir, task_id=task.task_id, part=part, clock_name="auto",
            clock_period_ns=clock_period_ns, synthesis_timeout=synthesis_timeout,
            total_timeout=max(0.0, total_timeout),
        )
        failure = classify_failure(verification)
        evidence = {"verification": verification.to_dict(),
                    "failure": asdict(failure) if failure else None,
                    "artifact": str((run_dir / "result.json").resolve())}
        reused = False
        if verification.passed:
            cache[key] = copy.deepcopy(evidence)
    synth = evidence["verification"]
    result["verification"]["stages"]["synthesize"] = synth["stages"]["synthesize"]
    result["verification"].update(
        passed=synth["passed"], stop_reason="all_passed" if synth["passed"] else synth["stop_reason"],
        highest_stage="synthesize" if synth["passed"] else result["verification"]["highest_stage"],
        wall_time_seconds=result["verification"].get("wall_time_seconds", 0) + (0 if reused else synth["wall_time_seconds"]),
    )
    result.update(passed=synth["passed"], failure=evidence["failure"],
                  stop_reason="all_passed" if synth["passed"] else synth["stop_reason"])
    if evidence["failure"]:
        result["tool_diagnosis"] = evidence["failure"]
    result["synthesis"] = {"status": synth["stages"]["synthesize"]["status"],
                           "passed": synth["passed"], "cache_key": key, "reused": reused,
                           "basis": basis, "artifact": evidence["artifact"]}
    result["wall_time_seconds"] = result.get("wall_time_seconds", 0) + time.monotonic() - started
    record("delivery_synthesis", candidate_sha256=source_hash, cache_key=key,
           reused=reused, passed=synth["passed"], artifact=evidence["artifact"],
           elapsed_seconds=round(time.monotonic() - started, 3))
    (run_dir / "delivery_evidence.json").write_text(json.dumps(result["synthesis"], indent=2), encoding="utf-8")
    return result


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
