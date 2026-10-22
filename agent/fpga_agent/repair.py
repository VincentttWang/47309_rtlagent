from __future__ import annotations

import json
import hashlib
import re
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from fpga_agent.controller import RepairRequest
from fpga_agent.design_contract import (
    DesignContract,
    extract_design_contract,
    format_design_context,
)
from fpga_agent.generation import has_complete_top_module, IMPLEMENTATION_COMPLETENESS, rtl_completeness_issues
from fpga_agent.llm import OpenAICompatibleClient, reasoning_request_policy, DeadlineClient
from fpga_agent.public_boundaries import public_boundary_review, format_public_boundary_review
from fpga_agent.plan_quality import PlanIssue, evaluate_plan
from fpga_agent.plan_revision import revise_rejected_plan
from fpga_agent.plan_review import review_plan_consistency
from fpga_agent.review_evidence import packed_repair_observations, index_witness_conflicts, index_witness_audit
from fpga_agent.reasoning import decide_repair_reasoning, select_planning_effort, planning_time_budget
from fpga_agent.trace import record
from fpga_agent.semantic_contract import (
    SemanticContract,
    extract_semantic_contract,
    format_semantic_context,
    find_priority_contradictions,
    parse_semantic_plan,
)
from fpga_agent.semantic_ir import format_validated_semantic_ir
from fpga_agent.rtl_edits import InvalidRepairEdit, apply_rtl_edit, executable_fingerprint


REPAIR_SYSTEM_PROMPT = """You repair synthesizable SystemVerilog RTL.
Return one complete corrected implementation of the required top module.
Preserve the exact required module name and ports.
Do not include a testbench, reference module, Markdown fence, or explanation.
Make the smallest change that addresses the supplied failure.
After a syntax/index correction, recheck each affected public control mode
against the resulting expression. Merely reversing a slice range is not a
behavioral repair. Trace the old endpoint bits through the new expression;
retain direction, wraparound and control priority from the public text.
Do not return the current RTL unchanged when a concrete diagnostic is supplied.
Ensure every procedurally assigned output is a variable and has only one driver.
Keep every public behavioral input represented in the relevant transition/data
logic. Return complete statements; never leave a bare identifier or partial
assignment in a procedural block.
For a functional mismatch, preserve the compiling interface, reset event
control, output storage style, and unrelated logic unless a supplied diagnostic
requires changing them. Never turn a combinational Moore decode into an extra
registered output cycle merely to make the code look different.
The name of a behavior family is NOT its specification. Explicit output
equations, modified register updates and exceptions in the current public text
override conventional overflow, edge, shift and counter formulas. Do not repair
a variant back into a familiar textbook problem. Identify the first divergent
public obligation and retain all supplied previously passing witness points.
The public specification and its explicit event-priority rules override any
earlier plan. Check that a lower-priority assignment cannot overwrite a
higher-priority transition later in the same combinational block.
The result must compile, simulate, and synthesize in Vivado.
""" + IMPLEMENTATION_COMPLETENESS

REGENERATION_SYSTEM_PROMPT = """Generate a fresh synthesizable SystemVerilog implementation from the public specification.
Do not patch, imitate, or reconstruct the rejected RTL. Re-derive the behavior
from the public contract and its behavioral checks. Preserve the exact required
module name and ports. Before coding, internally verify endpoint/index mappings,
widths, signedness, state-update timing, reset/control priority, and boundary
cases that apply. Every signal must have one driver, loop bounds must stay within
declared ranges, and procedural declarations must precede executable statements.
Return only one complete module with no testbench, reference module, Markdown
fence, or explanation.
""" + IMPLEMENTATION_COMPLETENESS

REPAIR_PLANNING_SYSTEM_PROMPT = """Produce a concise repair plan for synthesizable SystemVerilog RTL.
Identify the concrete cause of the supplied failure. Check drivers, assignments,
destination-to-source index mappings, state transitions, priorities, widths,
signedness, reset semantics, and boundary cases. State at least one concrete
sanity check for the failed behavior before proposing RTL.
Prefer the smallest correction consistent with the public design contract. Do
not add clock, reset, state, memory, lookup tables, or latency absent from it.
When an accepted initial semantic plan is present, do not reinterpret the whole
story. Identify the smallest violated rule or timing relationship, state the
local correction, and explicitly preserve unrelated state meanings, priorities,
history, and outputs. A functional repair must not silently change unrelated
public behavior.
The public specification and explicit event-priority rules are authoritative if
they contradict the accepted initial plan. For preserved history, identify its
single sequential owner and prove it is not overwritten during an ignored-input
phase. Do not add a recovery state/cycle unless the public timing requires one.
Preserve the exact asserted/deasserted level in each priority rule, not merely
the signal name. Recheck the complete affected public table/mode set, not just
the first reported failure. Historical public failures are regression probes
from older candidates, not proof that the current candidate fails those inputs.
Do not write RTL yet. Return no more than eight short, actionable bullets and stop.
"""


def _directed_repair_obligations(
    request: RepairRequest, contract: DesignContract
) -> tuple[str, ...]:
    """Derive narrow repair constraints only from the public task and diagnostics."""

    if request.failure.get("category") != "semantic_check_failed":
        return ()
    error_codes = {
        str(issue.get("code", ""))
        for issue in request.static_issues
        if issue.get("severity") == "error"
    }
    obligations = [
        "Treat the reported semantic contradiction as mandatory; change the behavior instead of restating the current implementation."
    ]
    explicit_reversal = bool(
        re.search(
            r"\b(?:reverse (?:the )?(?:bit order(?:ing)?|order of (?:the )?bits|"
            r"(?:input|vector) bits?)|bit (?:order|ordering) reversal)\b",
            request.task.prompt,
            re.IGNORECASE,
        )
    )
    scoped_or_conflicting_mapping = bool(
        re.search(
            r"\b(?:except|within|each|per|only|partial|subset|byte|nibble|word|"
            r"slice|segment|rotate|transpose|swap|preserve|leave unchanged)\b",
            request.task.prompt,
            re.IGNORECASE,
        )
    )
    if (
        "semantic_identity_for_required_permutation" in error_codes
        and contract.operation == "bit_permutation"
        and explicit_reversal
        and not scoped_or_conflicting_mapping
    ):
        inputs = [port for port in contract.ports if port.direction == "input"]
        outputs = [port for port in contract.ports if port.direction == "output"]
        if (
            len(inputs) == 1
            and len(outputs) == 1
            and inputs[0].width == outputs[0].width
            and inputs[0].width > 1
        ):
            source = inputs[0]
            destination = outputs[0]
            obligations.extend(
                [
                    "The public specification explicitly requests full bit-order reversal, not a generic reorder or byte swap.",
                    f"Apply the general width-W reversal invariant {destination.name}[i] = {source.name}[W-1-i] for every valid destination index i, with W taken from the parsed public port width ({destination.width}).",
                    f"Verify the two public-contract endpoints: {destination.name}[0] comes from {source.name}[W-1], and {destination.name}[W-1] comes from {source.name}[0].",
                    "In a concatenation, the leftmost item drives the destination MSB; reject any concatenation that merely reconstructs the source in its declared order.",
                ]
            )
    return tuple(obligations)

@dataclass(frozen=True)
class RepairModelConfig:
    model: str
    temperature: float = 0.0
    top_p: float = 0.01
    max_tokens: int = 2048
    seed: int | None = 0
    reasoning_effort: str | None = "none"
    reasoning_mode: str = "off"
    planning_effort: str = "none"
    planning_max_tokens: int = 192
    planning_timeout_seconds: float = 75.0
    planning_initial_timeout_seconds: float = 90.0
    complexity_threshold: int = 2


class LLMRepairProvider:
    def __init__(
        self,
        *,
        client: OpenAICompatibleClient,
        config: RepairModelConfig,
        artifact_dir: Path,
        accepted_semantic_plan: str | None = None,
        accepted_semantic_ir: dict | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self.artifact_dir = artifact_dir
        self.accepted_semantic_plan = accepted_semantic_plan
        self.accepted_semantic_ir = accepted_semantic_ir

    def repair(self, request: RepairRequest) -> str | None:
        if request.failure.get("rtl_repair_allowed") is False:
            return None
        directory_name = f"after_round_{request.round_index:02d}"
        if request.retry_index:
            directory_name += f"_retry_{request.retry_index:02d}"
        round_dir = self.artifact_dir / directory_name
        round_dir.mkdir(parents=True, exist_ok=True)
        if (request.repair_protocol == "diagnostic_edit" or
                not request.regenerate_from_spec and request.failure.get("category") in
                {"compile_error", "elaboration_error"}):
            return self._repair_diagnostic_edit(request, round_dir)
        design_contract = extract_design_contract(
            request.task.prompt, design_top=request.task.design_top
        )
        semantic_contract = extract_semantic_contract(
            request.task.prompt, design_contract
        )
        (round_dir / "semantic_spec.json").write_text(
            json.dumps(semantic_contract.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        user_prompt = _build_repair_prompt(
            request,
            design_contract=design_contract,
            semantic_contract=semantic_contract,
            accepted_semantic_plan=self.accepted_semantic_plan,
            accepted_semantic_ir=self.accepted_semantic_ir,
        )
        (round_dir / "request.txt").write_text(user_prompt, encoding="utf-8")
        decision = decide_repair_reasoning(
            request.task.prompt,
            failure_category=str(request.failure.get("category", "unknown")),
            mode=self.config.reasoning_mode,
            threshold=self.config.complexity_threshold,
        )
        if (
            request.force_reasoning
            and self.config.reasoning_mode != "off"
            and not decision.enabled
        ):
            if request.regeneration_reason == "repeated_direct_failure":
                escalation_reason = (
                    "a repeated explicit diagnostic forces one planning pass"
                )
            elif request.regeneration_reason == "repeated_functional_plateau":
                escalation_reason = (
                    "a repeated executed functional failure forces a causal planning pass"
                )
            elif request.public_counterexamples:
                escalation_reason = "repeated public counterexamples require causal replanning"
            elif request.regeneration_reason == "verification_unavailable":
                escalation_reason = "unavailable verification permits one independent public-spec planning pass"
            else:
                escalation_reason = "duplicate failure forces a fresh planning pass"
            decision = replace(
                decision,
                enabled=True,
                tier="recovery",
                reasons=decision.reasons + (escalation_reason,),
            )
        planning_metadata: dict | None = None
        repair_plan: str | None = None
        quality_gate_feedback: list[str] = []
        request_seed = (
            None
            if self.config.seed is None
            else self.config.seed + request.round_index * 100 + request.retry_index
        )
        diversity_retry = bool(
            request.retry_index and request.retry_reason != "preflight_static_failure"
        )
        effective_temperature = (
            max(self.config.temperature, 0.2)
            if diversity_retry
            else self.config.temperature
        )
        effective_top_p = (
            max(self.config.top_p, 0.9)
            if diversity_retry
            else self.config.top_p
        )
        if request.regenerate_from_spec and request.failure_repetition > 1:
            effective_temperature = max(effective_temperature, 0.2)
            effective_top_p = max(effective_top_p, 0.9)
        client_timeout = float(getattr(self.client, "timeout_seconds", 300.0))
        request_timeout = (
            client_timeout
            if request.remaining_seconds is None
            else max(1.0, min(client_timeout, request.remaining_seconds))
        )
        request_started = time.monotonic()
        plan_budget = planning_time_budget(request_timeout, request_timeout, self.config.planning_timeout_seconds)
        plan_deadline = request_started + plan_budget
        planning_client = DeadlineClient(self.client, plan_deadline,
            first_call_timeout_seconds=self.config.planning_initial_timeout_seconds)
        native_r1 = (
            reasoning_request_policy(self.config.model, "none")["mode"]
            == "native_r1_reasoning"
        )
        gpt_oss = reasoning_request_policy(self.config.model, "none")["mode"] == "gpt_oss_reasoning_levels"
        # R1 cannot disable native reasoning. Its thoughts consume this same
        # token budget; retain the configured headroom rather than the short
        # non-thinking planning cap used by other backends.
        qwen_causal_review = bool("qwen3" in self.config.model.lower() and not native_r1
            and request.force_reasoning and request.failure.get("category") == "functional_mismatch")
        planning_token_limit = (
            self.config.planning_max_tokens
            if native_r1 or qwen_causal_review or gpt_oss else min(self.config.planning_max_tokens, 1024)
        )
        planning_effort = (select_planning_effort(decision,
            configured_effort=self.config.planning_effort, semantic_contract=semantic_contract).selected
            if gpt_oss else "low" if qwen_causal_review else "none")
        planning_timeout_limit = (
            self.config.planning_timeout_seconds
            if native_r1 else min(self.config.planning_timeout_seconds, 180.0)
        )
        should_create_plan = decision.enabled and (
            request.retry_index == 0 or request.force_reasoning
        )
        if should_create_plan:
            record("repair_planning_policy", budget_seconds=plan_budget,
                   implementation_reserve_seconds=request_timeout - plan_budget,
                   stage_deadline_shared_by_revision=True)
            try:
                planning_response = planning_client.generate(
                    model=self.config.model,
                    messages=[
                        {"role": "system", "content": REPAIR_PLANNING_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt.removesuffix("Return only the complete corrected SystemVerilog source.") + "Return a concise repair plan, not RTL."},
                    ],
                    temperature=0.6 if native_r1 or qwen_causal_review else 0.0,
                    top_p=self.config.top_p,
                    max_tokens=planning_token_limit,
                    seed=request_seed,
                    reasoning_effort=planning_effort,
                    timeout_seconds=min(
                        planning_timeout_limit,
                        plan_budget * 0.65 if qwen_causal_review or gpt_oss else plan_budget,
                    ),
                )
                (round_dir / "planning_content.txt").write_text(
                    planning_response.text, encoding="utf-8"
                )
                if planning_response.reasoning:
                    (round_dir / "planning_reasoning.txt").write_text(
                        planning_response.reasoning, encoding="utf-8"
                    )
                proposed_plan = (planning_response.text.strip() or None) if planning_response.finish_reason not in {"length", "timeout"} else None
                plan_gate = None
                initial_plan_gate = None
                revision_metadata: dict | None = None
                if proposed_plan:
                    (round_dir / 'index_witness_audit.json').write_text(json.dumps(
                        index_witness_audit(proposed_plan,request.candidate,request.task.prompt),
                        ensure_ascii=False,indent=2),encoding='utf-8')
                    plan_gate_result = evaluate_plan(proposed_plan, design_contract)
                    if request.regeneration_reason == 'verification_unavailable':
                        remaining = plan_deadline - time.monotonic()
                        if remaining > 5:
                            plan_gate_result.issues.extend(review_plan_consistency(client=planning_client,
                                model=self.config.model, prompt=request.task.prompt, plan=proposed_plan,
                                run_dir=round_dir/'plan_consistency', timeout_seconds=min(60,remaining/3),seed=request_seed))
                    plan_gate_result.issues.extend(PlanIssue('error', 'index_witness_conflict', message)
                        for message in index_witness_conflicts(proposed_plan, request.candidate, request.task.prompt))
                    plan_gate_result.issues.extend(
                        PlanIssue(
                            "error",
                            "semantic_priority_contradiction",
                            contradiction,
                        )
                        for contradiction in find_priority_contradictions(
                            proposed_plan, semantic_contract
                        )
                    )
                    plan_gate_result.write_json(round_dir / "plan_quality.json")
                    plan_gate = plan_gate_result.to_dict()
                    initial_plan_gate = plan_gate
                    if plan_gate_result.accepted:
                        repair_plan = proposed_plan
                    else:
                        quality_gate_feedback = [
                            issue.message
                            for issue in plan_gate_result.issues
                            if issue.severity == "error"
                        ]
                        try:
                            remaining_for_revision = max(0.0, plan_deadline - time.monotonic())
                            revision_response = revise_rejected_plan(
                                client=planning_client,
                                model=self.config.model,
                                public_context=user_prompt,
                                rejected_plan=proposed_plan,
                                quality=plan_gate_result,
                                top_p=self.config.top_p,
                                max_tokens=planning_token_limit,
                                seed=request_seed,
                                timeout_seconds=min(
                                    planning_timeout_limit,
                                    remaining_for_revision,
                                ),
                            )
                            (
                                round_dir / "planning_revision_content.txt"
                            ).write_text(
                                revision_response.text, encoding="utf-8"
                            )
                            if revision_response.reasoning:
                                (
                                    round_dir / "planning_revision_reasoning.txt"
                                ).write_text(
                                    revision_response.reasoning, encoding="utf-8"
                                )
                            revised_plan = (revision_response.text.strip() or None) if revision_response.finish_reason not in {"length", "timeout"} else None
                            revised_gate = None
                            if revised_plan:
                                (round_dir / 'revised_index_witness_audit.json').write_text(json.dumps(
                                    index_witness_audit(revised_plan,request.candidate,request.task.prompt),
                                    ensure_ascii=False,indent=2),encoding='utf-8')
                                revised_gate_result = evaluate_plan(
                                    revised_plan, design_contract
                                )
                                if request.regeneration_reason == 'verification_unavailable':
                                    remaining = plan_deadline - time.monotonic()
                                    if remaining > 5:
                                        revised_gate_result.issues.extend(review_plan_consistency(client=planning_client,
                                            model=self.config.model,prompt=request.task.prompt,plan=revised_plan,
                                            run_dir=round_dir/'revised_plan_consistency',
                                            timeout_seconds=min(60,remaining/3),seed=request_seed))
                                revised_gate_result.issues.extend(PlanIssue('error', 'index_witness_conflict', message)
                                    for message in index_witness_conflicts(revised_plan, request.candidate, request.task.prompt))
                                revised_gate_result.issues.extend(
                                    PlanIssue(
                                        "error",
                                        "semantic_priority_contradiction",
                                        contradiction,
                                    )
                                    for contradiction in find_priority_contradictions(
                                        revised_plan, semantic_contract
                                    )
                                )
                                revised_gate_result.write_json(
                                    round_dir / "plan_revision_quality.json"
                                )
                                revised_gate = revised_gate_result.to_dict()
                                plan_gate = revised_gate
                                if revised_gate_result.accepted:
                                    repair_plan = revised_plan
                                    quality_gate_feedback = []
                                else:
                                    quality_gate_feedback = [
                                        issue.message
                                        for issue in revised_gate_result.issues
                                        if issue.severity == "error"
                                    ]
                            revision_metadata = {
                                "status": "accepted"
                                if repair_plan
                                else "rejected_by_quality_gate"
                                if revised_plan
                                else "empty",
                                "model": revision_response.model,
                                "elapsed_seconds": revision_response.elapsed_seconds,
                                "finish_reason": revision_response.finish_reason,
                                "usage": revision_response.usage,
                                "plan_characters": len(revised_plan or ""),
                                "reasoning_effort": "none",
                                "quality_gate": revised_gate,
                            }
                        except Exception as revision_error:
                            revision_metadata = {
                                "status": "error",
                                "error_type": type(revision_error).__name__,
                                "error_message": str(revision_error),
                            }
                            (
                                round_dir / "planning_revision_error.txt"
                            ).write_text(
                                f"{type(revision_error).__name__}: {revision_error}\n",
                                encoding="utf-8",
                            )
                    if repair_plan:
                        (round_dir / "repair_plan.txt").write_text(
                            repair_plan + "\n", encoding="utf-8"
                        )
                        if semantic_contract.enabled:
                            (round_dir / "semantic_repair_plan.json").write_text(
                                json.dumps(
                                    parse_semantic_plan(
                                        repair_plan, semantic_contract
                                    ),
                                    ensure_ascii=False,
                                    indent=2,
                                ),
                                encoding="utf-8",
                            )
                planning_metadata = {
                    "status": "usable_after_revision"
                    if repair_plan and revision_metadata
                    else "usable"
                    if repair_plan
                    else "rejected_by_quality_gate"
                    if proposed_plan
                    else "empty",
                    "model": planning_response.model,
                    "elapsed_seconds": planning_response.elapsed_seconds,
                    "finish_reason": planning_response.finish_reason,
                    "usage": planning_response.usage,
                    "plan_source": "content"
                    if planning_response.text.strip()
                    else None,
                    "plan_characters": len(proposed_plan or ""),
                    "reasoning_effort": planning_effort,
                    "causal_thinking_enabled": qwen_causal_review,
                    "planning_max_tokens": planning_token_limit,
                    "planning_budget_seconds": plan_budget,
                    "implementation_reserve_seconds": request_timeout - plan_budget,
                    "quality_gate": plan_gate,
                    "initial_quality_gate": initial_plan_gate,
                    "revision": revision_metadata,
                    "code_generation_feedback": quality_gate_feedback,
                }
            except Exception as error:
                planning_metadata = {
                    "status": "fallback_after_error",
                    "error_type": type(error).__name__,
                    "error_message": str(error),
                }
                (round_dir / "planning_error.txt").write_text(
                    f"{type(error).__name__}: {error}\n", encoding="utf-8"
                )
        elif decision.enabled and request.retry_index > 0:
            original_plan = (
                self.artifact_dir
                / f"after_round_{request.round_index:02d}"
                / "repair_plan.txt"
            )
            if original_plan.is_file():
                repair_plan = original_plan.read_text(encoding="utf-8").strip() or None
                planning_metadata = {
                    "status": "reused_for_duplicate_retry",
                    "source_file": str(original_plan.resolve()),
                    "plan_characters": len(repair_plan or ""),
                }

        final_prompt = user_prompt
        if repair_plan:
            final_prompt += (
                "\n\nREPAIR PLAN:\n"
                + repair_plan
                + "\n\nThis repair proposal is fallible. Check its equations against the public specification "
                  "and the mechanical expression observations; do not preserve a contradictory expression "
                  "merely because its prose names the right behavior. Return only the complete corrected RTL."
            )
        elif quality_gate_feedback:
            final_prompt += (
                "\n\nMANDATORY QUALITY-GATE CORRECTIONS:\n"
                + "\n".join(f"- {message}" for message in quality_gate_feedback)
                + "\nThe rejected plan is deliberately omitted. Do not reproduce the rejected pattern. "
                "Repair directly from the public specification, derived contract, and these corrections."
            )
        proposal_observations = packed_repair_observations(
            request.candidate, repair_plan or '', include_current=not request.regenerate_from_spec)
        if repair_plan and proposal_observations:
            final_prompt += _format_packing_observations(proposal_observations)
        (round_dir / "expression_observations.json").write_text(
            json.dumps(proposal_observations, ensure_ascii=False, indent=2), encoding="utf-8")
        (round_dir / "code_generation_request.txt").write_text(final_prompt, encoding="utf-8")
        final_reasoning_effort = reasoning_request_policy(self.config.model, "none")["sent_effort"]
        elapsed_before_final = time.monotonic() - request_started
        final_timeout = max(1.0, min(client_timeout, request_timeout - elapsed_before_final))
        primary_response = self.client.generate(
            model=self.config.model,
            messages=[
                {
                    "role": "system",
                    "content": REGENERATION_SYSTEM_PROMPT
                    if request.regenerate_from_spec
                    else REPAIR_SYSTEM_PROMPT,
                },
                {"role": "user", "content": final_prompt},
            ],
            temperature=effective_temperature,
            top_p=effective_top_p,
            max_tokens=self.config.max_tokens,
            seed=request_seed,
            reasoning_effort=final_reasoning_effort,
            timeout_seconds=final_timeout,
        )
        response = primary_response
        fallback_metadata: dict | None = None
        if not has_complete_top_module(
            primary_response.text, request.task.design_top
        ) or rtl_completeness_issues(primary_response.text,request.task.design_top):
            (round_dir / "response_primary_raw.txt").write_text(
                primary_response.text, encoding="utf-8"
            )
            if primary_response.reasoning:
                (round_dir / "reasoning_primary_raw.txt").write_text(
                    primary_response.reasoning, encoding="utf-8"
                )
            elapsed = time.monotonic() - request_started
            fallback_timeout = max(0.0, request_timeout - elapsed)
            if fallback_timeout > 1.0:
                fallback_prompt = user_prompt
                fallback_prompt += (
                    "\n\nThe previous code-generation attempt did not emit a complete module. "
                    "Do not think further. Return only one complete corrected "
                    "SystemVerilog implementation now."
                )
                response = self.client.generate(
                    model=self.config.model,
                    messages=[
                        {
                            "role": "system",
                            "content": REGENERATION_SYSTEM_PROMPT
                            if request.regenerate_from_spec
                            else REPAIR_SYSTEM_PROMPT,
                        },
                        {"role": "user", "content": fallback_prompt},
                    ],
                    temperature=effective_temperature,
                    top_p=effective_top_p,
                    max_tokens=self.config.max_tokens,
                    seed=request_seed,
                    reasoning_effort="none",
                    timeout_seconds=fallback_timeout,
                )
                fallback_metadata = {
                    "used": True,
                    "reason": "primary code-generation response did not contain a complete top module",
                    "primary_finish_reason": primary_response.finish_reason,
                    "primary_usage": primary_response.usage,
                    "primary_reasoning_characters": len(primary_response.reasoning or ""),
                    "fallback_reasoning_effort": "none",
                }
            else:
                fallback_metadata = {
                    "used": False,
                    "reason": "no request-time budget remained for fallback generation",
                    "primary_finish_reason": primary_response.finish_reason,
                }
        (round_dir / "response_raw.txt").write_text(response.text, encoding="utf-8")
        if response.reasoning:
            (round_dir / "reasoning_raw.txt").write_text(
                response.reasoning, encoding="utf-8"
            )
        metadata = {
            "request": asdict(self.config),
            "response": {
                "model": response.model,
                "elapsed_seconds": response.elapsed_seconds,
                "finish_reason": response.finish_reason,
                "usage": response.usage,
                "reasoning_characters": len(response.reasoning or ""),
                "reasoning_request_policy": response.request_policy,
            },
            "reasoning": {
                "decision": decision.to_dict(),
                "planning": planning_metadata,
                "final_reasoning_effort": final_reasoning_effort,
                "fallback": fallback_metadata,
            },
            "retry_index": request.retry_index,
            "retry_reason": request.retry_reason,
            "repair_scope": request.repair_scope,
            "regenerate_from_spec": request.regenerate_from_spec,
            "failure_repetition": request.failure_repetition,
            "force_reasoning": request.force_reasoning,
            "regeneration_reason": request.regeneration_reason,
            "repair_strategy": (
                "planned_repair" if should_create_plan else "direct_diagnostic_repair"
            ),
            "effective_temperature": effective_temperature,
            "effective_top_p": effective_top_p,
            "request_timeout_seconds": round(request_timeout, 3),
            "final_timeout_seconds": round(final_timeout, 3),
        }
        (round_dir / "response.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return response.text

    def _repair_diagnostic_edit(self, request: RepairRequest, round_dir: Path) -> str:
        """Replace the old whole-file/extra-planning loop for compiler errors."""
        source = request.candidate
        base_hash = hashlib.sha256(source.encode()).hexdigest()
        protocol = ('anchored_edits' if request.retry_index == 0 and request.failure_repetition <= 1
                    else 'range_replacement')
        recover_source = request.retry_index >= 2 and request.retry_reason in {'invalid_edit', 'duplicate_candidate'}
        shape = ({'schema_version': 1, 'base_sha256': base_hash,
                  'edits': [{'old': 'exact unique source fragment', 'new': 'corrected source fragment'}]}
                 if protocol == 'anchored_edits' else
                 {'schema_version': 1, 'base_sha256': base_hash, 'replacement': {
                     'start_line': 1, 'end_line': 1,
                     'new': 'complete replacement lines'}})
        system = ('Repair the supplied concrete RTL compiler/elaborator diagnostic using model-authored source edits. '
            'Return ONLY one JSON object with this schema: ' + json.dumps(shape) + '\n'
            'Copy base_sha256 exactly. Do not output a whole module outside JSON. '
            'For edits, old must match exactly once and multiple edits must be disjoint in the original source. '
            'For a range replacement, use 1-based inclusive line numbers; new replaces exactly those complete lines. '
            'Do not repeat the old range: its contents are bound by base_sha256. '
            'Make the smallest substantive correction; preserve public ports and unrelated behavior. '
            'If a local attempt failed, reconstruct the complete affected statement/declaration/process block, '
            'not the entire design merely to change its appearance. '
            'A changed edit is NOT verified: the complete candidate will be checked and compiled again. '
            + IMPLEMENTATION_COMPLETENESS)
        if recover_source:
            protocol = 'complete_source_recovery'
            system = (REPAIR_SYSTEM_PROMPT + '\nBounded source-edit retries did not produce a new usable candidate. '
                'Return the complete corrected RTL source now. '
                'Preserve the public interface and unrelated logic; fix the original compiler '
                'diagnostic. This uses the remaining retry and deadline, not a new planning pass.')
        numbered = '\n'.join(f'{i}: {line}' for i, line in enumerate(source.splitlines(), 1))
        prompt = ('PUBLIC SPECIFICATION:\n' + request.task.prompt + '\nCURRENT SOURCE (verbatim):\n' + source
            + '\nLINE NUMBER REFERENCE (numbers are NOT source text):\n' + numbered
            + '\nSOURCE SHA256: ' + base_hash + '\nACTUAL DIAGNOSTIC:\n'
            + json.dumps(request.failure, ensure_ascii=False)
            + '\nSTATIC ISSUES:\n' + json.dumps(request.static_issues, ensure_ascii=False)
            + '\nPENDING VERIFICATION OF EARLIER COMPILER FAILURE (not a current-source verdict):\n'
            + json.dumps(request.pending_verification, ensure_ascii=False)
            + '\nAn edit that removes a newly introduced error must not simply restore the original failing source. '
              'Check declaration/use order, owners and the original causal statement together. '
              'Historical line numbers refer to the origin source, not necessarily this edited source.'
            + '\nAn edit representation failure is NOT a new DUT error. Retain the actual compiler diagnosis.')
        (round_dir / 'candidate_before.sv').write_text(source, encoding='utf-8')
        (round_dir / 'request.txt').write_text(system + '\n\n' + prompt, encoding='utf-8')
        remaining = min(float(getattr(self.client, 'timeout_seconds', 300)),
                        300 if request.remaining_seconds is None else max(0, request.remaining_seconds))
        metadata = {'protocol': protocol, 'base_sha256': base_hash, 'applied': False,
                    'verification': 'not_run', 'retry_index': request.retry_index,
                    'pending_verification': request.pending_verification}
        try:
            if remaining <= 1:
                raise TimeoutError('No remaining diagnostic-edit budget.')
            response = self.client.generate(model=self.config.model,
                messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}],
                temperature=self.config.temperature, top_p=self.config.top_p,
                max_tokens=self.config.max_tokens,
                seed=None if self.config.seed is None else self.config.seed + request.round_index*100 + request.retry_index,
                reasoning_effort=self.config.reasoning_effort,
                response_format=None if recover_source else {'type': 'json_object'},
                timeout_seconds=min(90.0, remaining * 0.6))
            (round_dir / 'response_raw.txt').write_text(response.text, encoding='utf-8')
            metadata.update(finish_reason=response.finish_reason, usage=response.usage,
                            elapsed_seconds=response.elapsed_seconds, request_policy=response.request_policy)
            if response.finish_reason in ('length', 'timeout'):
                raise InvalidRepairEdit('Incomplete edit response; no partial edit applied.')
            if recover_source:
                from fpga_agent.generation import extract_rtl
                changed = extract_rtl(response.text)
                if executable_fingerprint(changed) == executable_fingerprint(source):
                    raise InvalidRepairEdit('Complete-source recovery still makes no executable change.')
            else:
                changed = apply_rtl_edit(source, response.text, protocol=protocol)
            if not has_complete_top_module(changed, request.task.design_top):
                raise InvalidRepairEdit('Applied edit removes or truncates the required top module.')
            (round_dir / 'candidate_after.sv').write_text(changed, encoding='utf-8')
            metadata.update(applied=True, candidate_sha256=hashlib.sha256(changed.encode()).hexdigest())
            return changed
        except (ValueError, TimeoutError, OSError) as error:
            metadata.update(error_type=type(error).__name__, error=str(error))
            partial = getattr(error, 'partial_response', None)
            if partial is not None:
                (round_dir / 'response_partial.txt').write_text(partial.text, encoding='utf-8')
                metadata['partial_finish_reason'] = partial.finish_reason
            raise
        finally:
            (round_dir / 'edit_result.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
            record('diagnostic_rtl_edit', **metadata)


def _format_packing_observations(observations) -> str:
    return (
        "\n\nMECHANICAL PACKING OBSERVATIONS (not the required solution):\n"
        + json.dumps(observations, ensure_ascii=False)
        + "\nThese probes calculate the actual model-authored expression from asymmetric old operand "
          "values. Compare destination endpoints with the public clauses. A direction label or "
          "transmission order does not change concatenation bit positions. Reversing a slice to make "
          "it compile does not prove its behavior. Unavailable calculations are not automatic defects. "
          "Do not initialize unspecified storage or add a reset to mask a mapping failure."
    )


def _build_repair_prompt(
    request: RepairRequest,
    *,
    design_contract=None,
    semantic_contract: SemanticContract | None = None,
    accepted_semantic_plan: str | None = None,
    accepted_semantic_ir: dict | None = None,
) -> str:
    if design_contract is None:
        design_contract = extract_design_contract(
            request.task.prompt, design_top=request.task.design_top
        )
    if semantic_contract is None:
        semantic_contract = extract_semantic_contract(
            request.task.prompt, design_contract
        )
    diagnostics = request.failure.get("diagnostics", [])
    knowledge_lines: list[str] = []
    for entry in request.knowledge:
        knowledge_lines.append(f"- {entry.summary}")
        knowledge_lines.extend(f"  - {guidance}" for guidance in entry.guidance)
    static_lines = [
        f"- [{issue['severity']}] {issue['code']}: {issue['message']}"
        for issue in request.static_issues
    ]
    sections = [
        "ORIGINAL SPECIFICATION:\n" + request.task.prompt,
        format_design_context(design_contract),
    ]
    from fpga_agent.public_state_logic import public_state_context, stored_graph_context
    state_context=public_state_context(design_contract,request.task.prompt)
    state_context = state_context or stored_graph_context(design_contract, request.task.prompt)
    if state_context:sections.append(state_context)
    if request.public_test_source and request.failure.get("category") == "functional_mismatch":
        sections.append(
            "EXECUTED AGENT PUBLIC SELF-TEST CONTEXT (NOT OFFICIAL/PRIVATE TESTS):\n"
            + request.public_test_source
            + "\nReconstruct the stimulus and sampling edge leading to the reported assertion. "
              "This model-authored test remains fallible: verify its expected relation against the "
              "original public specification before changing RTL. Diagnose the first causal divergence, "
              "not just the final output value; do not change unspecified initialization to mask it.")
    if request.pending_verification:
        sections.append('HISTORICAL COMPILER OBLIGATION (not a verdict on the current source):\n'
            + json.dumps(request.pending_verification, ensure_ascii=False)
            + '\nResolve the current static errors without restoring the origin source. '
              'Only subsequent AMD compilation can close this obligation.')
    boundary_context = format_public_boundary_review(public_boundary_review(request.task.prompt))
    if boundary_context:
        sections.append(boundary_context)
    semantic_context = format_semantic_context(semantic_contract, include_legacy_sections=False)
    if semantic_context:
        sections.append(semantic_context)
    invalidate_initial_plan = (
        request.initial_plan_invalidated
        or request.regeneration_reason == "repeated_functional_plateau"
        or (request.regenerate_from_spec and request.failure.get("category")
            in {"functional_mismatch", "semantic_check_failed"})
    )
    if invalidate_initial_plan:
        sections.append(
            "INITIAL PLAN INVALIDATED FOR CAUSAL REPLANNING:\n"
            "The old plan is not an authority to preserve. Its equations and IR are omitted to avoid anchoring. "
            "Re-derive behavior from original public clauses. Use an executed counterexample ONLY if supplied; "
            "unavailable verification alone establishes no defect. No private grading evidence is available."
        )
    if accepted_semantic_plan and not invalidate_initial_plan:
        sections.append(
            "ACCEPTED INITIAL SEMANTIC PLAN:\n"
            + accepted_semantic_plan
            + "\nTreat this as a fallible implementation aid, not as authority. The original specification and every extracted explicit event-priority rule override it. Preserve only the portions consistent with those sources, and correct contradictions explicitly."
        )
    if accepted_semantic_ir and not invalidate_initial_plan:
        sections.append(
            "VALIDATED SEMANTIC IR:\n"
            + format_validated_semantic_ir(accepted_semantic_ir)
            + "\nStructural validation is not proof of every datapath equation. This IR is a fallible aid; "
              "public clauses and executed public counterexamples override contradictory fields. "
              "Preserve only unrelated, specification-consistent behavior."
        )
    directed_obligations = _directed_repair_obligations(
        request, design_contract
    )
    if directed_obligations:
        sections.append(
            "DIRECTED REPAIR OBLIGATIONS (DERIVED ONLY FROM THE PUBLIC SPECIFICATION AND PUBLIC CHECK DIAGNOSTICS):\n"
            + "\n".join(f"- {item}" for item in directed_obligations)
        )
    if request.regenerate_from_spec:
        if request.regeneration_reason == "verification_unavailable":
            sections.append(
                "INDEPENDENT PUBLIC-SPEC DERIVATION:\n"
                "Verification was unavailable, not evidence that a particular implementation is wrong. "
                "Old RTL, old expectations and old plans are omitted. Independently derive each output/state "
                "behavior from the original public clauses and examples. Do not invent behavior for unspecified "
                "signals or endpoints. Complete a concise behavioral plan before generating RTL. "
                "The alternative must still pass the normal checks; generation is not proof of correctness.")
        elif request.regeneration_reason == "duplicate_candidate":
            sections.append(
                "DUPLICATE RECOVERY MODE:\n"
                "Previous local repair attempts reproduced an already evaluated failing implementation. "
                "The rejected RTL is deliberately omitted to remove anchoring. Re-derive the behavior from the specification and behavioral checks, use a materially different implementation, and validate concrete endpoint/boundary examples before coding."
            )
        elif request.regeneration_reason == "repeated_functional_plateau":
            sections.append(
                "FUNCTIONAL REGENERATION MODE:\n"
                "The same executed public assertion failed after different edits. The rejected RTL is omitted. "
                "Re-derive the failing mapping or timing from the public specification and diagnostic, preserving unrelated public behavior."
            )
        else:
            repetition_text = (
                "A previous clean regeneration repeated this structural failure. "
                "Use a fundamentally different single-driver coding structure."
                if request.failure_repetition > 1
                else "Generate a clean implementation directly from the public specification."
            )
            sections.append(
                "STRUCTURAL REGENERATION MODE:\n"
                + repetition_text
                + "\nThe rejected RTL is deliberately omitted. Do not use generate loops to write a shared signal, do not mix continuous and procedural drivers, do not exceed declared vector bounds, and put all local declarations before executable statements."
            )
    else:
        sections.append("CURRENT RTL:\n" + request.candidate)
        packing_observations = packed_repair_observations(request.candidate)
        if packing_observations:
            sections.append(_format_packing_observations(packing_observations))
        if request.repair_scope == "targeted":
            sections.append(
                "TARGETED DIAGNOSTIC REPAIR:\n"
                "The same error survived a prior edit. Locate the offending expression, statement "
                "or declaration using the actual diagnostic and current RTL. Correct that location; "
                "preserve unrelated ports, logic, reset and timing. Do not change only comments/names "
                "or rewrite the entire design. Return the complete module containing the local edit; "
                "the edited candidate will be checked again, not assumed fixed."
            )
        elif request.repair_scope == "block":
            sections.append(
                "AFFECTED BLOCK REPAIR:\n"
                "Repeated targeted edits did not eliminate the diagnosed error. Reimplement only "
                "the enclosing assignment, combinational/clocked block or necessary declaration "
                "group from the public specification. Retain the interface and unrelated logic. "
                "Do not discard the whole design merely because a local error repeats. Return "
                "complete RTL so compilation and public verification can check the change."
            )
        if request.regeneration_reason == "repeated_functional_plateau":
            sections.append(
                "FUNCTIONAL PLATEAU RECOVERY:\n"
                "A previous repair changed the source but produced exactly the same mismatch count. Treat that as evidence of a cosmetic or non-causal edit. Keep the compiling interface and unrelated behavior, but re-derive the failing state invariant, simultaneous-event priority, retained history, and output-cycle relationship from the public specification. Make a material correction to the causal transition/data path and state a boundary trace that distinguishes it from the previous behavior."
            )
    sections.extend(
        [
            "FAILURE:\n"
            + f"stage: {request.failure.get('stage', 'unknown')}\n"
            + f"category: {request.failure.get('category', 'unknown')}",
            "DIAGNOSTICS:\n"
            + ("\n".join(f"- {line}" for line in diagnostics) or "- none"),
            "STATIC ISSUES:\n" + ("\n".join(static_lines) or "- none"),
            "RELEVANT GENERAL GUIDANCE:\n"
            + ("\n".join(knowledge_lines) or "- none"),
        ]
    )
    if request.failure.get("first_causal_message"):
        sections.append("DIAGNOSIS OWNERSHIP:\n"
            + f"First causal message: {request.failure['first_causal_message']}\n"
            + f"Repair target: {request.failure.get('repair_target', 'unknown')}. "
            + "Later errors may be cascades. Preserve unrelated public behavior.")
    if request.failure.get("supplementary_lint"):
        sections.append("ADVISORY VIVADO LINT FOR THIS SAME CANDIDATE:\n"
            + "\n".join(f"- {line}" for line in request.failure["supplementary_lint"]))
    if request.public_counterexamples:
        sections.append(
            "EXECUTED PUBLIC REGRESSION PROBES FROM PREVIOUS CANDIDATES:\n"
            + "\n".join(f"- {line}" for line in request.public_counterexamples)
            + "\nThese observations are public self-test diagnostics, not private answers or "
              "current-candidate results. Recheck them against the public specification and "
              "recheck the full affected table/control modes; fixing the first failing case "
              "must not introduce another wrong case. Keep all unrelated behavior intact."
        )
    if request.public_regression_points:
        sections.append('EXECUTED PUBLIC FAIL/PASS EXAMPLES FOR THE REPAIR BASE:\n'
            + json.dumps(request.public_regression_points, ensure_ascii=False)
            + '\nDerive one causal relation that fixes failed points AND preserves passed '
              'points. History is pre-bound by the framework; do not reinterpret phase, '
              'insert a warm-up edge or change the expected value to fit the DUT. '
              'These finite points are not a complete behavior specification. The whole '
              'public suite and retained witnesses will be replayed on the repair.')
    if request.failure.get('relation_obligations'):
        sections.append('CONFIRMED FAILED RELATIONS FOR THIS REPAIR (not the whole test oracle):\n'
            + json.dumps(request.failure['relation_obligations'],ensure_ascii=False)
            + '\nFix these public obligations. Other outputs, conditions and sampling phases '
              'retain their own authority; do not copy a family default into an unspecified output. '
              'A shared logic edit must replay all prior confirmed fail/pass points.')
    if request.retry_reason == "preflight_static_failure":
        sections.append(
            "STATIC PREFLIGHT RETRY:\n"
            "The previous repair was rejected before consuming another Vivado/controller round. Correct the listed static issues in the supplied current RTL with a local, complete edit. Preserve all unrelated behavior and return a syntactically complete module."
        )
    elif request.retry_index:
        sections.append(
            "DUPLICATE RETRY:\n"
            f"The previous {request.retry_index} repair attempt(s) reproduced an already-evaluated candidate. "
            "Use a materially different implementation or make the concrete diagnostic fix; do not repeat the current RTL."
        )
    sections.append("Return only the complete corrected SystemVerilog source.")
    return "\n\n".join(sections)
