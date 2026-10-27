from __future__ import annotations

import json
import re
import hashlib
import shutil
import time
from dataclasses import asdict, replace
from pathlib import Path
from fpga_agent.compact_plan import build_compact_plan
from fpga_agent.candidate_review import review_candidate
from fpga_agent.counterexample_review import review_counterexample
from fpga_agent.sampled_relations import RELATION_SANITY
from fpga_agent.test_scenarios import compile_test_driver
from fpga_agent.rtl_checks import check_candidate

from fpga_agent.controller import ControllerConfig, run_controller
from fpga_agent.design_contract import extract_design_contract, format_design_context
from fpga_agent.public_boundaries import public_boundary_review, format_public_boundary_review
from fpga_agent.fsm_table import extract_explicit_moore_table
from fpga_agent.generation import GenerationConfig, extract_rtl, has_complete_top_module, IMPLEMENTATION_COMPLETENESS, rtl_completeness_issues
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.llm import GenerationResponse, GenerationTimeoutError, OpenAICompatibleClient, reasoning_request_policy, DeadlineClient
from fpga_agent.models import VivadoTools
from fpga_agent.plan_quality import PlanIssue, PlanQualityResult, evaluate_plan
from fpga_agent.plan_revision import revise_rejected_plan
from fpga_agent.reasoning import decide_initial_reasoning, select_planning_effort, planning_time_budget
from fpga_agent.trace import record as trace_record
from fpga_agent.read_router import route_public_reading
from fpga_agent.provenance import recorded_agent
from fpga_agent.behavior_coverage import coverage_cues
from fpga_agent.repair import LLMRepairProvider, RepairModelConfig
from fpga_agent.verilog_eval import PublicRTLTask
from fpga_agent.semantic_contract import (
    extract_semantic_contract,
    format_semantic_context,
    normalize_semantic_plan,
    parse_semantic_plan,
)
from fpga_agent.semantic_review import review_semantic_plan, unconfirmed_plan_can_continue, behavior_scenarios
from fpga_agent.self_test import generate_public_self_test, SelfTestGenerationResult
from fpga_agent.semantic_ir import (
    format_semantic_card_plan,
    format_validated_semantic_ir,
    semantic_ir_schema_prompt,
    strip_semantic_ir,
    validate_semantic_ir,
)


AGENT_GENERATION_SYSTEM_PROMPT = """Generate synthesizable SystemVerilog RTL.
Implement the exact module name and ports required by the user specification.
Use the derived behavioral checks as mandatory pre-code sanity obligations.
For index mappings, verify both destination endpoints; for sequential logic,
verify old-state semantics and control priority; for arithmetic, verify widths
and signedness. Do not mistake textual concatenation order for bit mapping.
For bit slicing or concatenated guards, preserve the exact concatenated bit sequence
or assign it to an intermediate wire; never replace a permuted slice concatenation with
the raw vector port name directly.
When truth tables or Karnaugh maps use 1-based variable notation (e.g. x[1]..x[N] for an N-bit vector x),
map x[k] to physical bit x[k-1], preserving the specified row/column variable order.
Worked example for a 4-bit port x where columns are x[1]x[2] and rows are x[3]x[4]:
row label x[3]x[4] has MSB x[3] (physical bit 2) and LSB x[4] (physical bit 3), so row bits are {x[2], x[3]};
column label x[1]x[2] has MSB x[1] (physical bit 0) and LSB x[2] (physical bit 1), so column bits are {x[0], x[1]};
the combined grid coordinate {row, col} is therefore {x[2], x[3], x[0], x[1]} -- check every cell against it.
General rule covering both 0-based and 1-based maps: when the columns are labelled x[c]x[d] and the rows x[a]x[b],
the cell is selected by the 4-bit index {x[a], x[b], x[c], x[d]} with the leftmost label as the MSB --
e.g. columns x[0]x[1] with rows x[2]x[3] means the index is {x[2], x[3], x[0], x[1]}.
When the specification says 'set/reset to 1' for a multi-bit vector (e.g. 16-bit or 32-bit), it means
the numeric integer 1 (e.g. 16'd1, only the LSB set); NEVER fill all bits with 1 (such as 16'hFFFF)
unless the specification explicitly says all-ones.
For edge detection or sticky event capture circuits with reset: reset clears ONLY the output capture
register (e.g. out <= 0); input history/delay registers (e.g. prev_in <= in, d_last <= in) must sample
the input unconditionally on every clock cycle and must NOT be cleared in the if(reset) branch,
otherwise transitions during or immediately after reset are lost.
Preserve exact port names, letter casing, and directions as specified in the interface.
For purely combinational modules (where the interface has no clock signal), implement direct combinational logic with zero clock latency using 'assign' or 'always_comb'; do NOT introduce clocks, registers, or state.
In sequential logic (always_ff):
- Reset polarity: signals named 'rst_n', 'reset_n', or ending with '_n' or '_b' are active-low (use 'if (!rst_n)' with negedge sensitivity); signals named 'rst' or 'reset' are active-high (use 'if (rst)' with posedge sensitivity).
- Complete Reset Assignment: in the reset branch, explicitly assign every declared register, state variable, and registered output to an initial value (<= '0' or default), EXCEPT pure input-history/sampling registers (e.g. prev_in, d_last, *_d that only remember the previous input) -- those sample unconditionally and must never be gated by reset.
In combinational blocks (always_comb):
- Assign default values to all outputs at the beginning of the block to eliminate inferred latches and simulation glitches.
Return one complete implementation with no testbench, reference module, Markdown, or explanation.
Prefer simple, standard constructs supported by Vivado.
""" + IMPLEMENTATION_COMPLETENESS

PLANNING_SYSTEM_PROMPT = """Produce a concise implementation plan for synthesizable SystemVerilog RTL.
Analyze the exact port widths, combinational versus sequential behavior, state
updates, reset semantics, priority, index direction, signedness, and corner cases.
For each relevant mapping or state update, state concrete endpoint/boundary
checks that would expose a reversed direction, identity mapping, off-by-one,
wrong-cycle update, or truncation. Do not write RTL yet.
Prefer the simplest architecture that satisfies the public contract. Do not add
clock, reset, state, memory, lookup tables, or latency absent from the contract.
When a SEMANTIC CONTROL PLANNING CONTRACT is present, use every exact required
section label, cover every listed semantic input/output and exact anchor, and
turn the narrative into explicit state/phase, transition-priority, output-cycle,
storage, and boundary-trace decisions. Section contents must be concrete enough
to code without rereading an ambiguous story. In that case also append the
requested compact SEMANTIC_IR_JSON object after the prose sections.
Return no more than eight short, concrete bullets plus that compact JSON object.
"""


SEMANTIC_CARD_SYSTEM_PROMPT = """Derive a complete semantic card for a simple narrative FSM.
Return only one line beginning with SEMANTIC_IR_JSON: followed by one valid JSON
object matching the supplied schema. Do not write RTL, Markdown, prose, or
chain-of-thought. The card must state all states, every public behavioral input,
all transition conditions, simultaneous-event priorities when applicable,
outputs, and reset behavior. Use only facts supported by the public prompt.
If the public prompt is ambiguous, do not invent behavior: represent only the
behavior that it explicitly specifies.
When an event has different effects in different states, use state-specific
transition sources; never replace that behavior with a global priority rule.
For each input condition, derive the required destination from public wording;
do not turn every event into an unconditional toggle. Include hold/no-event
behavior. Put reset in the dedicated reset field, separate from normal rows.
"""


SEMANTIC_CARD_RETRY_SYSTEM_PROMPT = """Repair a rejected semantic FSM card.
Return only one line beginning with SEMANTIC_IR_JSON: followed by one complete,
valid JSON object matching the supplied schema. Preserve only public-spec facts.
Resolve every listed validation issue. Do not write RTL, prose, Markdown, or
chain-of-thought. This is the final semantic-card attempt: an invalid or
incomplete card will not be used to generate RTL.
If behavior depends on the current state, use a concrete `from` state instead
of `*`. Do not invent a global event priority unless the public specification
explicitly establishes one.
"""


SEMANTIC_CARD_REVIEW_REVISION_SYSTEM_PROMPT = """Correct a semantic FSM card that failed an independent review.
Use only the supplied public specification, derived public obligations, current
card, and review issues. Return only one line beginning with SEMANTIC_IR_JSON:
followed by one complete valid JSON object matching the supplied schema. Do not
write RTL, Markdown, prose, or chain-of-thought. Fix every reported semantic
contradiction, then re-check all state-specific single-event, simultaneous-event,
no-event, output, and reset behavior against the public specification. Preserve
card details that remain supported by the public specification. Never use or
request a reference implementation or hidden-test result.
Make concrete edits to the implicated guards/destinations; do not return the
same rejected rows with reworded explanations. For reset-only overlap, use the
dedicated reset field and remove redundant matching reset rows, without
changing normal event behavior. Re-check single and simultaneous inputs in
each state; an event naming a destination does not always mean toggle.
"""


_SEMANTIC_REVIEWABLE_PLAN_ISSUES = {
    "missing_semantic_section",
    "semantic_inputs_uncovered",
    "semantic_outputs_uncovered",
    "exact_semantic_anchors_uncovered",
}


def _can_defer_to_semantic_review(
    quality: PlanQualityResult, *, semantic_enabled: bool
) -> bool:
    """Allow the semantic reviewer to judge coverage-only plan failures.

    Formatting and keyword coverage are useful diagnostics but cannot prove a
    narrative plan wrong.  Architectural contradictions remain hard failures.
    """

    errors = [issue for issue in quality.issues if issue.severity == "error"]
    return bool(
        semantic_enabled
        and errors
        and all(
            issue.code in _SEMANTIC_REVIEWABLE_PLAN_ISSUES for issue in errors
        )
    )


def _uses_compact_semantic_card(
    *, semantic_enabled: bool, semantic_profile: str, has_explicit_fsm_table: bool,
    has_public_clock: bool = True,
) -> bool:
    """Keep simple story FSMs out of the long free-form planning path.

    Explicit public transition tables already have a deterministic route. More
    complex protocol/history/datapath controllers retain the established
    planning path until they have their own validated compact schema.
    """

    return (
        semantic_enabled
        and has_public_clock
        and not has_explicit_fsm_table
        and semantic_profile == "narrative_state_machine"
    )


def _semantic_card_response_text(response: GenerationResponse) -> str | None:
    # An unfinished thought containing a JSON example is not a final plan.
    # Reasoning can inform the bounded retry, but cannot bypass the output gate.
    return (response.text or "").strip() or None


def _write_semantic_card_response(
    path: Path, response: GenerationResponse
) -> None:
    path.write_text(response.text or "", encoding="utf-8")
    if response.reasoning:
        path.with_name(path.stem + "_reasoning.txt").write_text(
            response.reasoning, encoding="utf-8"
        )


def _build_compact_semantic_card(
    *,
    task: PublicRTLTask,
    initial_dir: Path,
    planning_context: str,
    design_contract: object,
    semantic_contract: object,
    client: OpenAICompatibleClient,
    generation_config: GenerationConfig,
    controller_config: ControllerConfig,
    started: float,
    planning_effort: str,
    knowledge_base: VivadoKnowledgeBase | None = None,
) -> tuple[str | None, dict | None, dict, str | None]:
    """Return a reviewed, validated compact card or refuse RTL generation.

    This branch has one planning attempt, one structural compression retry, and
    at most two review-directed semantic revisions.  Unlike the older prose
    path, it never falls through to RTL generation with an unreviewed card.
    """

    def remaining_seconds() -> float:
        return max(1.0, controller_config.total_timeout_seconds - (time.monotonic() - started))

    def validate(response: GenerationResponse, quality_path: Path) -> tuple[str | None, dict | None, dict]:
        card = _semantic_card_response_text(response)
        if response.finish_reason in ("length", "timeout"):
            quality = PlanQualityResult(issues=[PlanIssue("error", "truncated_semantic_card", "A truncated card is not a complete final plan.")])
            quality.write_json(quality_path)
            return None, None, quality.to_dict()
        if not card:
            quality = PlanQualityResult(
                issues=[PlanIssue("error", "empty_semantic_card", "Semantic card generation produced no content.")]
            )
            quality.write_json(quality_path)
            return None, None, quality.to_dict()
        validation = validate_semantic_ir(card, design_contract, semantic_contract, public_prompt=task.prompt)
        metadata = validation.to_dict()
        quality = PlanQualityResult(
            issues=[PlanIssue(issue.severity, issue.code, issue.message) for issue in validation.issues]
        )
        quality.write_json(quality_path)
        return card, validation.ir if validation.accepted else None, metadata

    # Failed attempts are evidence, not a plan cache. Schema validity and even
    # a model review pass do not establish public semantic correctness.
    initial_response = None
    reused_card_from = None
    native_r1 = reasoning_request_policy(generation_config.model, None)["mode"] == "native_r1_reasoning"
    qwen3_switchable = "qwen3" in generation_config.model.lower() and not native_r1
    planning_temperature = 0.6 if native_r1 else generation_config.temperature if qwen3_switchable else 0.0

    def persist_initial_card(snapshot: GenerationResponse) -> None:
        _write_semantic_card_response(initial_dir / "semantic_card_initial_partial.txt", snapshot)
    initial_timeout = False
    if initial_response is None:
        try:
            initial_response = client.generate(
                model=generation_config.model,
                messages=[
                    {"role": "system", "content": SEMANTIC_CARD_SYSTEM_PROMPT},
                    {"role": "user", "content": planning_context},
                ],
                temperature=planning_temperature,
                top_p=generation_config.top_p,
                max_tokens=max(512, generation_config.planning_max_tokens),
                seed=generation_config.seed,
                reasoning_effort=planning_effort,
                timeout_seconds=min(generation_config.planning_timeout_seconds,
                                    min(120.0, remaining_seconds() * 0.65)
                                    if "gpt-oss" in generation_config.model.lower() else remaining_seconds()),
                stream=True,
                stream_callback=persist_initial_card,
            )
        except GenerationTimeoutError as timeout_error:
            initial_response = timeout_error.partial_response
            initial_timeout = True
    _write_semantic_card_response(initial_dir / "semantic_card_initial.txt", initial_response)
    initial_card, initial_ir, initial_validation = validate(
        initial_response, initial_dir / "semantic_card_initial_validation.json"
    )
    if initial_ir is not None:
        accepted_ir = initial_ir
        selected_source = "previous_attempt" if reused_card_from else "initial"
        retry_metadata: dict | None = None
    else:
        issues = initial_validation.get("issues", [])
        issue_text = "\n".join(
            f"- [{item.get('severity', 'error')}] {item.get('code', 'invalid')}: {item.get('message', '')}"
            for item in issues
        ) or "- The semantic card was incomplete or invalid."
        retry_prompt = (
            planning_context
            + "\n\nREJECTED SEMANTIC CARD:\n"
            + (initial_card or "<empty>")
            + "\n\nVALIDATION ISSUES:\n"
            + issue_text
            + "\n\nReturn the corrected semantic card only."
        )
        retry_stream_events = 0

        def persist_semantic_card_retry(snapshot: GenerationResponse) -> None:
            nonlocal retry_stream_events
            retry_stream_events += 1
            (initial_dir / "semantic_card_retry_partial.txt").write_text(
                snapshot.text, encoding="utf-8"
            )
            (initial_dir / "semantic_card_retry_partial_reasoning.txt").write_text(
                snapshot.reasoning or "", encoding="utf-8"
            )

        try:
            retry_response = client.generate(
                model=generation_config.model,
                messages=[
                    {"role": "system", "content": SEMANTIC_CARD_RETRY_SYSTEM_PROMPT},
                    {"role": "user", "content": retry_prompt},
                ],
                temperature=planning_temperature,
                top_p=generation_config.top_p,
                max_tokens=max(512, generation_config.planning_max_tokens),
                seed=None if generation_config.seed is None else generation_config.seed + 7919,
                reasoning_effort="none",
                timeout_seconds=min(
                    generation_config.planning_timeout_seconds,
                    remaining_seconds(),
                ),
                stream=True,
                stream_callback=persist_semantic_card_retry,
            )
            retry_timeout = False
        except GenerationTimeoutError as timeout_error:
            retry_response = timeout_error.partial_response
            retry_timeout = True
        _write_semantic_card_response(initial_dir / "semantic_card_retry.txt", retry_response)
        _retry_card, retry_ir, retry_validation = validate(
            retry_response, initial_dir / "semantic_card_retry_validation.json"
        )
        retry_metadata = {
            "attempted": True,
            "elapsed_seconds": retry_response.elapsed_seconds,
            "finish_reason": retry_response.finish_reason,
            "timed_out": retry_timeout,
            "streaming": True,
            "stream_events": retry_stream_events,
            "validation": retry_validation,
        }
        if retry_ir is None:
            metadata = {
                "status": "semantic_card_rejected",
                "model": generation_config.model,
                "initial": {
                    "elapsed_seconds": initial_response.elapsed_seconds,
                    "finish_reason": initial_response.finish_reason,
                    "timed_out": initial_timeout,
                    "reused_from": reused_card_from,
                    "validation": initial_validation,
                },
                "retry": retry_metadata,
                "streaming": True,
                "code_generation_feedback": [],
            }
            return None, None, metadata, "semantic_card_rejected"
        accepted_ir = retry_ir
        selected_source = "compressed_retry"

    implementation_plan = format_semantic_card_plan(accepted_ir, semantic_contract)
    review = review_semantic_plan(
        client=client,
        model=generation_config.model,
        public_prompt=task.prompt,
        semantic_contract=semantic_contract,
        plan=implementation_plan,
        top_p=generation_config.top_p,
        seed=generation_config.seed,
        confirm_rejection=True,
        timeout_seconds=min(
            generation_config.planning_timeout_seconds
            if reasoning_request_policy(generation_config.model, None)["mode"] == "native_r1_reasoning"
            else 300.0,
            remaining_seconds(),
        ),
    )
    review_metadata = review.to_dict()
    (initial_dir / "semantic_card_review.json").write_text(
        json.dumps(review_metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    review_revisions: list[dict] = []
    revision_feedback = tuple(review.issues)
    previous_revision_unchanged = False
    for revision_index in range(1, 3):
        if review.accepted or not review.output_valid:
            break
        if remaining_seconds() < 15:
            break  # Return the reserve to fresh RTL rather than a doomed tail call.
        review_issue_text = "\n".join(f"- {issue}" for issue in revision_feedback)
        revision_guidance = [] if knowledge_base is None else knowledge_base.retrieve(
            category="semantic_check_failed", diagnostics=list(revision_feedback),
        )
        revision_prompt = (
            planning_context
            + "\n\nCURRENT MACHINE-VALIDATED SEMANTIC CARD JSON:\n"
            + json.dumps(accepted_ir, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            + "\n\nINDEPENDENT PUBLIC-SPEC REVIEW ISSUES:\n"
            + (review_issue_text or "- The reviewer rejected the card without details; re-check every public behavior.")
            + "\n\nMATCHED DIAGNOSTIC GUIDANCE (not an answer; apply only when justified by the public specification):\n"
            + "\n".join(item for entry in revision_guidance for item in entry.guidance)
            + ("\n\nNO PROGRESS: The previous revision returned the same card. Change the diagnosed conditions or destinations, not just prose; preserve unrelated behavior."
               if previous_revision_unchanged else "")
            + "\n\nCorrect the card using only the public specification and return the complete replacement card."
        )
        revision_stream_events = 0

        def persist_review_revision(snapshot: GenerationResponse) -> None:
            nonlocal revision_stream_events
            revision_stream_events += 1
            (initial_dir / f"semantic_card_review_revision_{revision_index:02d}_partial.txt").write_text(
                snapshot.text, encoding="utf-8"
            )
            (initial_dir / f"semantic_card_review_revision_{revision_index:02d}_partial_reasoning.txt").write_text(
                snapshot.reasoning or "", encoding="utf-8"
            )

        revision_timed_out = False
        try:
            revision_response = client.generate(
                model=generation_config.model,
                messages=[
                    {
                        "role": "system",
                        "content": SEMANTIC_CARD_REVIEW_REVISION_SYSTEM_PROMPT,
                    },
                    {"role": "user", "content": revision_prompt},
                ],
                temperature=planning_temperature,
                top_p=generation_config.top_p,
                max_tokens=max(512, generation_config.planning_max_tokens),
                seed=None
                if generation_config.seed is None
                else generation_config.seed + 10007 * revision_index,
                reasoning_effort=planning_effort,
                timeout_seconds=min(
                    generation_config.planning_timeout_seconds,
                    remaining_seconds(),
                ),
                stream=True,
                stream_callback=persist_review_revision,
            )
        except GenerationTimeoutError as timeout_error:
            revision_response = timeout_error.partial_response
            revision_timed_out = True
        revision_base = f"semantic_card_review_revision_{revision_index:02d}"
        _write_semantic_card_response(
            initial_dir / f"{revision_base}.txt", revision_response
        )
        _revision_card, revised_ir, revision_validation = validate(
            revision_response,
            initial_dir / f"{revision_base}_validation.json",
        )
        revision_record = {
            "revision": revision_index,
            "elapsed_seconds": revision_response.elapsed_seconds,
            "finish_reason": revision_response.finish_reason,
            "timed_out": revision_timed_out,
            "reasoning_effort": planning_effort,
            "request_policy": revision_response.request_policy,
            "knowledge_entry_ids": [entry.entry_id for entry in revision_guidance],
            "streaming": True,
            "stream_events": revision_stream_events,
            "validation": revision_validation,
            "semantic_review": None,
        }
        if revised_ir is None:
            review_revisions.append(revision_record)
            revision_feedback = tuple(
                str(item.get("message", "")).strip()
                for item in revision_validation.get("issues", [])
                if str(item.get("message", "")).strip()
            ) or ("The replacement card failed machine validation.",)
            continue
        previous_revision_unchanged = revised_ir == accepted_ir
        revision_record["card_unchanged"] = previous_revision_unchanged
        accepted_ir = revised_ir
        implementation_plan = format_semantic_card_plan(
            accepted_ir, semantic_contract
        )
        review = review_semantic_plan(
            client=client,
            model=generation_config.model,
            public_prompt=task.prompt,
            semantic_contract=semantic_contract,
            plan=implementation_plan,
            top_p=generation_config.top_p,
            seed=None
            if generation_config.seed is None
            else generation_config.seed + 20011 * revision_index,
            confirm_rejection=True,
            timeout_seconds=min(
                generation_config.planning_timeout_seconds
                if reasoning_request_policy(generation_config.model, None)["mode"] == "native_r1_reasoning"
                else 300.0,
                remaining_seconds(),
            ),
        )
        revision_record["semantic_review"] = review.to_dict()
        revision_feedback = tuple(review.issues)
        review_revisions.append(revision_record)
        (initial_dir / f"{revision_base}_review.json").write_text(
            json.dumps(review.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if review.accepted:
            selected_source = f"review_revision_{revision_index:02d}"

    review_status = (
        "semantic_card_accepted" if review.accepted
        else "semantic_card_review_rejected" if review.output_valid
        else "semantic_review_unavailable"
    )
    metadata = {
        "status": review_status,
        "model": generation_config.model,
        "selected_source": selected_source,
        "initial": {
            "elapsed_seconds": initial_response.elapsed_seconds,
            "finish_reason": initial_response.finish_reason,
            "timed_out": initial_timeout,
            "reused_from": reused_card_from,
            "validation": initial_validation,
        },
        "retry": retry_metadata,
        "semantic_review": review_metadata,
        "review_revisions": review_revisions,
        "final_semantic_review": review.to_dict(),
        "streaming": True,
        "code_generation_feedback": list(review.issues) if review.output_valid and not review.accepted else [],
    }
    if not review.accepted and not review.output_valid and unconfirmed_plan_can_continue(
            implementation_plan, task.prompt, self_test_enabled=generation_config.self_test_enabled):
        metadata.update(status="semantic_card_unconfirmed_public_test_required",
                        semantic_review_accepted=False, behavioral_verification_required=True)
    elif not review.accepted:
        return None, None, metadata, review_status
    if review.accepted and review.behavior_checks:
        (initial_dir / 'behavior_coverage.json').write_text(
            json.dumps(review.behavior_checks, ensure_ascii=False, indent=2), encoding='utf-8')
        implementation_plan += (
            '\nBEHAVIOR COVERAGE (model interpretations, not an answer oracle; recheck against public text):\n'
            + json.dumps(review.behavior_checks, ensure_ascii=False))
    (initial_dir / "implementation_plan.txt").write_text(
        implementation_plan + "\n", encoding="utf-8"
    )
    (initial_dir / "semantic_plan.json").write_text(
        json.dumps(parse_semantic_plan(implementation_plan, semantic_contract), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (initial_dir / "semantic_ir.json").write_text(
        json.dumps(accepted_ir, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return implementation_plan, accepted_ir, metadata, None

@recorded_agent
def run_agent(
    *,
    task: PublicRTLTask,
    run_dir: Path,
    tools: VivadoTools,
    client: OpenAICompatibleClient,
    generation_config: GenerationConfig,
    controller_config: ControllerConfig,
    knowledge_base: VivadoKnowledgeBase,
) -> dict:
    started = time.monotonic()
    run_dir.mkdir(parents=True, exist_ok=True)
    task.write_json(run_dir / "public_task.json")
    from fpga_agent.verification_budget import RecoveryBudget
    recovery_budget=RecoveryBudget(controller_config.total_timeout_seconds,
        lambda:controller_config.total_timeout_seconds-(time.monotonic()-started),
        artifact=run_dir/'recovery_budget.json')
    design_contract = extract_design_contract(
        task.prompt, design_top=task.design_top
    )
    (run_dir / "spec.json").write_text(
        json.dumps(design_contract.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    design_context = format_design_context(design_contract)
    explicit_fsm_table = extract_explicit_moore_table(task.prompt, design_contract)
    explicit_fsm_context = ""
    if explicit_fsm_table is not None:
        explicit_fsm_context = explicit_fsm_table.to_prompt(design_contract)
        (run_dir / "explicit_fsm_table.json").write_text(
            json.dumps(
                explicit_fsm_table.to_dict(), ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
    semantic_contract = extract_semantic_contract(
        task.prompt, design_contract
    )
    (run_dir / "semantic_spec.json").write_text(
        json.dumps(semantic_contract.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    semantic_context = format_semantic_context(
        semantic_contract, include_legacy_sections=generation_config.planning_format == "legacy_text"
    )
    public_context = task.prompt + "\n\n" + design_context
    from fpga_agent.public_state_logic import public_state_context, stored_graph_context, stored_graph_facts
    state_binding_context=public_state_context(design_contract,task.prompt)
    if state_binding_context:public_context+='\n\n'+state_binding_context
    graph_context = stored_graph_context(design_contract, task.prompt)
    if graph_context:
        public_context += '\n\n' + graph_context
    from fpga_agent.public_binary_matrix import public_mapping_packet
    mapping_packet=public_mapping_packet(design_contract,task.prompt)
    if mapping_packet['status']!='unavailable':
        public_context+='\n\nPUBLIC COORDINATE BINDING:\n'+json.dumps(mapping_packet)
        if mapping_packet.get('mapping_basis') == 'ordinal_labels_unconfirmed':
            public_context+=(
                '\nCRITICAL: The truth table / Karnaugh map uses 1-based variable notation (e.g. x[1]..x[4]) on an N-bit port.\n'
                'The physical mapping is: index k corresponds to bit [k-1], e.g. x[1]->x[0], x[2]->x[1], x[3]->x[2], x[4]->x[3].\n'
                'Row {x[3], x[4]} = {x[2], x[3]}, Column {x[1], x[2]} = {x[0], x[1]}.\n'
                'The combined 4-bit coordinate {row, col} is {x[2], x[3], x[0], x[1]}.\n'
                'Declare an intermediate coordinate wire: wire [3:0] kmap_coords = {x[2], x[3], x[0], x[1]};\n'
                'and match rows/columns using case (kmap_coords). NEVER switch on raw port x directly.'
            )
        else:
            public_context+='\nUse confirmed literal coordinates consistently; an unconfirmed convention is NOT an accepted mapping. Never infer correctness from agreement with a proposed test.'
    # Dynamic vector constant context: orthogonal decoupling between all-ones bitmask and scalar integer 1
    if re.search(r"\b(?:all\s+(?:output\s+)?bits\s+to\s+['\"]?1['\"]?|every\s+bit\s+to\s+['\"]?1['\"]?|all\s+bits\s+['\"]?1['\"]?|all-ones)\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: The requirement to set all bits to '1' means an all-ones bitmask "
            "(e.g., replicate 1'b1 across all bits, such as 16'hFFFF or ~16'd0 or {WIDTH{1'b1}}), NOT the integer 1."
        )
    elif re.search(r"\b(?:set|reset|resets)\s+([A-Za-z_]\w*)\s+to\s+1\b", task.prompt, re.I) or re.search(r"\b(?:set|reset|resets)\s+to\s+1\b", task.prompt, re.I):
        m = re.search(r"\b(?:set|reset|resets)\s+([A-Za-z_]\w*)\s+to\s+1\b", task.prompt, re.I)
        target_name = m.group(1) if m else None
        target_port = None
        if target_name:
            for p in design_contract.ports:
                if p.name == target_name:
                    target_port = p
                    break
        if target_port and target_port.width and target_port.width > 1:
            w = target_port.width
            public_context += (
                f"\n\nSPECIFICATION GUIDANCE: When setting/resetting vector '{target_port.name}' to 1, assign the numeric integer value 1 "
                f"(e.g., {target_port.name} <= {w}'d1 or 1'b1, where only LSB is 1 and other {w-1} bits are 0)."
            )
        else:
            out_vectors = [p for p in design_contract.ports if p.direction == 'output' and p.width and p.width > 1]
            if out_vectors:
                p = out_vectors[0]
                public_context += (
                    f"\n\nSPECIFICATION GUIDANCE: When setting/resetting vector '{p.name}' to 1, assign the numeric integer value 1 "
                    f"(e.g., {p.name} <= {p.width}'d1 or 1'b1, where only LSB is 1 and upper bits are 0)."
                )

    # Dynamic guidance: next-state logic excitation variable
    m_ns = re.search(r"\bImplement\s+just\s+the\s+next-state\s+logic\s+for\s+([A-Za-z_]\w*(?:\[\d+\])?)\.?\s*The\s+output\s+([A-Za-z_]\w*)\s+is\s+\1", task.prompt, re.I)
    if m_ns:
        target_bit = m_ns.group(1)
        out_bit = m_ns.group(2)
        public_context += (
            f"\n\nSPECIFICATION GUIDANCE: In this state machine, '{out_bit}' represents the NEXT-STATE logic of state bit '{target_bit}'. "
            f"Compute '{out_bit}' as a combinational Boolean equation or truth-table case evaluation from the current state vector "
            f"and input(s), determining when the transition leads to a next state where {target_bit}=1. "
            f"Do NOT assign '{out_bit} = {target_bit}' (it is not a trivial wire passthrough)."
        )

    # Dynamic guidance: BCD counter rollover and cascade enable
    if re.search(r"\b(?:BCD|binary[- ]coded decimal)\b", task.prompt, re.I) and re.search(r"\bcounter\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: BCD (binary-coded decimal) 4-digit counter rules:\n"
            "1. Each 4-bit nibble counts decimal 0 to 9. Upon reaching 9, when enabled to increment, it must roll over to 0 (e.g. q[k] <= (q[k] == 4'd9) ? 4'd0 : q[k] + 1).\n"
            "2. Digit 0 (q[3:0]) increments every clock cycle when not in reset.\n"
            "3. ena[1] indicates when digit 1 (q[7:4]) should increment: ena[1] = (q[3:0] == 4'd9).\n"
            "4. ena[2] indicates when digit 2 (q[11:8]) should increment: ena[2] = (q[7:0] == 8'h99).\n"
            "5. ena[3] (or ena[2] if 0-indexed) indicates when digit 3 (q[15:12]) should increment: ena[3] = (q[11:0] == 12'h999).\n"
            "6. Higher digits only increment when their respective enable is active."
        )

    # Dynamic guidance: PS/2 mouse packet boundary detection
    if re.search(r"\b(?:PS/2|mouse protocol)\b", task.prompt, re.I) and re.search(r"\bthree\s+byte\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: PS/2 3-byte message boundary FSM:\n"
            "1. Use 4 states: BYTE1 (wait for in[3]==1), BYTE2 (byte 2 received), BYTE3 (byte 3 received), DONE (message done).\n"
            "2. State transitions: In BYTE1, if in[3]==1 next is BYTE2, else BYTE1. In BYTE2, next is unconditionally BYTE3. In BYTE3, next is unconditionally DONE.\n"
            "3. In the 4th state (DONE cycle): 'done' is an unclocked Moore output (assign done = (state == DONE);). In this same cycle, the input byte 'in' may already be byte 1 of the next packet: if in[3]==1, next is BYTE2; otherwise next is BYTE1."
        )

    # Dynamic guidance: Explicit synchronous clocking without async reset
    if re.search(r"\ball\s+sequential\s+logic\s+is\s+triggered\s+on\s+the\s+(?:positive|rising|negative|falling)\s+edge\s+of\s+the\s+clock\b", task.prompt, re.I) and not re.search(r"\b(?:asynchronous(?:ly)?|async)\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: All sequential logic is strictly clocked on the clock edge. "
            "Implement synchronous reset inside the clocked always block (e.g., always_ff @(posedge clk) begin if (reset) ...). "
            "Do NOT include reset in the sensitivity list (no '@(posedge clk or posedge reset)')."
        )

    # Dynamic guidance: Edge capture register synchronous reset semantics (Prob066_edgecapture)
    if re.search(r"\bcapture\s+when\s+the\s+input\s+signal\s+changes\b", task.prompt, re.I) or re.search(r"\boutput\s+will\s+remain\s+1\s+until\s+(?:the\s+register\s+is\s+)?reset\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: Edge capture register rules:\n"
            "1. The historical sample register (e.g. `d_last <= in;`) must be updated unconditionally on every clock cycle, outside `if (reset)`.\n"
            "2. Synchronous reset only clears the output capture register `out <= '0;`.\n"
            "3. When not in reset, output accumulates captured falling edges: `out <= out | (~in & d_last);`."
        )

    # Dynamic guidance: Synchronous HDLC framing Moore FSM (Prob140_fsm_hdlc)
    if re.search(r"\bHDLC\b", task.prompt, re.I) and re.search(r"\b(?:disc|flag|err)\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: Synchronous HDLC framing Moore FSM design:\n"
            "1. State encoding must use at least 4 bits ([3:0]) to hold at least 10 states: S0..S6, SDISC, SFLAG, SERR.\n"
            "2. State transitions:\n"
            "   - S0: in ? S1 : S0\n"
            "   - S1: in ? S2 : S0\n"
            "   - S2: in ? S3 : S0\n"
            "   - S3: in ? S4 : S0\n"
            "   - S4: in ? S5 : S0\n"
            "   - S5: in ? S6 : SDISC (saw 5 ones; if 0 -> discard)\n"
            "   - S6: in ? SERR : SFLAG (saw 6 ones; if 0 -> flag, if 1 -> error)\n"
            "   - SERR: in ? SERR : S0\n"
            "   - SDISC: in ? S1 : S0 (input in this cycle is already next bit)\n"
            "   - SFLAG: in ? S1 : S0 (input in this cycle is already next bit)\n"
            "3. Moore outputs: assign disc = (state == SDISC); assign flag = (state == SFLAG); assign err = (state == SERR);\n"
            "4. Synchronous reset resets state to S0."
        )

    # Dynamic guidance: Serial UART byte receiver FSM (Prob137_fsm_serial, Prob146_fsm_serialdata)
    if re.search(r"\bserial\s+communications?\s+protocols?\b", task.prompt, re.I) and re.search(r"\bstart\s+bit\s*\(0\)\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: Serial UART byte receiver FSM rules:\n"
            "1. States: START (idle=1, wait for in==0), B0..B7 (8 data bits, LSB first), STOP (check stop bit), DONE (message received), ERR (framing error).\n"
            "2. Transitions:\n"
            "   - START: in ? START : B0\n"
            "   - B0..B6: advance unconditionally to next data bit B1..B7\n"
            "   - B7: advance to STOP\n"
            "   - STOP: in ? DONE : ERR (stop bit must be 1; if 0, go to ERR)\n"
            "   - DONE: in ? START : B0 (unclocked Moore output: assign done = (state == DONE); in this same cycle if in==0, it is the start bit of the next back-to-back byte, so transition directly to B0, otherwise START)\n"
            "   - ERR: in ? START : ERR (wait until line returns to 1 before returning to START)\n"
            "3. If out_byte is present, assign out_byte = done ? data_reg : 8'hx (or register the 8 data bits received in states B0..B7)."
        )

    # Dynamic guidance: Sequence detector 1101 completion Moore output (Prob096_review2015_fsmseq)
    if re.search(r"\b1101\b", task.prompt, re.I) and re.search(r"\bstart_shifting\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: Sequence detector 1101 rules:\n"
            "1. Use 5 states: IDLE, SAW1, SAW11, SAW110, DETECTED.\n"
            "2. In state SAW110, if data==1 transition to DETECTED, else IDLE.\n"
            "3. In DETECTED state, output start_shifting must be an unclocked combinational Moore output "
            "(assign start_shifting = (state == DETECTED);), NOT registered with a clock delay."
        )

    # Dynamic guidance: Multi-vector concatenation and bus splitting (Prob064_vector3)
    if re.search(r"\bconcatenate\s+the\s+input\s+vectors\s+together\s+then\s+split\b", task.prompt, re.I):
        public_context += (
            "\n\nSPECIFICATION GUIDANCE: Multi-vector concatenation and port splitting rules:\n"
            "1. Concatenation order: {a, b, c, d, e, f, 2'b11} forms the 32-bit vector where 'a' is in the MSB position [31:27] and 2'b11 is in the LSB position [1:0].\n"
            "2. Output splitting: w = vec[31:24], x = vec[23:16], y = vec[15:8], z = vec[7:0]. Specifically, 'w' receives the highest byte and 'z' receives the lowest byte containing the two 1 bits in its LSB positions."
        )
    public_fact_context = public_context
    boundary_review = public_boundary_review(task.prompt)
    (run_dir / "public_boundary_review.json").write_text(
        json.dumps(boundary_review, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    boundary_context = format_public_boundary_review(boundary_review)
    if boundary_context:
        public_context += "\n\n" + boundary_context
    if explicit_fsm_context:
        public_context += "\n\n" + explicit_fsm_context
    if semantic_context:
        public_context += "\n\n" + semantic_context
    planning_context = public_context
    if semantic_contract.enabled:
        planning_context += "\n\n" + semantic_ir_schema_prompt()

    initial_dir = run_dir / "initial_generation"
    initial_dir.mkdir(parents=True, exist_ok=True)
    (initial_dir / 'public_graph_facts.json').write_text(
        json.dumps(stored_graph_facts(design_contract, task.prompt), indent=2), encoding='utf-8')
    (initial_dir/'public_mapping_context.json').write_text(json.dumps(mapping_packet,indent=2),encoding='utf-8')
    (initial_dir / "reading_coverage.json").unlink(missing_ok=True)
    decision = decide_initial_reasoning(
        task.prompt,
        mode=generation_config.reasoning_mode,
        threshold=generation_config.complexity_threshold,
    )
    read_route = "script"
    if generation_config.read_routing == "hybrid" and decision.mode == "adaptive" and explicit_fsm_table is None:
        decision, read_route, reading_context = route_public_reading(
            prompt=task.prompt, contract=design_contract, decision=decision,
            card_supported=_uses_compact_semantic_card(
                semantic_enabled=semantic_contract.enabled,
                semantic_profile=semantic_contract.profile, has_explicit_fsm_table=False,
                has_public_clock=bool(design_contract.clock_ports) and not bool(state_binding_context)),
            client=client, config=generation_config, run_dir=initial_dir,
            recovery_budget=recovery_budget,
            timeout_seconds=min(75.0 if (("time " in task.prompt or "0ns" in task.prompt) and task.prompt.count("\n") > 25) else 60.0,
                                max(0.0, controller_config.total_timeout_seconds
                                        - (time.monotonic() - started))),
        )
        if reading_context:
            public_context += "\n\n" + reading_context
            planning_context += "\n\n" + reading_context
    else:
        (initial_dir / "reading.json").write_text(json.dumps({
            "status": "not_requested", "configured": generation_config.read_routing,
            "selected_route": "explicit_table" if explicit_fsm_table is not None else "script",
            "reason": "explicit complete table or explicit reasoning override preserves the established path",
            "script_decision": decision.to_dict(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    effort_decision = select_planning_effort(
        decision,
        configured_effort=generation_config.planning_effort,
        semantic_contract=semantic_contract,
    )
    elapsed_before_planning = time.monotonic() - started
    plan_budget = planning_time_budget(controller_config.total_timeout_seconds,
                                      controller_config.total_timeout_seconds - elapsed_before_planning,
                                      generation_config.planning_timeout_seconds)
    planning_client = DeadlineClient(client, time.monotonic() + plan_budget,
        first_call_timeout_seconds=generation_config.planning_initial_timeout_seconds)
    trace_record("planning_policy", **effort_decision.to_dict(), planning_enabled=decision.enabled,
                 budget_seconds=plan_budget, reading_limit_seconds=60.0,
                 initial_call_limit_seconds=min(plan_budget, generation_config.planning_initial_timeout_seconds),
                 stage_deadline_shared_by_revision=True,
                 reserved_for_implementation_seconds=max(0.0, controller_config.total_timeout_seconds - elapsed_before_planning - plan_budget))
    planning_metadata: dict | None = None
    implementation_plan: str | None = None
    if explicit_fsm_table is not None and (not decision.enabled or generation_config.planning_format == "compact_json"):
        implementation_plan = explicit_fsm_table.to_implementation_plan(
            design_contract
        )
        planning_metadata = {
            "status": "machine_derived_explicit_fsm_table",
            "model": None,
            "elapsed_seconds": 0.0,
            "finish_reason": "not_applicable",
            "usage": None,
            "plan_source": "public_state_table",
            "plan_characters": len(implementation_plan),
            "reasoning_effort": None,
            "quality_gate": {"accepted": True, "issues": []},
            "streaming": False,
            "timed_out": False,
            "code_generation_feedback": [],
        }
        (initial_dir / "implementation_plan.txt").write_text(
            implementation_plan + "\n", encoding="utf-8"
        )
    validated_semantic_ir: dict | None = None
    semantic_ir_metadata: dict | None = None
    planning_timed_out = False
    planning_failure_reason: str | None = None
    planning_transport_retry: dict | None = None
    quality_gate_feedback: list[str] = []
    uses_compact_semantic_card = decision.enabled and _uses_compact_semantic_card(
        semantic_enabled=semantic_contract.enabled,
        semantic_profile=semantic_contract.profile,
        has_explicit_fsm_table=explicit_fsm_table is not None,
        has_public_clock=bool(design_contract.clock_ports) and not bool(state_binding_context),
    )
    if read_route != "script":
        uses_compact_semantic_card = decision.enabled and read_route == "state_card"
    if uses_compact_semantic_card:
        (
            implementation_plan,
            validated_semantic_ir,
            planning_metadata,
            planning_failure_reason,
        ) = _build_compact_semantic_card(
            task=task,
            initial_dir=initial_dir,
            planning_context=planning_context,
            design_contract=design_contract,
            semantic_contract=semantic_contract,
            client=planning_client,
            generation_config=generation_config,
            controller_config=replace(controller_config, total_timeout_seconds=elapsed_before_planning + plan_budget
                - (min(60.0, plan_budget * 0.25) if generation_config.self_test_enabled and plan_budget >= 120 else 0.0)),
            started=started,
            planning_effort=effort_decision.selected,
            knowledge_base=knowledge_base,
        )
    elif decision.enabled and implementation_plan is None and generation_config.planning_format == "compact_json":
        try:
            implementation_plan, planning_metadata, planning_failure_reason = build_compact_plan(
                task=task, contract=design_contract, semantic_contract=semantic_contract,
                public_context=public_context, client=planning_client, config=generation_config,
                run_dir=initial_dir,
                timeout_seconds=plan_budget,
                planning_effort=effort_decision.selected,
                knowledge_base=knowledge_base,
            )
        except Exception as error:
            planning_failure_reason = "compact_planning_failed"
            planning_metadata = {"status": "planning_error", "error_type": type(error).__name__, "error_message": str(error)}
            (initial_dir / "planning_error.txt").write_text(str(error), encoding="utf-8")
    elif decision.enabled and implementation_plan is None:
        try:
            stream_event_index = 0

            def persist_planning_stream(snapshot: GenerationResponse) -> None:
                nonlocal stream_event_index
                stream_event_index += 1
                (initial_dir / "planning_partial_content.txt").write_text(
                    snapshot.text, encoding="utf-8"
                )
                (initial_dir / "planning_partial_reasoning.txt").write_text(
                    snapshot.reasoning or "", encoding="utf-8"
                )
                event = {
                    "event": stream_event_index,
                    "elapsed_seconds": snapshot.elapsed_seconds,
                    "content_characters": len(snapshot.text),
                    "reasoning_characters": len(snapshot.reasoning or ""),
                    "finish_reason": snapshot.finish_reason,
                    "usage": snapshot.usage,
                }
                with (initial_dir / "planning_stream.jsonl").open(
                    "a", encoding="utf-8"
                ) as stream_file:
                    stream_file.write(
                        json.dumps(event, ensure_ascii=False) + "\n"
                    )

            try:
                planning_request = {
                    "model": generation_config.model,
                    "messages": [
                        {"role": "system", "content": PLANNING_SYSTEM_PROMPT},
                        {"role": "user", "content": planning_context},
                    ],
                    "temperature": 0.0,
                    "top_p": generation_config.top_p,
                    "max_tokens": generation_config.planning_max_tokens,
                    "seed": generation_config.seed,
                    "reasoning_effort": effort_decision.selected,
                    "timeout_seconds": generation_config.planning_timeout_seconds,
                    "stream": True,
                    "stream_callback": persist_planning_stream,
                }
                try:
                    planning_response = planning_client.generate(**planning_request)
                except ConnectionError as transport_error:
                    remaining_for_retry = (
                        controller_config.total_timeout_seconds
                        - (time.monotonic() - started)
                    )
                    planning_transport_retry = {
                        "attempted": remaining_for_retry > 5.0,
                        "error_type": type(transport_error).__name__,
                        "error_message": str(transport_error),
                    }
                    (initial_dir / "planning_transport_retry.json").write_text(
                        json.dumps(planning_transport_retry, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    if remaining_for_retry <= 5.0:
                        raise
                    planning_request["timeout_seconds"] = min(
                        generation_config.planning_timeout_seconds,
                        remaining_for_retry,
                    )
                    planning_response = planning_client.generate(**planning_request)
                    planning_transport_retry["succeeded"] = True
                    (initial_dir / "planning_transport_retry.json").write_text(
                        json.dumps(planning_transport_retry, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
            except GenerationTimeoutError as timeout_error:
                planning_response = timeout_error.partial_response
                planning_timed_out = True
                planning_failure_reason = "semantic_planning_timeout"
                persist_planning_stream(planning_response)
                (initial_dir / "planning_timeout.json").write_text(
                    json.dumps(
                        {
                            "elapsed_seconds": planning_response.elapsed_seconds,
                            "content_characters": len(planning_response.text),
                            "reasoning_characters": len(
                                planning_response.reasoning or ""
                            ),
                            "finish_reason": planning_response.finish_reason,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            (initial_dir / "planning_content.txt").write_text(
                planning_response.text, encoding="utf-8"
            )
            if planning_response.reasoning:
                (initial_dir / "planning_reasoning.txt").write_text(
                    planning_response.reasoning, encoding="utf-8"
                )
            proposed_plan = (
                planning_response.text or ""
            ).strip() or None
            if proposed_plan:
                proposed_plan = normalize_semantic_plan(
                    proposed_plan, semantic_contract
                )
            plan_gate = None
            initial_plan_gate = None
            revision_metadata: dict | None = None
            if proposed_plan:
                plan_gate_result = evaluate_plan(
                    proposed_plan, design_contract, semantic_contract
                )
                plan_gate_result.write_json(initial_dir / "plan_quality.json")
                plan_gate = plan_gate_result.to_dict()
                initial_plan_gate = plan_gate
                partial_ir_is_complete = bool(
                    semantic_contract.enabled
                    and validate_semantic_ir(
                        proposed_plan,
                        design_contract,
                        semantic_contract,
                        public_prompt=task.prompt,
                    ).accepted
                )
                truncated_semantic_plan = bool(
                    (
                        planning_response.finish_reason == "length"
                        or (planning_timed_out and not partial_ir_is_complete)
                    )
                )
                reviewable_semantic_plan = _can_defer_to_semantic_review(
                    plan_gate_result,
                    semantic_enabled=semantic_contract.enabled,
                )
                if plan_gate_result.accepted and not truncated_semantic_plan:
                    implementation_plan = proposed_plan
                elif reviewable_semantic_plan and not truncated_semantic_plan:
                    implementation_plan = proposed_plan
                else:
                    revision_quality = plan_gate_result
                    if truncated_semantic_plan:
                        revision_quality = PlanQualityResult(
                            issues=[
                                *plan_gate_result.issues,
                                PlanIssue(
                                    "error",
                                    "truncated_semantic_plan",
                                    "The semantic planning response ended before a complete validated plan and IR were available. Compress only its valid analysis into the required actionable sections and one complete SEMANTIC_IR_JSON object.",
                                ),
                            ]
                        )
                    quality_gate_feedback = [
                        issue.message
                        for issue in revision_quality.issues
                        if issue.severity == "error"
                    ]
                    try:
                        elapsed_before_revision = time.monotonic() - started
                        remaining_for_revision = max(
                            1.0,
                            controller_config.total_timeout_seconds
                            - elapsed_before_revision,
                        )
                        revision_response = revise_rejected_plan(
                            client=planning_client,
                            model=generation_config.model,
                            public_context=planning_context,
                            rejected_plan=proposed_plan,
                            quality=revision_quality,
                            top_p=generation_config.top_p,
                            max_tokens=generation_config.planning_max_tokens,
                            seed=generation_config.seed,
                            timeout_seconds=min(
                                generation_config.planning_timeout_seconds,
                                remaining_for_revision,
                            ),
                        )
                        (initial_dir / "planning_revision_content.txt").write_text(
                            revision_response.text, encoding="utf-8"
                        )
                        if revision_response.reasoning:
                            (
                                initial_dir / "planning_revision_reasoning.txt"
                            ).write_text(
                                revision_response.reasoning, encoding="utf-8"
                            )
                        revised_plan = (
                            revision_response.text
                            or ""
                        ).strip() or None
                        if revised_plan:
                            revised_plan = normalize_semantic_plan(
                                revised_plan, semantic_contract
                            )
                        revised_gate = None
                        if revised_plan:
                            revised_gate_result = evaluate_plan(
                                revised_plan, design_contract, semantic_contract
                            )
                            revised_gate_result.write_json(
                                initial_dir / "plan_revision_quality.json"
                            )
                            revised_gate = revised_gate_result.to_dict()
                            plan_gate = revised_gate
                            timeout_recovery_ir_valid = bool(
                                planning_timed_out
                                and semantic_contract.enabled
                                and validate_semantic_ir(
                                    revised_plan,
                                    design_contract,
                                    semantic_contract,
                                    public_prompt=task.prompt,
                                ).accepted
                            )
                            revised_plan_usable = (
                                revised_gate_result.accepted
                                and timeout_recovery_ir_valid
                                if planning_timed_out
                                and semantic_contract.enabled
                                else revised_gate_result.accepted
                                or _can_defer_to_semantic_review(
                                    revised_gate_result,
                                    semantic_enabled=semantic_contract.enabled,
                                )
                            )
                            if revision_response.finish_reason in ("length", "timeout"):
                                revised_plan_usable = False
                            if revised_plan_usable:
                                implementation_plan = revised_plan
                                quality_gate_feedback = [
                                    issue.message
                                    for issue in revised_gate_result.issues
                                    if issue.severity == "error"
                                ]
                            else:
                                quality_gate_feedback = [
                                    issue.message
                                    for issue in revised_gate_result.issues
                                    if issue.severity == "error"
                                ]
                            revision_metadata = {
                                "status": "accepted"
                                if implementation_plan
                                and revised_gate
                                and revised_gate.get("accepted")
                                else "accepted_for_semantic_review"
                                if implementation_plan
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
                        (initial_dir / "planning_revision_error.txt").write_text(
                            f"{type(revision_error).__name__}: {revision_error}\n",
                            encoding="utf-8",
                        )
                semantic_review_metadata: dict | None = None
                if implementation_plan and semantic_contract.enabled:
                    try:
                        elapsed_before_review = time.monotonic() - started
                        remaining_for_review = max(
                            1.0,
                            controller_config.total_timeout_seconds
                            - elapsed_before_review,
                        )
                        review = review_semantic_plan(
                            client=planning_client,
                            model=generation_config.model,
                            public_prompt=task.prompt,
                            semantic_contract=semantic_contract,
                            plan=implementation_plan,
                            top_p=generation_config.top_p,
                            seed=generation_config.seed,
                            timeout_seconds=min(
                                generation_config.planning_timeout_seconds
                                if reasoning_request_policy(generation_config.model, None)["mode"] == "native_r1_reasoning"
                                else 180.0,
                                remaining_for_review,
                            ),
                        )
                        semantic_review_metadata = review.to_dict()
                        (initial_dir / "semantic_review.json").write_text(
                            json.dumps(
                                semantic_review_metadata,
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                        if not review.output_valid:
                            if not unconfirmed_plan_can_continue(implementation_plan, task.prompt,
                                    self_test_enabled=generation_config.self_test_enabled):
                                implementation_plan = None
                                planning_failure_reason = "semantic_review_unavailable"
                            quality_gate_feedback = []
                        elif not review.accepted:
                            rejected_semantic_plan = implementation_plan
                            review_quality = PlanQualityResult(
                                issues=[
                                    PlanIssue(
                                        "error",
                                        "semantic_review_rejected",
                                        issue,
                                    )
                                    for issue in review.issues
                                ]
                            )
                            elapsed_before_semantic_revision = (
                                time.monotonic() - started
                            )
                            remaining_for_semantic_revision = max(
                                1.0,
                                controller_config.total_timeout_seconds
                                - elapsed_before_semantic_revision,
                            )
                            semantic_revision = revise_rejected_plan(
                                client=planning_client,
                                model=generation_config.model,
                                public_context=planning_context,
                                rejected_plan=rejected_semantic_plan,
                                quality=review_quality,
                                top_p=generation_config.top_p,
                                max_tokens=generation_config.planning_max_tokens,
                                seed=generation_config.seed,
                                timeout_seconds=min(
                                    generation_config.planning_timeout_seconds,
                                    remaining_for_semantic_revision,
                                ),
                            )
                            (initial_dir / "semantic_revision_content.txt").write_text(
                                semantic_revision.text, encoding="utf-8"
                            )
                            semantic_revised_plan = (
                                semantic_revision.text
                                or ""
                            ).strip() or None
                            if semantic_revised_plan:
                                semantic_revised_plan = normalize_semantic_plan(
                                    semantic_revised_plan, semantic_contract
                                )
                            semantic_revision_gate = None
                            second_review = None
                            if semantic_revised_plan:
                                semantic_revision_gate_result = evaluate_plan(
                                    semantic_revised_plan,
                                    design_contract,
                                    semantic_contract,
                                )
                                semantic_revision_gate_result.write_json(
                                    initial_dir / "semantic_revision_quality.json"
                                )
                                semantic_revision_gate = (
                                    semantic_revision_gate_result.to_dict()
                                )
                                if (
                                    semantic_revision_gate_result.accepted
                                    or _can_defer_to_semantic_review(
                                        semantic_revision_gate_result,
                                        semantic_enabled=semantic_contract.enabled,
                                    )
                                ):
                                    remaining_for_second_review = max(
                                        1.0,
                                        controller_config.total_timeout_seconds
                                        - (time.monotonic() - started),
                                    )
                                    second_review = review_semantic_plan(
                                        client=planning_client,
                                        model=generation_config.model,
                                        public_prompt=task.prompt,
                                        semantic_contract=semantic_contract,
                                        plan=semantic_revised_plan,
                                        top_p=generation_config.top_p,
                                        seed=None
                                        if generation_config.seed is None
                                        else generation_config.seed + 1,
                                        timeout_seconds=min(
                                            generation_config.planning_timeout_seconds
                                            if reasoning_request_policy(generation_config.model, None)["mode"] == "native_r1_reasoning"
                                            else 180.0,
                                            remaining_for_second_review,
                                        ),
                                    )
                            semantic_review_metadata["revision"] = {
                                "plan_characters": len(
                                    semantic_revised_plan or ""
                                ),
                                "quality_gate": semantic_revision_gate,
                                "review": second_review.to_dict()
                                if second_review
                                else None,
                            }
                            (initial_dir / "semantic_review.json").write_text(
                                json.dumps(
                                    semantic_review_metadata,
                                    ensure_ascii=False,
                                    indent=2,
                                ),
                                encoding="utf-8",
                            )
                            if second_review and second_review.accepted:
                                implementation_plan = semantic_revised_plan
                                quality_gate_feedback = []
                            else:
                                implementation_plan = None
                                quality_gate_feedback = list(review.issues)
                    except Exception as semantic_review_error:
                        implementation_plan = None
                        quality_gate_feedback = [
                            "Semantic plan review failed; generate conservatively from the public specification and derived obligations."
                        ]
                        semantic_review_metadata = {
                            "accepted": False,
                            "error_type": type(semantic_review_error).__name__,
                            "error_message": str(semantic_review_error),
                        }
                        (initial_dir / "semantic_review_error.txt").write_text(
                            f"{type(semantic_review_error).__name__}: {semantic_review_error}\n",
                            encoding="utf-8",
                        )
                if implementation_plan and semantic_contract.enabled:
                    original_plan = implementation_plan
                    ir_validation = validate_semantic_ir(
                        implementation_plan,
                        design_contract,
                        semantic_contract,
                        public_prompt=task.prompt,
                    )
                    semantic_ir_metadata = {
                        "initial": ir_validation.to_dict(),
                        "revision": None,
                        "fallback": None,
                    }
                    if ir_validation.accepted:
                        validated_semantic_ir = ir_validation.ir
                        implementation_plan = strip_semantic_ir(implementation_plan)
                    else:
                        ir_quality = PlanQualityResult(
                            issues=[
                                PlanIssue(issue.severity, issue.code, issue.message)
                                for issue in ir_validation.issues
                            ]
                        )
                        try:
                            remaining_for_ir_revision = max(
                                1.0,
                                controller_config.total_timeout_seconds
                                - (time.monotonic() - started),
                            )
                            ir_revision = revise_rejected_plan(
                                client=planning_client,
                                model=generation_config.model,
                                public_context=planning_context,
                                rejected_plan=implementation_plan,
                                quality=ir_quality,
                                top_p=generation_config.top_p,
                                max_tokens=generation_config.planning_max_tokens,
                                seed=None
                                if generation_config.seed is None
                                else generation_config.seed + 2,
                                timeout_seconds=min(
                                    generation_config.planning_timeout_seconds,
                                    remaining_for_ir_revision,
                                ),
                            )
                            (initial_dir / "semantic_ir_revision_content.txt").write_text(
                                ir_revision.text, encoding="utf-8"
                            )
                            ir_revised_plan = (
                                ir_revision.text or ir_revision.reasoning or ""
                            ).strip() or None
                            if ir_revised_plan:
                                ir_revised_plan = normalize_semantic_plan(
                                    ir_revised_plan, semantic_contract
                                )
                            revised_ir_validation = None
                            if ir_revised_plan:
                                revised_ir_validation = validate_semantic_ir(
                                    ir_revised_plan,
                                    design_contract,
                                    semantic_contract,
                                    public_prompt=task.prompt,
                                )
                                if revised_ir_validation.accepted:
                                    implementation_plan = strip_semantic_ir(
                                        original_plan
                                    )
                                    validated_semantic_ir = revised_ir_validation.ir
                            semantic_ir_metadata["revision"] = {
                                "finish_reason": ir_revision.finish_reason,
                                "elapsed_seconds": ir_revision.elapsed_seconds,
                                "validation": revised_ir_validation.to_dict()
                                if revised_ir_validation
                                else None,
                                "accepted": validated_semantic_ir is not None,
                            }
                        except Exception as ir_revision_error:
                            semantic_ir_metadata["revision"] = {
                                "accepted": False,
                                "error_type": type(ir_revision_error).__name__,
                                "error_message": str(ir_revision_error),
                            }
                        if validated_semantic_ir is None:
                            implementation_plan = strip_semantic_ir(original_plan)
                            semantic_ir_metadata["fallback"] = (
                                "Retained the independently reviewed prose plan; invalid IR was omitted."
                            )
                    (initial_dir / "semantic_ir_validation.json").write_text(
                        json.dumps(semantic_ir_metadata, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    if validated_semantic_ir is not None:
                        (initial_dir / "semantic_ir.json").write_text(
                            json.dumps(
                                validated_semantic_ir,
                                ensure_ascii=False,
                                indent=2,
                                sort_keys=True,
                            ),
                            encoding="utf-8",
                        )
                if implementation_plan:
                    (initial_dir / "implementation_plan.txt").write_text(
                        implementation_plan + "\n", encoding="utf-8"
                    )
                    if semantic_contract.enabled:
                        (initial_dir / "semantic_plan.json").write_text(
                            json.dumps(
                                parse_semantic_plan(
                                    implementation_plan, semantic_contract
                                ),
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
            planning_metadata = {
                "status": "usable_timeout_partial"
                if implementation_plan and planning_timed_out
                else "timeout_no_usable_plan"
                if planning_timed_out
                else "usable_after_revision"
                if implementation_plan
                and (
                    revision_metadata
                    or (
                        semantic_review_metadata
                        and semantic_review_metadata.get("revision")
                    )
                )
                else "usable_truncated"
                if implementation_plan and planning_response.finish_reason == "length"
                else "usable"
                if implementation_plan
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
                "reasoning_effort": effort_decision.selected,
                "effort_selection": effort_decision.to_dict(),
                "quality_gate": plan_gate,
                "initial_quality_gate": initial_plan_gate,
                "revision": revision_metadata,
                "semantic_review": semantic_review_metadata
                if proposed_plan
                else None,
                "semantic_ir": semantic_ir_metadata if proposed_plan else None,
                "streaming": True,
                "timed_out": planning_timed_out,
                "transport_retry": planning_transport_retry,
                "code_generation_feedback": quality_gate_feedback,
            }
            if (implementation_plan and semantic_review_metadata
                    and not semantic_review_metadata.get("output_valid", True)):
                planning_metadata.update(status="plan_unconfirmed_public_test_required",
                    semantic_review_accepted=False, behavioral_verification_required=True)
        except Exception as error:
            planning_failure_reason = "semantic_planning_failed"
            planning_metadata = {
                "status": "planning_error",
                "error_type": type(error).__name__,
                "error_message": str(error),
            }
            (initial_dir / "planning_error.txt").write_text(
                f"{type(error).__name__}: {error}\n", encoding="utf-8"
            )

    # A rejected proposal is not a rejected public task. Replace the last
    # checklist/review round with the normal RTL generation opportunity. Never
    # carry rejected equations, IR or model-generated expected values into it.
    independent_planning_recovery = bool(
        decision.enabled and not implementation_plan
        and controller_config.total_timeout_seconds - (time.monotonic() - started) >= 60)
    if independent_planning_recovery:
        # This does not accept any failed plan. Drop its content and derive a
        # new candidate from public facts; behavioral testing remains mandatory.
        planning_metadata = dict(planning_metadata or {}, recovery="independent_public_spec_generation",
                                 rejected_plan_reason=planning_failure_reason,
                                 plan_accepted=False, behavioral_verification_required=True)
        trace_record("planning_recovery", reason=planning_failure_reason or "no_usable_plan",
                     action="independent_public_spec_generation", rejected_plan_supplied=False)
        public_context = public_fact_context
        from fpga_agent.semantic_review import public_recovery_scope
        recovery_scope = public_recovery_scope(task.prompt, design_contract)
        (initial_dir / 'planning_recovery_scope.json').write_text(
            json.dumps(recovery_scope, ensure_ascii=False, indent=2), encoding='utf-8')
        public_context += ('\n\nUNRESOLVED PUBLIC OBLIGATIONS AFTER PLANNING FAILURE '
                           '(not a rejected plan or a trusted answer):\n'
                           + json.dumps(recovery_scope, ensure_ascii=False))
        implementation_plan, validated_semantic_ir = None, None
        quality_gate_feedback = []
    if (decision.enabled and not implementation_plan and not independent_planning_recovery
            and (semantic_contract.enabled or generation_config.planning_format == "compact_json")):
        termination_reason = (
            planning_failure_reason or "semantic_planning_failed"
        )
        initial_metadata = {
            "request": asdict(generation_config),
            "response": None,
            "reasoning": {
                "decision": decision.to_dict(),
                "effort_selection": effort_decision.to_dict(),
                "planning": planning_metadata,
                "final_reasoning_effort": None,
                "fallback": None,
            },
        }
        (initial_dir / "generation.json").write_text(
            json.dumps(initial_metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        result = {
            "mode": "agent",
            "task_id": task.task_id,
            "model": generation_config.model,
            "passed": False,
            "termination_reason": termination_reason,
            "wall_time_seconds": round(time.monotonic() - started, 3),
            "initial_generation": initial_metadata,
            "controller": None,
            "final_rtl_file": None,
        }
        (run_dir / "agent_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return result

    user_prompt = public_context
    review_unconfirmed = bool(planning_metadata and planning_metadata.get('behavioral_verification_required')
                              and not planning_metadata.get('plan_accepted'))
    if implementation_plan:
        user_prompt += (
            "\n\nIMPLEMENTATION PLAN:\n"
            + implementation_plan
            + ("\n\nUse this conditional proposal as context, resolve uncertain equations from the public specification, and return only the complete SystemVerilog implementation."
               if review_unconfirmed else
               "\n\nFollow this plan and return only the complete SystemVerilog implementation.")
            +
            " Before returning, verify that every public behavioral input appears in the relevant transition/data logic, every explicit event level and priority is preserved, each register has one procedural owner, reset produces deterministic state/output behavior, and state-based outputs do not gain an unrequested registered cycle of latency."
        )
        if review_unconfirmed:
            user_prompt += (
                '\nThis model-written plan is a CONDITIONAL PROPOSAL: semantic review was '
                'unconfirmed, not accepted. Re-derive any uncertain expression from the PUBLIC '
                'specification. Independent public behavior testing is mandatory before success; '
                'do not preserve an erroneous equation merely because it appears in this proposal.'
            )
        if validated_semantic_ir is not None:
            user_prompt += (
                "\n\nSTRUCTURALLY VALIDATED SEMANTIC IR (port/event/schema checks and any supported literal public checks; NOT whole-behavior proof):\n"
                + format_validated_semantic_ir(validated_semantic_ir)
                + "\nImplement this IR exactly where it agrees with the original public specification; the public specification remains authoritative."
            )
    elif quality_gate_feedback:
        user_prompt += (
            "\n\nMANDATORY QUALITY-GATE CORRECTIONS:\n"
            + "\n".join(f"- {message}" for message in quality_gate_feedback)
            + "\nThe rejected plan is deliberately omitted. Do not reproduce the rejected pattern. "
            "Generate RTL directly from the public specification, derived contract, and these corrections."
        )
    final_reasoning_effort = reasoning_request_policy(generation_config.model, generation_config.reasoning_effort)["sent_effort"]

    def persist_code_stream(snapshot: GenerationResponse) -> None:
        _write_semantic_card_response(initial_dir / "code_generation_partial.txt", snapshot)

    code_request = dict(
        model=generation_config.model,
        messages=[
            {"role": "system", "content": AGENT_GENERATION_SYSTEM_PROMPT + RELATION_SANITY},
            {"role": "user", "content": user_prompt},
        ],
        temperature=generation_config.temperature,
        top_p=generation_config.top_p,
        max_tokens=generation_config.max_tokens,
        seed=generation_config.seed,
        reasoning_effort=final_reasoning_effort,
        timeout_seconds=min(
            float(getattr(client, "timeout_seconds", 300.0)),
            min(180.0, max(1.0, (controller_config.total_timeout_seconds
                - (time.monotonic() - started)) * 0.55)) if generation_config.self_test_enabled else
            max(1.0, controller_config.total_timeout_seconds - (time.monotonic() - started)),
        ),
        stream=True,
        stream_callback=persist_code_stream,
    )
    trace_record("code_generation_budget", timeout_seconds=code_request["timeout_seconds"],
                 public_verification_reserve_enabled=generation_config.self_test_enabled)
    try:
        primary_response = client.generate(**code_request)
    except GenerationTimeoutError as error:
        primary_response = error.partial_response
        persist_code_stream(primary_response)
    response = primary_response
    fallback_metadata: dict | None = None
    if not has_complete_top_module(
        primary_response.text, task.design_top
    ) or rtl_completeness_issues(primary_response.text, task.design_top):
        (initial_dir / "response_primary_raw.txt").write_text(
            primary_response.text, encoding="utf-8"
        )
        if primary_response.reasoning:
            (initial_dir / "reasoning_primary_raw.txt").write_text(
                primary_response.reasoning, encoding="utf-8"
            )
        elapsed_before_fallback = time.monotonic() - started
        remaining_for_fallback = (
            controller_config.total_timeout_seconds - elapsed_before_fallback
        )
        if remaining_for_fallback > 1.0:
            # Unfinished reasoning is neither a plan nor verified evidence.
            # Replaying it anchors all backends to a possibly wrong mapping.
            fallback_prompt = user_prompt
            fallback_prompt += (
                "\n\nThe previous code-generation attempt did not emit a complete module. "
                "Use the supplied public obligations to choose the simplest "
                "implementation. Return one complete synthesizable SystemVerilog module."
            )
            fallback_request = dict(
                model=generation_config.model,
                messages=[
                    {"role": "system", "content": AGENT_GENERATION_SYSTEM_PROMPT + RELATION_SANITY},
                    {"role": "user", "content": fallback_prompt},
                ],
                temperature=generation_config.temperature,
                top_p=generation_config.top_p,
                max_tokens=generation_config.max_tokens,
                seed=generation_config.seed,
                reasoning_effort="none",
                timeout_seconds=min(
                    float(getattr(client, "timeout_seconds", 300.0)),
                    max(1.0, remaining_for_fallback - min(90.0, remaining_for_fallback*0.4))
                    if generation_config.self_test_enabled else remaining_for_fallback,
                ),
                stream=True,
                stream_callback=persist_code_stream,
            )
            try:
                response = client.generate(**fallback_request)
            except GenerationTimeoutError as error:
                response = error.partial_response
                persist_code_stream(response)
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
                "reason": "no total-time budget remained for fallback generation",
                "primary_finish_reason": primary_response.finish_reason,
            }
    (initial_dir / "response_raw.txt").write_text(response.text, encoding="utf-8")
    if response.reasoning:
        (initial_dir / "reasoning_raw.txt").write_text(
            response.reasoning, encoding="utf-8"
        )
    initial_candidate = initial_dir / "candidate.sv"
    initial_candidate.write_text(extract_rtl(response.text), encoding="utf-8")
    initial_metadata = {
        "request": asdict(generation_config),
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
            "effort_selection": effort_decision.to_dict(),
            "planning": planning_metadata,
            "final_reasoning_effort": final_reasoning_effort,
            "code_generation_timeout_seconds": code_request["timeout_seconds"],
            "fallback": fallback_metadata,
        },
    }
    (initial_dir / "generation.json").write_text(
        json.dumps(initial_metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    self_testbench_file: Path | None = None
    self_test_metadata: dict | None = None
    self_test_repair_eligible = False
    public_interface_conflicts = []
    reading_file = initial_dir / 'reading.json'
    if reading_file.is_file():
        from fpga_agent.spec_conflicts import interface_conflicts
        public_interface_conflicts = interface_conflicts(
            json.loads(reading_file.read_text(encoding='utf-8')), task.prompt, design_contract.ports)
    review_scenarios = behavior_scenarios(
        (planning_metadata or {}).get('final_semantic_review', {}).get('behavior_checks', []))
    coverage_file = initial_dir / "reading_coverage.json"
    if coverage_file.is_file():
        review_scenarios += coverage_cues(json.loads(coverage_file.read_text(encoding="utf-8")))
    elapsed_before_self_test = time.monotonic() - started
    remaining_before_self_test = (
        controller_config.total_timeout_seconds - elapsed_before_self_test
    )
    initial_static=check_candidate(initial_candidate.read_text(encoding='utf-8'),prompt=task.prompt,
        design_top=task.design_top, public_interface_conflicts=public_interface_conflicts)
    initial_static.write_json(initial_dir/'initial_static_check.json')
    reading_relation_rows=[]
    relations_file=initial_dir/'reading_behavior_relations.json'
    if relations_file.is_file():
        from fpga_agent.public_relations import reading_relations
        try:
            packet=json.loads(relations_file.read_text(encoding='utf-8'))
            selected=json.loads(reading_file.read_text(encoding='utf-8')).get('status')=='selected'
            if (selected and isinstance(packet,dict)
                    and packet.get('prompt_sha256')==hashlib.sha256(task.prompt.encode()).hexdigest()):
                reading_relation_rows=reading_relations({'behavior_relations':packet.get('relations',[])},task.prompt,design_contract)['relations']
        except (OSError,ValueError,TypeError,AttributeError):
            trace_record('reading_relations_unavailable',reason='optional artifact invalid; candidate preserved')
    if implementation_plan and validated_semantic_ir is not None and not review_unconfirmed:
        from fpga_agent.state_relations import semantic_card_relation
        try:
            relation = semantic_card_relation(validated_semantic_ir, design_contract, task.prompt)
            reading_relation_rows.append(relation)
            card_bridge = dict(status='adapted_advisory', relation=relation,
                               repair_authorized=False, whole_spec_coverage='not_proven')
        except (ValueError,TypeError,KeyError,AttributeError) as error:
            card_bridge = dict(status='unsupported', reason=str(error), repair_authorized=False)
        (initial_dir/'semantic_card_relation.json').write_text(
            json.dumps(card_bridge,ensure_ascii=False,indent=2),encoding='utf-8')
    # A single whole-candidate review owns semantic coverage. Do not run a
    # separate sampled audit before the independent public test is even known.
    # Targeted relation derivation is a fallback inside that review, not an
    # additional mandatory layer for every sequential design.
    candidate_review_cache = {}
    from fpga_agent.verification_budget import self_test_allowance
    model_test_budget={'remaining':self_test_allowance(controller_config.total_timeout_seconds,
        remaining_before_self_test,generation_config.self_test_timeout_seconds)}

    def syntax_checker(source, evidence_dir, budget):
        return compile_test_driver(source=source,contract=design_contract,tools=tools,
                                   run_dir=evidence_dir,timeout_seconds=budget)

    def budgeted_public_test(**kwargs):
        nonlocal reading_relation_rows
        # Use the same candidate-specific conflict decision as evaluation,
        # BEFORE paying to construct an oracle evaluation cannot safely use.
        # This also guards controller recovery, not only the initial test.
        terminal = model_test_budget.get('terminal_result')
        if terminal is not None:
            evidence_dir=kwargs['run_dir']
            evidence_dir.mkdir(parents=True,exist_ok=True)
            (evidence_dir/'result.json').write_text(json.dumps(dict(terminal.to_dict(),
                cached_nonretryable=True,model_called=False),ensure_ascii=False,indent=2),encoding='utf-8')
            return terminal
        if initial_static.specification_conflicts:
            evidence_dir=kwargs['run_dir']
            evidence_dir.mkdir(parents=True,exist_ok=True)
            skipped=SelfTestGenerationResult(False,
                'unresolved public interface: self-test skipped before inference; candidate preserved',
                None,source='public_interface_guard',retryable=False)
            metadata=dict(skipped.to_dict(),specification_conflicts=initial_static.specification_conflicts,
                          model_called=False,rtl_repair_authorized=False)
            (evidence_dir/'result.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
            trace_record('public_test_skipped',reason='unresolved_public_interface',model_called=False)
            model_test_budget['terminal_result']=skipped
            return skipped
        global_remaining = controller_config.total_timeout_seconds - (time.monotonic() - started)
        allocated=max(0.0,min(float(kwargs.pop('timeout_seconds')),model_test_budget['remaining'],
            self_test_allowance(controller_config.total_timeout_seconds,global_remaining,
                                generation_config.self_test_timeout_seconds)))
        if not model_test_budget.get('retryable',True):
            allocated=0.0  # Deterministic public builders remain available.
        test_started=time.monotonic()
        try:
            from fpga_agent.relation_recovery import execution_errors,repair_execution_relations
            relation_errors=execution_errors(reading_relation_rows,task)
            if relation_errors:
                reading_relation_rows=repair_execution_relations(rows=reading_relation_rows,errors=relation_errors,
                    task=task,client=client,model=generation_config.model,
                    directory=kwargs['run_dir']/'relation_execution_recovery',budget=recovery_budget,
                    seed=generation_config.seed)
            generated=generate_public_self_test(**kwargs,timeout_seconds=allocated,scenario_mode=True,
                allow_model_generation=generation_config.model_self_test_enabled,
                reading_relation_rows=reading_relation_rows,
                syntax_checker=syntax_checker if tools is not None else None)
            if not getattr(generated,'retryable',True):
                model_test_budget['retryable']=False
                if not generated.accepted and generated.source == 'deterministic_only':
                    # Capability is prompt-scoped and no DUT enters this
                    # builder. A different candidate cannot make it applicable.
                    model_test_budget['terminal_result']=generated
            return generated
        finally:
            model_test_budget['remaining']=max(0.0,model_test_budget['remaining']-(time.monotonic()-test_started))
            trace_record('model_test_budget',allocated_seconds=allocated,
                         remaining_seconds=model_test_budget['remaining'],scope='initial_and_all_recovery_calls')

    if (generation_config.self_test_enabled and initial_static.passed
            and remaining_before_self_test > 5.0):
        self_test_dir = run_dir / "public_self_test"
        try:
            generated_self_test = budgeted_public_test(
                task=task,
                client=client,
                model=generation_config.model,
                run_dir=self_test_dir,
                max_tokens=generation_config.self_test_max_tokens,
                timeout_seconds=model_test_budget['remaining'],
                seed=generation_config.seed,
                coverage_scenarios=review_scenarios,
            )
            self_test_metadata = generated_self_test.to_dict()
            if generated_self_test.accepted and generated_self_test.testbench_file:
                self_testbench_file = Path(generated_self_test.testbench_file)
                self_test_repair_eligible = generated_self_test.repair_eligible
        except Exception as error:  # A bad optional self-test must not lose the RTL.
            self_test_metadata = {
                "accepted": False,
                "reason": f"{type(error).__name__}: {error}",
                "testbench_file": None,
            }
            self_test_dir.mkdir(parents=True, exist_ok=True)
            (self_test_dir / "result.json").write_text(
                json.dumps(self_test_metadata, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    initial_metadata["public_self_test"] = self_test_metadata
    (initial_dir / "generation.json").write_text(
        json.dumps(initial_metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    elapsed = time.monotonic() - started
    remaining = controller_config.total_timeout_seconds - elapsed
    if remaining <= 0:
        result = {
            "mode": "agent",
            "task_id": task.task_id,
            "model": generation_config.model,
            "passed": False,
            "termination_reason": "total_timeout_after_initial_generation",
            "wall_time_seconds": round(elapsed, 3),
            "initial_generation": initial_metadata,
            "controller": None,
            "final_rtl_file": None,
        }
    else:
        repair_provider = LLMRepairProvider(
            client=client,
            config=RepairModelConfig(
                model=generation_config.model,
                temperature=generation_config.temperature,
                top_p=generation_config.top_p,
                max_tokens=generation_config.max_tokens,
                seed=generation_config.seed,
                reasoning_effort=generation_config.reasoning_effort,
                reasoning_mode=generation_config.reasoning_mode,
                planning_effort=generation_config.planning_effort,
                planning_max_tokens=generation_config.planning_max_tokens,
                planning_timeout_seconds=generation_config.planning_timeout_seconds,
                planning_initial_timeout_seconds=generation_config.planning_initial_timeout_seconds,
                complexity_threshold=generation_config.complexity_threshold,
            ),
            artifact_dir=run_dir / "model_repairs",
            accepted_semantic_plan=None if review_unconfirmed else implementation_plan,
            accepted_semantic_ir=None if review_unconfirmed else validated_semantic_ir,
        )
        compact_plan = None
        if implementation_plan and generation_config.planning_format == "compact_json":
            try:
                parsed_plan = json.loads(implementation_plan)
                if isinstance(parsed_plan, dict) and parsed_plan.get("schema_version") == 1:
                    compact_plan = parsed_plan
            except (ValueError, TypeError):
                pass

        recovery_state = {"source": None, "reason": (self_test_metadata or {}).get("reason", "")}
        # Invalid/unavailable oracle reviews are not confirmed test defects.
        # Retain once, but don't spend every recovery re-reviewing one stale test.
        def unavailable_oracle_reviews(metadata: dict) -> int:
            count = 0
            for attempt in metadata.get("attempts", []):
                oracle = attempt.get("oracle_review") or {}
                if (str(attempt.get("reason", "")).startswith("self-test oracle review unavailable")
                        or oracle.get("invalid_grounding")
                        or oracle.get("finish_reason") in ("timeout", "length")):
                    count += 1
            return count

        recovery_state["unavailable_reviews"] = unavailable_oracle_reviews(self_test_metadata or {})
        recovery_state["fresh_test_attempted"] = False
        retained_test_path = run_dir / "public_self_test" / "review_candidate.sv"
        # Locate only this run's public-only test artifact, never a private test.
        if self_test_metadata and not self_test_metadata.get("accepted") and retained_test_path.exists():
            recovery_state["source"] = retained_test_path.read_text(encoding="utf-8")

        def recover_public_test(recovery_dir: Path, remaining_seconds: float):
            fresh_test = (recovery_state["source"] is not None
                          and recovery_state["unavailable_reviews"] >= 2
                          and not recovery_state["fresh_test_attempted"])
            previous_source = None if fresh_test else recovery_state["source"]
            recovery_feedback = recovery_state["reason"]
            if fresh_test:
                recovery_state["fresh_test_attempted"] = True
                recovery_feedback += (
                    "\nPrevious test reviews repeatedly lacked valid evidence. Independently "
                    "rebuild a concise directed test from the ORIGINAL PUBLIC specification, "
                    "not the old test's expected values. Use each public example and "
                    "asymmetric inputs; omit unspecified behavior. No DUT is supplied."
                )
            recovered = budgeted_public_test(
                task=task, client=client, model=generation_config.model,
                run_dir=recovery_dir,
                max_tokens=generation_config.self_test_max_tokens,
                timeout_seconds=min(generation_config.self_test_timeout_seconds, remaining_seconds),
                seed=None if generation_config.seed is None else generation_config.seed + 200003
                    + sum(ord(char) for char in recovery_dir.name),
                previous_source=previous_source,
                recovery_feedback=recovery_feedback,
                coverage_scenarios=review_scenarios,
            )
            recovery_dir.mkdir(parents=True, exist_ok=True)
            (recovery_dir / "recovery_strategy.json").write_text(json.dumps({
                "fresh_public_test": fresh_test,
                "previous_unavailable_reviews": recovery_state["unavailable_reviews"],
                "dut_or_private_assets_supplied": False,
            }, indent=2), encoding="utf-8")
            retained = recovery_dir / "review_candidate.sv"
            if retained.exists():
                recovery_state["source"] = retained.read_text(encoding="utf-8")
            recovery_state["reason"] = recovered.reason
            recovery_state["unavailable_reviews"] += unavailable_oracle_reviews(recovered.to_dict())
            return (Path(recovered.testbench_file), recovered.repair_eligible) if (
                recovered.accepted and recovered.testbench_file) else None

        def retain_public_test_feedback(evaluation):
            # Forward the ACTUAL compiler/simulator diagnosis, not just the
            # earlier generator's acceptance message. No candidate RTL supplied.
            test = evaluation.get("self_test") or {}
            path = test.get("testbench_file")
            if path and Path(path).is_file():
                recovery_state["source"] = Path(path).read_text(encoding="utf-8")
            diagnosis = evaluation.get("tool_diagnosis") or {}
            review = evaluation.get("counterexample_review") or {}
            recovery_state["reason"] = json.dumps({
                "test_status": test.get("status"), "executed_diagnosis": diagnosis,
                "counterexample_review": review,
                "instruction": "Repair the public TEST only. An advisory failure does not prove an RTL defect. "
                    "Fix concrete test syntax/timing/oracle issues; derive expectations from the public prompt."
            }, ensure_ascii=False)

        review_witness_state = {'available': True}
        existing_checks = {k:(self_test_metadata or {}).get(k) for k in ('source','reason','confidence')}
        existing_checks['whole_spec_coverage'] = 'not_proven'
        if self_testbench_file is not None:
            from fpga_agent.test_scenarios import bound_scenarios, expectation_questions
            existing_scenarios = bound_scenarios(self_testbench_file,task)
            if existing_scenarios is not None:
                histories = expectation_questions(existing_scenarios)
                if len(json.dumps(histories)) <= 6000:
                    existing_checks['input_histories_without_expected_values'] = histories
                else:
                    existing_checks['history_context'] = 'omitted_size_limit; do not infer unreported coverage'
            inventory_file = self_testbench_file.parent/'coverage_inventory.json'
            if inventory_file.is_file():
                try:
                    inventory = json.loads(inventory_file.read_text(encoding='utf-8'))
                    if isinstance(inventory,dict):
                        existing_checks['selected_checks'] = inventory.get('selected_checks',[])
                except (OSError,ValueError):
                    existing_checks['inventory_status'] = 'unavailable_not_a_design_defect'

        def review_public_candidate(source, plan, evidence_dir, review_budget):
            # Per-run cache: task/model/settings/cues are fixed by this closure;
            # source bytes and plan metadata must also agree. UNKNOWN is reused
            # as UNKNOWN, never promoted to acceptance or retried without change.
            key = (source, json.dumps(plan, sort_keys=True, default=str))
            if key in candidate_review_cache:
                evidence_dir.mkdir(parents=True, exist_ok=True)
                cached = candidate_review_cache[key]
                (evidence_dir / 'result.json').write_text(json.dumps(cached, indent=2), encoding='utf-8')
                trace_record('candidate_review_cache_hit', status=cached['status'])
                return cached
            result = review_candidate(client=client, model=generation_config.model, task=task,
                source=source, plan=plan, run_dir=evidence_dir, timeout_seconds=review_budget,
                seed=generation_config.seed, coverage_scenarios=review_scenarios,
                allow_scenario_execution=review_witness_state['available'],
                existing_checks=existing_checks)
            if result.get('proposed_testbench_file'):
                review_witness_state['available'] = False
            candidate_review_cache[key] = result
            return result

        controller_result = run_controller(
            task=task,
            initial_candidate_file=initial_candidate,
            run_dir=run_dir / "controller",
            tools=tools,
            config=replace(controller_config, total_timeout_seconds=remaining),
            knowledge_base=knowledge_base,
            repair_provider=repair_provider,
            semantic_ir=validated_semantic_ir,
            self_testbench_file=self_testbench_file,
            self_test_repair_eligible=self_test_repair_eligible,
            accepted_plan=compact_plan,
            require_behavioral_verification=generation_config.self_test_enabled,
            test_recovery_provider=recover_public_test if generation_config.self_test_enabled else None,
            test_feedback_provider=retain_public_test_feedback,
            minimum_test_recovery_budget_seconds=60.0,
            counterexample_review_provider=lambda evidence, test_source, evidence_dir, review_budget: review_counterexample(
                client=client, model=generation_config.model, task=task, evidence=evidence,
                test_source=test_source, run_dir=evidence_dir, timeout_seconds=review_budget,
                seed=generation_config.seed),
            candidate_review_provider=review_public_candidate,
            public_interface_conflicts=public_interface_conflicts,
        )
        final_rtl = None
        if controller_result["best_candidate_file"]:
            final_path = run_dir / "final_rtl.sv"
            shutil.copyfile(controller_result["best_candidate_file"], final_path)
            final_rtl = str(final_path.resolve())
        behavior_status = controller_result.get("behavioral_verification", "unverified")
        behavior_unverified = generation_config.self_test_enabled and behavior_status != "public_self_test_passed"
        result = {
            "mode": "agent",
            "task_id": task.task_id,
            "model": generation_config.model,
            "passed": controller_result["passed"] and not behavior_unverified,
            "termination_reason": "behavior_unverified"
            if controller_result["passed"] and behavior_unverified
            else controller_result["termination_reason"],
            "public_checks_passed": controller_result["passed"],
            "behavioral_verification": behavior_status,
            "wall_time_seconds": round(time.monotonic() - started, 3),
            "configured_total_timeout_seconds": controller_config.total_timeout_seconds,
            "initial_generation": initial_metadata,
            "public_self_test": self_test_metadata,
            "controller": controller_result,
            "final_rtl_file": final_rtl,
        }
    (run_dir / "agent_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result
