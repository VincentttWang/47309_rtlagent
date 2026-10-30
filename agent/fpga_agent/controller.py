from __future__ import annotations

import hashlib
import copy
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Protocol

from fpga_agent.candidate import CandidateLedger, deterministic_cleanup
from fpga_agent.candidate_review import retain_public_witnesses, replay_public_witnesses
from fpga_agent.deterministic_repair import apply_deterministic_repairs
from fpga_agent.evaluation import evaluate_public_candidate, complete_public_synthesis
from fpga_agent.knowledge import KnowledgeEntry, VivadoKnowledgeBase
from fpga_agent.models import VivadoTools
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.vivado_lint import lint_repair_guidance
from fpga_agent.rtl_edits import InvalidRepairEdit, executable_fingerprint
from fpga_agent.verification_evidence import retain_scenario_witnesses, repair_regression_points
from fpga_agent.test_scenarios import freeze_scenario_witness
from fpga_agent.counterexample_review import CounterexampleReviewBudget


@dataclass(frozen=True)
class RepairRequest:
    task: PublicRTLTask
    round_index: int
    candidate: str
    failure: dict
    static_issues: list[dict]
    knowledge: list[KnowledgeEntry]
    retry_index: int = 0
    remaining_seconds: float | None = None
    regenerate_from_spec: bool = False
    failure_repetition: int = 1
    force_reasoning: bool = False
    regeneration_reason: str | None = None
    retry_reason: str | None = None
    repair_scope: str = "local"
    public_counterexamples: tuple[str, ...] = ()
    initial_plan_invalidated: bool = False
    public_test_source: str | None = None
    repair_protocol: str = "complete_rtl"
    pending_verification: dict | None = None
    public_regression_points: tuple[dict, ...] = ()


class RepairProvider(Protocol):
    def repair(self, request: RepairRequest) -> str | None: ...


Evaluator = Callable[..., dict]


@dataclass(frozen=True)
class ControllerConfig:
    max_rounds: int = 3
    total_timeout_seconds: float = 900.0
    compile_timeout_seconds: float = 120.0
    simulation_timeout_seconds: float = 120.0
    synthesis_timeout_seconds: float = 600.0
    part: str = "xczu3eg-sbva484-1-e"
    clock_period_ns: float = 5.0
    max_duplicate_retries: int = 2
    synthesize_on_delivery: bool = False


STRUCTURAL_STATIC_CODES = {
    "mixed_assignment_drivers",
    "multiple_continuous_drivers",
    "generate_repeated_driver",
    "loop_index_out_of_range",
    "invalid_for_header",
    "declaration_after_statement",
    "ansi_port_redeclaration",
    "multiple_procedural_drivers",
    "procedural_net_output",
}
STRUCTURAL_DIAGNOSTIC_PATTERN = re.compile(
    r"VRFC\s+10-(?:9171|3823)|mixed concurrent and procedural assignments|"
    r"multiple concurrent drivers|might have multiple concurrent drivers|"
    r"VRFC\s+10-1280|procedural assignment to a non-register",
    flags=re.IGNORECASE,
)

DIRECT_REPAIR_CATEGORIES = {
    "compile_error",
    "elaboration_error",
    "interface_mismatch",
    "semantic_check_failed",
    "static_check_failed",
    "timescale_mismatch",
}


def _failure_signature(failure: dict, static_issues: list[dict]) -> tuple:
    """Identify repeated actionable failures without using task or answer data."""

    error_codes = tuple(
        sorted(
            str(issue.get("code", "unknown"))
            for issue in static_issues
            if issue.get("severity") == "error"
        )
    )
    messages = list(failure.get('diagnostics', []))
    if failure.get('category') in {'compile_error', 'elaboration_error'}:
        # Cascading errors and moving line numbers must not conceal an
        # unchanged compiler root cause. This controls edit SCOPE, not ranking.
        first = failure.get('first_causal_message') or next(
            (m for m in messages if 'ERROR' in str(m).upper()), None)
        if first:
            messages = [first]
    diagnostics = tuple(sorted({
        re.sub(r"\s+", " ", re.sub(r"\s*\[[^\]]*\.(?:sv|v):\d+\]", "", str(line))).strip()
        for line in messages
    })) if not error_codes else ()
    return (str(failure.get("category", "unknown")), error_codes, diagnostics)


CONCRETE_EVIDENCE = re.compile(
    r"(signal|SELFTEST_FAIL|expected|mismatch)\s*[:=]", re.IGNORECASE)


def _has_concrete_evidence(failure: dict) -> bool:
    """失败是否定位到了具体证据（信号 + 期望值/实际值）。

    只说"结果不对"、没有具体信号与取值的失败无法指导修复；把它送进修复轮
    只会消耗预算并可能把已经接近正确的候选改坏。可复现性由调用方的
    direct_failure_count（相同失败签名重复出现）另行判断。
    """
    for line in failure.get("diagnostics", []):
        if CONCRETE_EVIDENCE.search(str(line)):
            return True
    return False


def _is_direct_repair_failure(failure: dict) -> bool:
    category = str(failure.get("category", "unknown"))
    if category not in DIRECT_REPAIR_CATEGORIES:
        return False
    # 功能失配必须有具体证据才修；结构类失败（编译/elab）本身就是可定位的。
    if category == "functional_mismatch" and not _has_concrete_evidence(failure):
        return False
    return True


def _public_behavior_signature(failure: dict) -> tuple[str, ...]:
    """Identify an executed public assertion, ignoring a changed DUT value."""
    if failure.get("category") != "functional_mismatch":
        return ()
    return tuple(
        re.sub(r"\bactual\s*=\s*\S+", "actual=<dut>", str(line)).strip()
        for line in failure.get("diagnostics", [])
        if str(line).startswith("SELFTEST_FAIL")
    )


def _requires_clean_regeneration(failure: dict, static_issues: list[dict]) -> bool:
    if any(
        issue.get("severity") == "error"
        and issue.get("code") in STRUCTURAL_STATIC_CODES
        for issue in static_issues
    ):
        return True
    diagnostics = "\n".join(str(line) for line in failure.get("diagnostics", []))
    return bool(STRUCTURAL_DIAGNOSTIC_PATTERN.search(diagnostics))


def run_controller(
    *,
    task: PublicRTLTask,
    initial_candidate_file: Path,
    run_dir: Path,
    tools: VivadoTools,
    config: ControllerConfig,
    knowledge_base: VivadoKnowledgeBase,
    repair_provider: RepairProvider | None = None,
    evaluator: Evaluator = evaluate_public_candidate,
    semantic_ir: dict | None = None,
    self_testbench_file: Path | None = None,
    self_test_repair_eligible: bool = False,
    accepted_plan: dict | None = None,
    require_behavioral_verification: bool = False,
    test_recovery_provider=None,
    candidate_review_provider=None,
    counterexample_review_provider=None,
    test_feedback_provider=None,
    minimum_test_recovery_budget_seconds=0.0,
    public_interface_conflicts=None,
) -> dict:
    if config.max_rounds < 1:
        raise ValueError("max_rounds must be at least 1")
    if config.total_timeout_seconds <= 0:
        raise ValueError("total_timeout_seconds must be positive")
    if config.max_duplicate_retries < 0:
        raise ValueError("max_duplicate_retries cannot be negative")

    started = time.monotonic()
    # Custom evaluators retain their existing full-verification contract.
    deferred_synthesis = evaluator is evaluate_public_candidate
    synthesis_cache: dict = {}
    public_witnesses: list[dict] = []
    scenario_witnesses: set[tuple[str, str]] = set()
    run_dir.mkdir(parents=True, exist_ok=True)
    raw = initial_candidate_file.read_text(encoding="utf-8", errors="replace")
    cleanup = deterministic_cleanup(
        raw, task.design_top, prompt=task.prompt
    )
    (run_dir / "initial_cleanup.json").write_text(
        json.dumps(
            {"transformations": cleanup.transformations},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    ledger = CandidateLedger(run_dir)
    current_source = cleanup.source
    seen_hashes: set[str] = set()
    seen_executable: set[str] = set()
    attempts: list[dict] = []
    termination_reason = "max_rounds_reached"
    best_context: dict | None = None
    test_recovery_attempted = False
    initial_plan_invalidated = False
    pending_compiler_obligation = None
    supplementary_test: Path | None = None
    supplementary_cache: dict = {}
    counterexample_reviews = CounterexampleReviewBudget()

    def review_executed_failure(evaluation, candidate_path, evidence_dir, *, testbench=None, authoritative=None):
        cases = evaluation.get('advisory_relation_failures', [])
        if cases and not (evaluation.get('failure') or {}).get('rtl_repair_allowed'):
            # Reuse the existing failed-point reviewer, not a second review
            # pipeline or a vote over the combined suite. One component per
            # round, within the unchanged controller deadline/review ledger.
            from fpga_agent.verification_evidence import retained_failure_diagnostics
            # Resolve a still-failing known obligation before asking about a
            # different unconfirmed assertion. Authorization is checked below
            # against CURRENT candidate bytes, test bytes and observations.
            case = next((c for c in cases if retained_failure_diagnostics(c,scenario_witnesses)),cases[0])
            child_path = Path(case['testbench_file'])
            from fpga_agent.verification_evidence import scenario_observations
            child = dict(evaluation, advisory_relation_failures=[],
                advisory_counterexample=case,
                scenario_observations=scenario_observations(case['verification'], testbench=child_path, task=task),
                self_test=dict(status='advisory_failed', testbench_file=str(child_path), repair_eligible=False),
                verification=case['verification'], failure=None)
            child.pop('counterexample_review', None)
            checked = review_executed_failure(child, candidate_path,
                evidence_dir/('component_'+str(case['component'])+'_'+case.get('assertion','group')),
                                             testbench=child_path, authoritative=False)
            review = checked.get('counterexample_review', {})
            evaluation['relation_reviews'] = [dict(component=case['component'], assertion=case.get('assertion'), **review)]
            if review.get('status') == 'rtl_defect' and checked.get('failure'):
                checked['failure']['relation_obligations']=[
                    dict({key:row[key] for key in ('component','id','output','selection','expected_expression',
                        'input_history','expected_value','evidence_quote','point_id') if key in row},
                        authority_scope='independently_corroborated_executed_point_only')
                    for row in (evaluation.get('relation_evidence') or {}).get('assertions',[])
                    if row['component']==case['component'] and row['id']==case.get('assertion')]
                evaluation.update(passed=False, stop_reason='public_counterexample_conflict',
                    failure=checked['failure'], counterexample_review=review,
                    scenario_observations=checked['scenario_observations'])
            return evaluation
        testbench = self_testbench_file if testbench is None else testbench
        authoritative = self_test_repair_eligible if authoritative is None else authoritative
        evidence = evaluation.get("advisory_counterexample")
        if (not evidence or authoritative or testbench is None
                or (evaluation.get("self_test") or {}).get("status") != "advisory_failed"
                or evidence.get("candidate_sha256") != hashlib.sha256(candidate_path.read_bytes()).hexdigest()
                or evidence.get("test_sha256") != hashlib.sha256(testbench.read_bytes()).hexdigest()):
            return evaluation
        observations = evaluation.get('scenario_observations') or {}
        from fpga_agent.verification_evidence import retained_failure_diagnostics
        retained = retained_failure_diagnostics(evidence,scenario_witnesses,observations)
        if retained:
            failure = dict(evidence['failure'], diagnostics=retained,
                           rtl_repair_allowed=True, repair_target='rtl',
                           evidence_scope='retained_executed_public_witness')
            # The bundle adapter must carry this authorization just like a
            # fresh review, without inventing new votes or blessing siblings.
            review=dict(status='rtl_defect',reason='retained_bound_witness_still_fails',
                scope='retained_executed_public_witness',reused=True,
                candidate_sha256=evidence['candidate_sha256'],test_sha256=evidence['test_sha256'])
            return dict(evaluation, passed=False, stop_reason='public_counterexample_conflict',
                        failure=failure,counterexample_review=review)
        if counterexample_review_provider is None:
            return evaluation
        mapping_file = testbench.parent / 'public_matrix.json'
        if mapping_file.is_file():
            mapping = json.loads(mapping_file.read_text(encoding='utf-8'))
            evidence = dict(evidence, public_mapping_context={k:mapping[k] for k in
                ('mapping_basis','public_indices_verified','column_label','row_label',
                 'column_bits','row_bits','packed_order','mapping_obligation') if k in mapping})
        budget = config.total_timeout_seconds - (time.monotonic() - started)
        if budget < 20:
            return evaluation
        review = counterexample_reviews.review(counterexample_review_provider, evidence,
            testbench.read_bytes().decode("utf-8"), task.prompt, evidence_dir, min(60.0, budget / 3))
        evaluation["counterexample_review"] = review
        if review.get("status") == "rtl_defect" and review.get("diagnostics"):
            failure = dict(evidence["failure"])
            failure.update(diagnostics=list(failure.get("diagnostics", [])) + review["diagnostics"],
                           rtl_repair_allowed=True, repair_target="rtl",
                           evidence_scope="model_corroborated_public_witness_only")
            evaluation.update(passed=False, stop_reason="public_counterexample_conflict", failure=failure)
            # Do NOT promote the entire model test to repair_eligible or passed.
        return evaluation

    def execute_supplement(candidate_path, destination, arguments, *, confirm=True):
        """One immutable extra suite, cached by DUT/test bytes; never replace the primary."""
        budget = config.total_timeout_seconds - (time.monotonic() - started)
        key = (hashlib.sha256(candidate_path.read_bytes()).hexdigest(),
               hashlib.sha256(supplementary_test.read_bytes()).hexdigest())
        if key in supplementary_cache:
            return copy.deepcopy(supplementary_cache[key])
        if budget < 30:
            return {'status':'not_run', 'reason':'insufficient_supplementary_budget'}
        extra = evaluator(**dict(arguments, candidate_file=candidate_path, run_dir=destination,
            self_testbench_file=supplementary_test, self_test_repair_eligible=False,
            total_timeout=min(90.0, budget / 3)))
        if extra.get('feedback_scope') != 'public_agent' or not extra.get('repair_eligible'):
            raise RuntimeError('Rejected non-public supplementary feedback')
        if confirm:
            extra = review_executed_failure(extra, candidate_path, destination/'counterexample_review',
                testbench=supplementary_test, authoritative=False)
        supplementary_cache[key] = copy.deepcopy(extra)
        return extra

    def attach_supplement(evaluation, extra):
        evaluation['supplementary_verification'] = extra
        if not evaluation.get('failure'):
            failure = extra.get('failure') or {}
            if failure.get('rtl_repair_allowed') is True:
                evaluation['counterexample_review'] = extra.get('counterexample_review') or {
                    'status':'rtl_defect', 'scope':'retained_executed_public_witness'}
                evaluation.update(passed=False, stop_reason='public_counterexample_conflict',
                    failure=copy.deepcopy(failure), behavioral_verification='public_self_test_failed',
                    validation_scope='failed_public_checks')
            else:
                observations = extra.get('scenario_observations') or {}
                suite = hashlib.sha256(supplementary_test.read_bytes()).hexdigest()
                unresolved = any(s == suite and observations.get('points', {}).get(point) is not True
                                 for s, point in scenario_witnesses)
                if unresolved:
                    evaluation.update(passed=False, stop_reason='retained_evidence_unresolved',
                        failure={'stage':'public_verification','category':'verification_unavailable',
                            'rtl_repair_allowed':False,
                            'diagnostics':['A retained supplementary witness was not resolved; preserve the incumbent.']})
        return evaluation

    for round_index in range(config.max_rounds):
        remaining = config.total_timeout_seconds - (time.monotonic() - started)
        if remaining <= 0:
            termination_reason = "total_timeout"
            break

        source_hash = hashlib.sha256(current_source.encode("utf-8")).hexdigest()
        if source_hash in seen_hashes or executable_fingerprint(current_source) in seen_executable:
            termination_reason = "duplicate_candidate"
            break
        seen_hashes.add(source_hash)
        seen_executable.add(executable_fingerprint(current_source))

        input_dir = run_dir / "controller_inputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        candidate_path = input_dir / f"round_{round_index:02d}.sv"
        candidate_path.write_text(current_source, encoding="utf-8")
        round_dir = run_dir / "rounds" / f"round_{round_index:02d}"
        evaluation_arguments = dict(
            task=task,
            candidate_file=candidate_path,
            run_dir=round_dir,
            tools=tools,
            part=config.part,
            clock_period_ns=config.clock_period_ns,
            compile_timeout=config.compile_timeout_seconds,
            simulation_timeout=config.simulation_timeout_seconds,
            synthesis_timeout=config.synthesis_timeout_seconds,
            total_timeout=remaining,
            self_testbench_file=self_testbench_file,
            self_test_repair_eligible=self_test_repair_eligible,
        )
        if semantic_ir is not None:
            evaluation_arguments["semantic_ir"] = semantic_ir
        if accepted_plan is not None:
            evaluation_arguments["accepted_plan"] = accepted_plan
        if public_interface_conflicts:
            evaluation_arguments['public_interface_conflicts'] = public_interface_conflicts
        if deferred_synthesis:
            evaluation_arguments["defer_synthesis"] = True
        evaluation = evaluator(**evaluation_arguments)
        if evaluation.get("feedback_scope") != "public_agent" or not evaluation.get(
            "repair_eligible"
        ):
            raise RuntimeError(
                "Controller rejected non-public evaluation feedback. Reference RTL, "
                "official testbenches, mismatch counts, and private expected values "
                "may only be used after the agent has finished."
            )
        if pending_compiler_obligation:
            compiled = ((evaluation.get('verification') or {}).get('stages') or {}).get('compile', {})
            evaluation['diagnostic_edit_recheck'] = dict(pending_compiler_obligation,
                evaluated_sha256=source_hash,
                status='rechecked_on_edited_source' if compiled.get('status') in {'passed', 'failed'}
                       else 'blocked_before_amd_compile')
            if compiled.get('status') in {'passed', 'failed'}:
                pending_compiler_obligation = None
        evaluation = review_executed_failure(evaluation, candidate_path, round_dir / "counterexample_review")
        if supplementary_test is not None and evaluation.get('static_check', {}).get('passed') and not evaluation.get('failure'):
            evaluation = attach_supplement(evaluation, execute_supplement(
                candidate_path, round_dir/'supplementary_execution', evaluation_arguments))
        # Same post-generation check for direct and planned candidates. A
        # model objection is fallible public semantic feedback, not a simulator
        # mismatch. Executed authoritative public passes are not overridden.
        if (candidate_review_provider is not None
                and evaluation.get("static_check", {}).get("passed")
                and (evaluation.get("failure") or {}).get("rtl_repair_allowed") is not False
                and evaluation.get("requires_candidate_review",
                    evaluation.get("behavioral_verification") != "public_self_test_passed")
                and not evaluation.get("counterexample_review")
                and (evaluation.get("self_test") or {}).get("status") != "invalid_discarded"
                and evaluation.get("stop_reason") not in ("compile_failed", "elaborate_failed")):
            review_budget = config.total_timeout_seconds - (time.monotonic() - started)
            if review_budget > 5:
                review = candidate_review_provider(current_source, accepted_plan,
                    round_dir / "candidate_semantic_review", min(180.0, review_budget / 2))
                evaluation["candidate_semantic_review"] = review
                proposed = review.get('proposed_testbench_file')
                if proposed and supplementary_test is None:
                    proposed = freeze_scenario_witness(proposed, task, round_dir/'retained_review_witness')
                    if proposed is None:
                        evaluation['supplementary_proposal_status'] = 'rejected_not_framework_bound'
                    elif self_testbench_file is not None and proposed.read_bytes() == self_testbench_file.read_bytes():
                        proposed = None
                        evaluation['supplementary_proposal_status'] = 'duplicate_primary_not_reexecuted'
                if (proposed and supplementary_test is None
                        and review.get('status') != 'grounded_model_conflict'
                        and not evaluation.get('failure')):
                    # Reuse the existing scenario renderer / AMD evaluator /
                    # failed-witness confirmation path. No second test-generator
                    # call and no trust upgrade for candidate-visible expectations.
                    if self_testbench_file is None:
                        self_testbench_file, self_test_repair_eligible = Path(proposed), False
                        evaluation_arguments.update(self_testbench_file=self_testbench_file,
                            self_test_repair_eligible=False,run_dir=round_dir/'review_witness_execution',
                            total_timeout=max(0.0,config.total_timeout_seconds-(time.monotonic()-started)))
                        evaluation = evaluator(**evaluation_arguments)
                        if evaluation.get('feedback_scope') != 'public_agent' or not evaluation.get('repair_eligible'):
                            raise RuntimeError('Rejected non-public review witness execution')
                        evaluation['candidate_semantic_review'] = review
                        evaluation = review_executed_failure(evaluation,candidate_path,round_dir/'counterexample_review')
                    else:
                        supplementary_test = Path(proposed)
                        evaluation = attach_supplement(evaluation, execute_supplement(
                            candidate_path, round_dir/'supplementary_execution', evaluation_arguments))
                if review.get("status") == "grounded_model_conflict" and review.get("diagnostics"):
                    # Preserve executed public failures when available; the
                    # witness supplements them rather than replacing them.
                    if evaluation.get("failure") and evaluation.get("stop_reason") != "behavior_unverified":
                        evaluation["failure"] = dict(evaluation["failure"])
                        evaluation["failure"]["diagnostics"] = list(evaluation["failure"].get("diagnostics", [])) + review["diagnostics"]
                    else:
                        evaluation.update(passed=False, stop_reason="semantic_review_conflict",
                            failure={"stage": "public_model_review", "category": "semantic_check_failed",
                                     "diagnostics": review["diagnostics"]})
                    (round_dir / "evaluation.json").write_text(
                        json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
        if ((evaluation.get("passed") or evaluation.get("stop_reason") == "behavior_unverified")
                and require_behavioral_verification
                and evaluation.get("behavioral_verification") != "public_self_test_passed"):
            # Missing/invalid tests are not DUT defects. Recover the public test
            # under the same deadline, without passing candidate/scorer data.
            recovery = None
            if test_recovery_provider is not None and not test_recovery_attempted:
                test_recovery_attempted = True
                recovery_records = []
                # A valid advisory pass needs the independent candidate review
                # above, not another attempt to certify the same model oracle.
                recovery_slots = 0 if evaluation.get("behavioral_verification") == "advisory_checks_passed" else 2
                evaluated_test_sources=set()
                if (evaluation.get('counterexample_review',{}).get('status')=='unknown'
                        and self_testbench_file and Path(self_testbench_file).is_file()):
                    evaluated_test_sources.add(Path(self_testbench_file).read_bytes())
                for recovery_index in range(recovery_slots):
                    recovery_budget = config.total_timeout_seconds - (time.monotonic() - started)
                    if recovery_budget < max(5.0, minimum_test_recovery_budget_seconds):
                        recovery_records.append({"attempt": recovery_index+1,
                            "accepted": False, "reason": "insufficient_budget_for_test_generation_and_review"})
                        break
                    recovery_dir = round_dir / "test_recovery" / f"attempt_{recovery_index+1:02d}"
                    try:
                        if test_feedback_provider is not None:
                            test_feedback_provider(evaluation)
                        # Reserve time for execution/RTL repair rather than
                        # letting repeated reviewer failures consume the run.
                        recovery = test_recovery_provider(recovery_dir, min(180.0, recovery_budget / 2))
                        recovery_records.append({"attempt": recovery_index+1,
                                                 "accepted": bool(recovery and recovery[0]),
                                                 "repair_eligible": bool(recovery and recovery[1])})
                    except (TimeoutError, ValueError, OSError) as error:
                        recovery_records.append({"attempt": recovery_index+1,
                                                 "error": type(error).__name__, "message": str(error)})
                    if not recovery or not recovery[0]:
                        # Read only the generator's own bounded result, not a
                        # model verdict. Permanent lack of capability cannot
                        # improve by repeating the identical recovery request.
                        metadata_file = recovery_dir / 'result.json'
                        try:
                            metadata = (json.loads(metadata_file.read_text(encoding='utf-8'))
                                        if metadata_file.is_file() and metadata_file.stat().st_size <= 65536 else {})
                        except (OSError, ValueError, TypeError):
                            metadata = {}
                        if (isinstance(metadata,dict) and metadata.get('accepted') is False
                                and metadata.get('retryable') is False
                                and metadata.get('source') in {'deterministic_only','public_interface_guard'}):
                            recovery_records[-1].update(retryable=False,
                                reason=metadata.get('reason'),next_action='stop_nonretryable_test_recovery')
                            break
                    if recovery and recovery[0]:
                        self_testbench_file, self_test_repair_eligible = recovery
                        recovered_source=Path(self_testbench_file).read_bytes()
                        if recovered_source in evaluated_test_sources:
                            recovery_records[-1].update(next_action='stop_identical_test_recovery',
                                reason='unchanged_candidate_and_identical_executed_test; no new evidence')
                            break
                        evaluation_arguments.update(
                            self_testbench_file=self_testbench_file,
                            self_test_repair_eligible=self_test_repair_eligible,
                            run_dir=recovery_dir / "evaluation",
                            total_timeout=max(0, config.total_timeout_seconds - (time.monotonic() - started)))
                        evaluation = evaluator(**evaluation_arguments)
                        if evaluation.get("feedback_scope") != "public_agent" or not evaluation.get("repair_eligible"):
                            raise RuntimeError("Controller rejected non-public recovered test feedback")
                        evaluation = review_executed_failure(evaluation, candidate_path,
                                                            recovery_dir / "counterexample_review")
                        if evaluation.get('counterexample_review',{}).get('status')=='unknown':
                            evaluated_test_sources.add(recovered_source)
                        if (evaluation.get("behavioral_verification") == "public_self_test_passed"
                                or evaluation.get("failure")):
                            break
                        recovery = None
                (round_dir / "test_recovery_attempts.json").write_text(
                    json.dumps(recovery_records, ensure_ascii=False, indent=2), encoding="utf-8")
            if ((evaluation.get("passed") or evaluation.get("stop_reason") == "behavior_unverified")
                    and evaluation.get("behavioral_verification") != "public_self_test_passed"):
                evaluation = dict(evaluation, passed=False, stop_reason="behavior_unverified")
                (round_dir / "evaluation.json").write_text(
                    json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
        # Primary-test recovery may replace its evaluation, not the independent
        # fixed supplement. Restore cached observations instead of losing them.
        if (supplementary_test is not None and 'supplementary_verification' not in evaluation
                and evaluation.get('static_check', {}).get('passed') and not evaluation.get('failure')):
            evaluation = attach_supplement(evaluation, execute_supplement(
                candidate_path, round_dir/'supplementary_execution', evaluation_arguments))
        if deferred_synthesis and not config.synthesize_on_delivery:
            evaluation["synthesis"] = {"status": "not_run", "passed": False,
                                       "reason": "disabled_by_configuration"}
        if deferred_synthesis and config.synthesize_on_delivery and evaluation.get("passed"):
            evaluation = complete_public_synthesis(
                evaluation=evaluation, task=task, candidate_file=candidate_path,
                run_dir=round_dir / "delivery_synthesis", tools=tools, part=config.part,
                clock_period_ns=config.clock_period_ns,
                synthesis_timeout=config.synthesis_timeout_seconds,
                total_timeout=max(0.0, config.total_timeout_seconds - (time.monotonic() - started)),
                cache=synthesis_cache,
            )
        # Persist the final gate verdict, never a provisional fast-check pass.
        if deferred_synthesis:
            (round_dir / "evaluation.json").write_text(
                json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
        retain_public_witnesses(evaluation.get('candidate_semantic_review') or {}, current_source,
                                task, public_witnesses)
        evaluation['public_witness_replay'] = replay_public_witnesses(current_source, task, public_witnesses)
        scenario_points = retain_scenario_witnesses(evaluation, scenario_witnesses)
        for observations in evaluation.get('relation_scenario_executions', []):
            replay=retain_scenario_witnesses({'scenario_observations':observations},scenario_witnesses)
            for status in ('passed','failed'):
                scenario_points[status].extend(replay[status])
        if ledger.best_round is not None and scenario_witnesses:
            incumbent_path=run_dir/'rounds'/f'round_{ledger.best_round:02d}'/'evaluation.json'
            if incumbent_path.is_file():
                incumbent_evaluation=json.loads(incumbent_path.read_text(encoding='utf-8'))
                for observations in [incumbent_evaluation.get('scenario_observations', {})]+incumbent_evaluation.get('relation_scenario_executions', []):
                    ledger.refresh_executed_witnesses(ledger.best_round,
                        retain_scenario_witnesses({'scenario_observations':observations},scenario_witnesses))
        if supplementary_test is not None:
            extra = evaluation.get('supplementary_verification') or {}
            extra_points = retain_scenario_witnesses(extra, scenario_witnesses)
            for status in ('passed', 'failed'):
                scenario_points[status].extend(extra_points[status])
            if ledger.best_round is not None:
                incumbent = next(item for item in ledger.records if item.round_index == ledger.best_round)
                if incumbent.sha256 != hashlib.sha256(candidate_path.read_bytes()).hexdigest():
                    incumbent_extra = execute_supplement(Path(incumbent.candidate_file),
                        round_dir/'incumbent_supplementary_replay', evaluation_arguments, confirm=False)
                    ledger.refresh_executed_witnesses(incumbent.round_index,
                        retain_scenario_witnesses(incumbent_extra, scenario_witnesses))
        for status in ('passed', 'failed'):
            evaluation['public_witness_replay'][status].extend(scenario_points[status])
        if ledger.best_round is not None and public_witnesses:
            incumbent = next(item for item in ledger.records if item.round_index == ledger.best_round)
            ledger.refresh_public_witnesses(incumbent.round_index, replay_public_witnesses(
                Path(incumbent.candidate_file).read_text(encoding='utf-8'), task, public_witnesses))
        (round_dir / 'public_witness_replay.json').write_text(json.dumps({
            'witnesses': public_witnesses, 'result': evaluation['public_witness_replay']}, indent=2), encoding='utf-8')
        (round_dir / 'evaluation.json').write_text(json.dumps(evaluation, ensure_ascii=False, indent=2), encoding='utf-8')
        record = ledger.record(
            round_index=round_index,
            origin="initial" if round_index == 0 else "repair",
            candidate_file=round_dir / "candidate.sv",
            evaluation=evaluation,
        )
        if record.passed:
            failure = None
            knowledge: list[KnowledgeEntry] = []
        else:
            static_errors = [
                issue
                for issue in evaluation["static_check"].get("issues", [])
                if issue.get("severity") == "error"
            ]
            static_category = (
                "semantic_check_failed"
                if any(
                    str(issue.get("code", "")).startswith("semantic_")
                    for issue in static_errors
                )
                else "static_check_failed"
            )
            failure = evaluation.get("failure") or {
                "stage": "static",
                "category": static_category,
                "diagnostics": [
                    issue["message"]
                    for issue in static_errors
                ],
            }
            if evaluation.get("stop_reason") == "behavior_unverified" and not evaluation.get("failure"):
                failure = {
                    "stage": "public_verification", "category": "verification_unavailable",
                    "rtl_repair_allowed": False,
                    "diagnostics": ["No reliable public behavioral verdict; no DUT defect established."],
                }
            if (evaluation.get("lint") or {}).get("status") == "completed":
                failure = dict(failure, supplementary_lint=lint_repair_guidance(
                    evaluation["lint"].get("findings", [])))
            static_diagnostics = [
                f"{issue['code']}: {issue['message']}"
                for issue in evaluation["static_check"].get("issues", [])
            ]
            knowledge = knowledge_base.retrieve(
                category=failure["category"],
                diagnostics=failure.get("diagnostics", []) + static_diagnostics,
            )
        attempt = {
            "round_index": round_index,
            "rank": record.rank,
            "quality_score": record.quality_score,
            "mismatch_count": record.mismatch_count,
            "mismatch_total": record.mismatch_total,
            "mismatch_ratio": record.mismatch_ratio,
            "passed": record.passed,
            "behavioral_verification": evaluation.get("behavioral_verification", "unverified"),
            "stop_reason": record.stop_reason,
            "failure": failure,
            "static_issues": evaluation["static_check"].get("issues", []),
            "knowledge": [asdict(entry) for entry in knowledge],
            "verification_key": record.verification_key,
            "candidate_comparison": record.comparison_reason,
            "synthesis": evaluation.get("synthesis"),
        }
        became_best = ledger.best_round == round_index
        attempt["became_best"] = became_best
        if became_best:
            best_context = {
                "round_index": round_index,
                "source": current_source,
                "failure": failure,
                "static_issues": evaluation["static_check"].get("issues", []),
                "knowledge": knowledge,
                "regression_points": repair_regression_points(evaluation, task),
            }
        attempts.append(attempt)

        if evaluation.get("stop_reason") == "behavior_unverified":
            # Recover the test above, not the design. Missing/disputed test
            # evidence establishes no DUT defect, even with spare time.
            attempt["verification_recovery"] = {
                "dut_defect_claimed": False, "rtl_regeneration_allowed": False,
                "reason": "unavailable_test_is_not_a_design_counterexample"}
            termination_reason = "behavior_unverified"
            attempt["next_action"] = "stop_behavior_unverified"
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2), encoding="utf-8")
            break
        if record.passed:
            # A new suite may pass while failing to resolve retained evidence.
            # Do not announce success for a candidate the ledger did not select.
            delivered = ledger.best_round == record.round_index
            termination_reason = "passed" if delivered else "retained_evidence_unresolved"
            attempt["next_action"] = "stop_" + termination_reason
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            break
        if failure and failure.get("rtl_repair_allowed") is False:
            # Preserve the candidate and exact public evidence. Never turn a
            # license/crash/missing verdict into a speculative model RTL edit.
            termination_reason = ('specification_conflict' if failure.get('category') == 'specification_conflict'
                                  else "non_rtl_failure")
            attempt["next_action"] = "stop_non_rtl_failure"
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2), encoding="utf-8")
            break
        if "timeout" in record.stop_reason:
            termination_reason = "total_or_stage_timeout"
            attempt["next_action"] = "stop_timeout"
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            break
        if round_index + 1 >= config.max_rounds:
            termination_reason = "max_rounds_reached"
            attempt["next_action"] = "stop_max_rounds"
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            break

        if best_context is None:
            raise RuntimeError("Candidate ledger did not establish a best context")
        current_static_issues = evaluation["static_check"].get("issues", [])
        current_structural_failure = _requires_clean_regeneration(
            failure, current_static_issues
        )
        current_direct_failure = _is_direct_repair_failure(failure)
        selected_context = (
            {
                "round_index": round_index,
                "source": current_source,
                "failure": failure,
                "static_issues": current_static_issues,
                "knowledge": knowledge,
                "regression_points": repair_regression_points(evaluation, task),
            }
            if (current_structural_failure or current_direct_failure
                or record.comparison_reason in {"incomparable_preserve_incumbent", "same_suite_equal_preserve_incumbent"})
            else best_context
        )
        repair_base_round = int(selected_context["round_index"])
        attempt["repair_base_round"] = repair_base_round
        attempt["rolled_back"] = repair_base_round != round_index
        repair_source = str(selected_context["source"])
        repair_failure = dict(selected_context["failure"])
        repair_static_issues = list(selected_context["static_issues"])
        repair_knowledge = list(selected_context["knowledge"])
        regression_points = selected_context['regression_points']
        attempt['public_regression_points'] = regression_points

        structural_failure = _requires_clean_regeneration(
            repair_failure, repair_static_issues
        )
        structural_failure_count = sum(
            1
            for previous in attempts
            if previous.get("failure")
            and _requires_clean_regeneration(
                dict(previous["failure"]),
                list(previous.get("static_issues", [])),
            )
        )
        clean_regeneration_requested = (
            structural_failure and structural_failure_count >= 2
        )
        repair_signature = _failure_signature(
            repair_failure, repair_static_issues
        )
        direct_failure = _is_direct_repair_failure(repair_failure)
        direct_failure_count = sum(
            1
            for previous in attempts
            if previous.get("failure")
            and _failure_signature(
                dict(previous["failure"]),
                list(previous.get("static_issues", [])),
            )
            == repair_signature
        )
        repeated_direct_failure = direct_failure and direct_failure_count >= 2
        functional_plateau_count = sum(
            1
            for previous in attempts
            if (previous.get("failure") or {}).get("category")
            == "functional_mismatch"
            and (
                bool(_public_behavior_signature(failure))
                    and previous.get("verification_key") == record.verification_key
                    and _public_behavior_signature(previous["failure"])
                    == _public_behavior_signature(failure)
            )
        )
        repeated_functional_plateau = bool(
            failure.get("category") == "functional_mismatch"
            and functional_plateau_count >= 2
        )
        public_counterexamples = tuple(dict.fromkeys(
            str(line)[:512]
            for previous in attempts
            if (previous.get("failure") or {}).get("category") == "functional_mismatch"
            and previous.get("verification_key") == record.verification_key
            for line in previous["failure"].get("diagnostics", [])
            if str(line).startswith("SELFTEST_FAIL")
        ))[-8:]
        public_failure_count = sum(bool(_public_behavior_signature(previous.get("failure") or {}))
                                   for previous in attempts
                                   if previous.get("verification_key") == record.verification_key)
        repeated_public_failure = bool(_public_behavior_signature(failure) and public_failure_count >= 2)

        deterministic = apply_deterministic_repairs(
            repair_source,
            failure=repair_failure,
            static_issues=repair_static_issues,
            public_prompt=task.prompt,
            design_top=task.design_top,
        )
        deterministic_changed = bool(deterministic and deterministic.changed)
        clean_regeneration = clean_regeneration_requested and not deterministic_changed
        attempt["structural_failure"] = structural_failure
        attempt["clean_regeneration_requested"] = clean_regeneration_requested
        attempt["clean_regeneration"] = clean_regeneration
        attempt["structural_failure_count"] = structural_failure_count
        attempt["direct_repair_failure"] = direct_failure
        attempt["direct_failure_count"] = direct_failure_count
        attempt["planning_escalation_requested"] = repeated_direct_failure or repeated_functional_plateau or repeated_public_failure
        attempt["public_counterexamples"] = list(public_counterexamples)
        attempt["functional_plateau_count"] = functional_plateau_count
        attempt["functional_plateau"] = repeated_functional_plateau
        deterministic_metadata = {
            "base_round": repair_base_round,
            "changed": deterministic_changed,
            "public_rebuild": bool(deterministic and deterministic.public_rebuild),
            "transformations": list(deterministic.transformations)
            if deterministic
            else [],
            "clean_regeneration_deferred": (
                clean_regeneration_requested and deterministic_changed
            ),
            "skipped_for_multiple_static_errors": False,
        }
        (round_dir / "deterministic_repair.json").write_text(
            json.dumps(deterministic_metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if deterministic and deterministic.changed:
            deterministic_hash = hashlib.sha256(
                deterministic.source.encode("utf-8")
            ).hexdigest()
            if deterministic_hash not in seen_hashes and executable_fingerprint(deterministic.source) not in seen_executable:
                if deterministic.public_rebuild:
                    # A complete realization of public behavior must not be
                    # rejected by stale private names/equations from a proposal.
                    accepted_plan, semantic_ir = None, None
                    initial_plan_invalidated = True
                    attempt['initial_plan_invalidated'] = True
                (round_dir / "deterministic_repair.sv").write_text(
                    deterministic.source, encoding="utf-8"
                )
                current_source = deterministic.source
                attempt["next_action"] = "deterministic_repair"
                (round_dir / "repair_context.json").write_text(
                    json.dumps(attempt, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                continue
            deterministic_metadata["changed_but_duplicate"] = True
            (round_dir / "deterministic_repair.json").write_text(
                json.dumps(deterministic_metadata, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        if repair_provider is None:
            termination_reason = "repair_provider_not_configured"
            attempt["next_action"] = "stop_no_repair_provider"
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            break

        duplicate_retries: list[dict] = []
        preflight_retries: list[dict] = []
        next_source: str | None = None
        retry_source = repair_source
        retry_failure = repair_failure
        retry_static_issues = repair_static_issues
        retry_knowledge = repair_knowledge
        retry_reason: str | None = None
        invalid_edit_retries = []
        diagnostic_edit = repair_failure.get("category") in {"compile_error", "elaboration_error"} and not clean_regeneration
        attempt["repair_protocol"] = "diagnostic_edit" if diagnostic_edit else "complete_rtl"
        if diagnostic_edit:
            attempt["planning_escalation_requested"] = False
        pending_verification = ({"origin_sha256": hashlib.sha256(repair_source.encode()).hexdigest(),
            "stage": repair_failure.get("stage"), "diagnostics": list(repair_failure.get("diagnostics", [])),
            "status": "historical_diagnostic_not_rechecked_on_edited_source"} if diagnostic_edit
            else pending_compiler_obligation)
        for retry_index in range(config.max_duplicate_retries + 1):
            remaining_for_repair = config.total_timeout_seconds - (
                time.monotonic() - started
            )
            if remaining_for_repair <= 0:
                termination_reason = "total_timeout"
                break
            try:
                duplicate_recovery = (
                    retry_index > 0
                    and retry_reason != "preflight_static_failure"
                )
                # A repeated local diagnostic is not evidence that the whole
                # architecture is wrong. Retain the source even on an exact
                # duplicate retry; escalate the affected edit scope instead.
                semantic_duplicate = (duplicate_recovery and retry_index >= 2
                    and retry_failure.get("category") == "semantic_check_failed")
                regenerate_from_spec = clean_regeneration or (duplicate_recovery and not direct_failure) or semantic_duplicate or (repeated_functional_plateau and bool(_public_behavior_signature(failure)))
                if regenerate_from_spec and retry_failure.get("category") in {"functional_mismatch", "semantic_check_failed"}:
                    initial_plan_invalidated = True
                    # Do not omit stale context in the model prompt only to
                    # enforce it again in subsequent candidate preflight.
                    accepted_plan, semantic_ir = None, None
                attempt["initial_plan_invalidated"] = initial_plan_invalidated
                local_repetition = max(direct_failure_count, 1 + retry_index)
                repair_scope = (
                    "design" if regenerate_from_spec else
                    "block" if direct_failure and local_repetition >= 3 else
                    "targeted" if direct_failure and local_repetition >= 2 else "local"
                )
                if diagnostic_edit:
                    repair_scope = "local" if retry_index == 0 and direct_failure_count <= 1 else "block"
                attempt["repair_scope"] = repair_scope
                regeneration_reason = (
                    "preflight_static_failure"
                    if retry_reason == "preflight_static_failure"
                    else "structural_failure"
                    if clean_regeneration
                    else "duplicate_candidate"
                    if duplicate_recovery
                    else "repeated_direct_failure"
                    if repeated_direct_failure
                    else "repeated_functional_plateau"
                    if repeated_functional_plateau
                    else None
                )
                repaired = repair_provider.repair(
                    RepairRequest(
                        task=task,
                        round_index=round_index,
                        candidate=retry_source,
                        failure=retry_failure,
                        static_issues=retry_static_issues,
                        knowledge=retry_knowledge,
                        retry_index=retry_index,
                        remaining_seconds=remaining_for_repair,
                        regenerate_from_spec=regenerate_from_spec,
                        failure_repetition=max(
                            1, structural_failure_count, direct_failure_count
                        ),
                        force_reasoning=(
                            not diagnostic_edit and retry_reason != "preflight_static_failure"
                            and (
                                duplicate_recovery
                                or repeated_direct_failure
                                or repeated_functional_plateau
                                or repeated_public_failure
                            )
                        ),
                        regeneration_reason=regeneration_reason,
                        retry_reason=retry_reason,
                        repair_scope=repair_scope,
                        repair_protocol="diagnostic_edit" if diagnostic_edit else "complete_rtl",
                        pending_verification=pending_verification,
                        public_counterexamples=public_counterexamples,
                        public_regression_points=tuple(regression_points),
                        initial_plan_invalidated=initial_plan_invalidated,
                        public_test_source=(self_testbench_file.read_text(encoding="utf-8", errors="replace")[:16000]
                            if self_test_repair_eligible and self_testbench_file is not None
                            and not repair_failure.get('relation_obligations')
                            and self_testbench_file.is_file()
                            and retry_failure.get("category") == "functional_mismatch" else None),
                    )
                )
            except InvalidRepairEdit as error:
                # No changed RTL exists yet. Recover the edit representation
                # within the existing retry/deadline limits; never recompile it
                # or present an edit-container error as a new RTL diagnostic.
                invalid_edit_retries.append({"retry_index": retry_index, "error": str(error)})
                retry_reason = "invalid_edit"
                retry_failure = dict(retry_failure, edit_feedback=str(error))
                continue
            except TimeoutError as error:
                elapsed_after_timeout = time.monotonic() - started
                termination_reason = (
                    "total_timeout"
                    if elapsed_after_timeout >= config.total_timeout_seconds
                    else "model_timeout"
                )
                attempt["model_timeout"] = {
                    "retry_index": retry_index,
                    "error_type": type(error).__name__,
                    "error_message": str(error),
                    "elapsed_seconds": round(elapsed_after_timeout, 3),
                }
                break
            if repaired is None:
                termination_reason = "repair_provider_declined"
                break
            cleaned = deterministic_cleanup(
                repaired,
                task.design_top,
                prompt=task.prompt,
            ).source
            preflight = check_candidate(
                cleaned,
                task.prompt,
                task.design_top,
                semantic_ir=semantic_ir,
                check_reset_contract=True,
                accepted_plan=accepted_plan,
                public_interface_conflicts=public_interface_conflicts,
            )
            preflight_errors = [
                issue
                for issue in preflight.to_dict().get("issues", [])
                if issue.get("severity") == "error"
            ]
            preflight_repair = apply_deterministic_repairs(
                cleaned,
                failure={
                    "stage": "static",
                    "category": "static_check_failed",
                    "diagnostics": [],
                },
                static_issues=preflight_errors,
            )
            preflight_metadata = {
                "before": preflight.to_dict(),
                "changed": preflight_repair.changed,
                "transformations": list(preflight_repair.transformations),
            }
            after_preflight = preflight
            if preflight_repair.changed:
                cleaned = preflight_repair.source
                after_preflight = check_candidate(
                    cleaned,
                    task.prompt,
                    task.design_top,
                    semantic_ir=semantic_ir,
                    check_reset_contract=True,
                    accepted_plan=accepted_plan,
                    public_interface_conflicts=public_interface_conflicts,
                )
                preflight_metadata["after"] = after_preflight.to_dict()
                preflight_source_file = (
                    round_dir
                    / f"model_repair_preflight_retry_{retry_index:02d}.sv"
                )
                preflight_source_file.write_text(cleaned, encoding="utf-8")
            unresolved_preflight_errors = [
                issue
                for issue in after_preflight.to_dict().get("issues", [])
                if issue.get("severity") == "error"
            ]
            preflight_metadata["unresolved_errors"] = unresolved_preflight_errors
            preflight_json = json.dumps(
                preflight_metadata, ensure_ascii=False, indent=2
            )
            (
                round_dir
                / f"model_repair_preflight_retry_{retry_index:02d}.json"
            ).write_text(preflight_json, encoding="utf-8")
            (round_dir / "model_repair_preflight.json").write_text(
                preflight_json, encoding="utf-8"
            )
            # An applied diagnostic edit is a new candidate. Evaluate it once
            # before asking for more edits; otherwise stale compiler feedback
            # can repeatedly undo a change without ever testing that source.
            if unresolved_preflight_errors and not diagnostic_edit and retry_index < config.max_duplicate_retries:
                preflight_retries.append(
                    {
                        "retry_index": retry_index,
                        "issues": unresolved_preflight_errors,
                    }
                )
                retry_source = cleaned
                retry_failure = {
                    "stage": "static",
                    "category": "static_check_failed",
                    "diagnostics": [
                        issue["message"] for issue in unresolved_preflight_errors
                    ],
                }
                retry_static_issues = unresolved_preflight_errors
                retry_knowledge = knowledge_base.retrieve(
                    category="static_check_failed",
                    diagnostics=[
                        f"{issue['code']}: {issue['message']}"
                        for issue in unresolved_preflight_errors
                    ],
                )
                retry_reason = "preflight_static_failure"
                continue
            repaired_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
            if repaired_hash not in seen_hashes and executable_fingerprint(cleaned) not in seen_executable:
                next_source = cleaned
                break
            duplicate_retries.append(
                {"retry_index": retry_index, "sha256": repaired_hash,
                 "reason": "already_evaluated_executable_tokens"}
            )
            retry_reason = "duplicate_candidate"
            retry_failure = dict(retry_failure, edit_feedback=
                "The last replacement reproduces an already evaluated executable candidate. "
                "Do not undo the prior edit and reintroduce its unresolved problem. "
                "Address current preflight errors and the historical pending compiler obligation together; "
                "only recompilation can establish whether the historical diagnostic is resolved.")
            retry_failure['rejected_candidate_sha256'] = repaired_hash

        attempt["duplicate_retries"] = duplicate_retries
        attempt["preflight_retries"] = preflight_retries
        attempt["invalid_edit_retries"] = invalid_edit_retries
        if next_source is None:
            if termination_reason not in {
                "total_timeout",
                "model_timeout",
                "repair_provider_declined",
            }:
                termination_reason = ("invalid_edit_retries_exhausted" if invalid_edit_retries
                                      and retry_reason == "invalid_edit" else "duplicate_candidate_retries_exhausted")
            attempt["next_action"] = "stop_" + termination_reason
            (round_dir / "repair_context.json").write_text(
                json.dumps(attempt, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            break
        current_source = next_source
        if pending_verification:
            pending_compiler_obligation = dict(pending_verification)
        attempt["next_action"] = "model_repair"
        (round_dir / "repair_context.json").write_text(
            json.dumps(attempt, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    result = {
        "task_id": task.task_id,
        "passed": next((item.passed for item in ledger.records if item.round_index == ledger.best_round), False),
        "termination_reason": termination_reason,
        "rounds_completed": len(attempts),
        "max_rounds": config.max_rounds,
        "synthesis_policy": ("evaluator_managed" if not deferred_synthesis else
                             "delivery_gate" if config.synthesize_on_delivery else "disabled"),
        "total_timeout_seconds": config.total_timeout_seconds,
        "wall_time_seconds": round(time.monotonic() - started, 3),
        "best_round": ledger.best_round,
        "best_rank": ledger.best_rank,
        "best_score": ledger.best_score,
        "best_candidate_file": str((run_dir / "best_candidate.sv").resolve())
        if ledger.best_round is not None
        else None,
        "behavioral_verification": next(
            (attempt.get("behavioral_verification", "unverified") for attempt in attempts
             if attempt["round_index"] == ledger.best_round),
            "unverified",
        ),
        "attempts": attempts,
    }
    (run_dir / "agent_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result
