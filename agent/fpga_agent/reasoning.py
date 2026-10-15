from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from fpga_agent.design_contract import extract_design_contract
from fpga_agent.fsm_table import extract_explicit_moore_table
from fpga_agent.semantic_contract import SemanticContract, extract_semantic_contract


VALID_REASONING_MODES = ("off", "adaptive", "always")
VALID_PLANNING_EFFORTS = ("none", "low", "medium", "high")
FAST_FAILURE_CATEGORIES = {
    "compile_error",
    "elaboration_error",
    "interface_mismatch",
    "semantic_check_failed",
    "static_check_failed",
    "timescale_mismatch",
}


@dataclass(frozen=True)
class ReasoningDecision:
    enabled: bool
    mode: str
    score: int
    threshold: int
    tier: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PlanningEffortDecision:
    configured: str
    selected: str
    target: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def select_planning_effort(
    decision: ReasoningDecision,
    *,
    configured_effort: str | None,
    semantic_contract: SemanticContract,
) -> PlanningEffortDecision:
    """Choose planning depth while treating the CLI value as an adaptive ceiling.

    ``adaptive`` decides both whether to plan and how deeply to reason.  Simple
    narrative FSMs need semantic interpretation but not an unbounded high-depth
    search.  Protocol, history, auxiliary-storage and substantially harder
    architectures retain the high-depth path.  ``always`` remains an explicit
    override and therefore preserves the exact configured effort.
    """

    configured_effort = configured_effort or "none"
    if configured_effort not in VALID_PLANNING_EFFORTS:
        raise ValueError(f"Unknown planning effort: {configured_effort}")
    if not decision.enabled:
        return PlanningEffortDecision(
            configured_effort,
            "none",
            "none",
            ("planning is disabled for this task",),
        )
    if decision.mode == "always":
        return PlanningEffortDecision(
            configured_effort,
            configured_effort,
            configured_effort,
            ("always mode preserves the explicitly configured planning effort",),
        )

    high_profiles = {
        "protocol_controller",
        "history_dependent_controller",
        "state_machine_with_datapath",
    }
    needs_high = bool(
        semantic_contract.profile in high_profiles
        or semantic_contract.requires_history
        or semantic_contract.requires_auxiliary_storage
        or decision.score >= decision.threshold + 2
    )
    if needs_high:
        target = "high"
        reasons = (
            "protocol, retained history, auxiliary storage, or high architectural complexity requires deep planning",
        )
    else:
        target = "medium"
        reasons = (
            "bounded semantic interpretation is sufficient without forcing maximum-depth reasoning",
        )

    rank = {name: index for index, name in enumerate(VALID_PLANNING_EFFORTS)}
    selected = min((target, configured_effort), key=lambda item: rank[item])
    if rank[configured_effort] < rank[target]:
        reasons += ("the configured planning effort caps the adaptive target",)
    return PlanningEffortDecision(
        configured_effort,
        selected,
        target,
        reasons,
    )


def assess_rtl_complexity(prompt: str) -> tuple[int, tuple[str, ...]]:
    """Estimate architectural difficulty using stable, dataset-independent cues."""

    lowered = prompt.lower()
    contract = extract_design_contract(prompt)
    score = 0
    reasons: list[str] = []

    def add(points: int, reason: str) -> None:
        nonlocal score
        score += points
        reasons.append(reason)

    if re.search(
        r"\b(?:posedge|negedge|positive edge|negative edge|clocked|clock edge|reset)\b",
        lowered,
    ):
        add(1, "sequential state or reset behavior")
    if re.search(
        r"\b(?:fsm|finite state|state machine|protocol|handshake|hdlc|serial receiver)\b",
        lowered,
    ):
        add(2, "state-machine or protocol behavior")
    if {'feedback_shift', 'local_state_update'} & set(contract.features) or re.search(
        r"\b(?:lfsr|cellular automaton|rule\s*(?:90|110)|conway|gshare|branch predictor|"
        r"speculative history|branch history|misprediction|pipeline flush|rollback)\b",
        lowered,
    ):
        add(2, "algorithmic state or history recovery")
    if re.search(r"\b(?:counter|timer|countdown|clock divider)\b", lowered):
        add(1, "counter or timer sequencing")
    if re.search(r"\b(?:bcd|carry enable|cascad(?:e|ed|ing))\b", lowered):
        add(1, "cascaded digit or enable behavior")
    if re.search(r"\b(?:population count|popcount)\b", lowered):
        add(1, "iterative or reduction datapath")
    if re.search(r"\b(?:shift register|arithmetic shift|barrel shift)\b", lowered):
        add(2, "multi-mode shift datapath")
    if contract.operation == "bit_permutation":
        add(1, "index-sensitive bit permutation requires endpoint mapping checks")
    if contract.operation in {"priority_encoding", "encoding_decoding"}:
        add(1, "priority/default encoding behavior")
    if contract.operation in {"arithmetic_datapath", "comparison"}:
        add(1, "width or signedness-sensitive arithmetic behavior")
    if contract.operation == "truth_table":
        add(1, "multi-case Boolean behavior")
    if contract.operation == "memory":
        add(2, "storage timing and address behavior")
    if contract.operation == "waveform_inference":
        add(2, "behavior must be derived from multiple waveform observations")
    if contract.operation in {"sequential_register", "edge_detection"}:
        add(1, "clocked sampling, reset, or history behavior")
    if "bug_fix" in contract.features:
        add(1, "existing behavior must be diagnosed and corrected")
    if len(contract.features) >= 2:
        add(1, "multiple interacting behavioral features")

    widths: list[int] = []
    for upper, lower in re.findall(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", lowered):
        widths.append(abs(int(upper) - int(lower)) + 1)
    widths.extend(int(width) for width in re.findall(r"\b(\d+)\s*bits?\b", lowered))
    if widths and max(widths) >= 128:
        add(1, f"wide packed vector ({max(widths)} bits)")
    elif widths and max(widths) >= 64 and contract.operation in {
        "bit_permutation",
        "multiplexer",
        "priority_encoding",
        "encoding_decoding",
    }:
        add(1, f"wide index-sensitive vector ({max(widths)} bits)")
    if widths and max(widths) >= 128 and re.search(
        r"\b(?:mux|multiplexer|select|part-select|slice|index)\b", lowered
    ):
        add(1, "wide indexed data selection")
    if len(prompt) >= 1600:
        add(1, "long multi-constraint specification")

    return score, tuple(reasons)


def decide_initial_reasoning(
    prompt: str,
    *,
    mode: str,
    threshold: int,
) -> ReasoningDecision:
    if mode not in VALID_REASONING_MODES:
        raise ValueError(f"Unknown reasoning mode: {mode}")
    score, reasons = assess_rtl_complexity(prompt)
    contract = extract_design_contract(prompt)
    semantic_contract = extract_semantic_contract(prompt, contract)
    explicit_moore_table = extract_explicit_moore_table(prompt, contract)
    if semantic_contract.enabled and score < threshold:
        score = threshold
        reasons = reasons + (
            "narrative control semantics require a structured planning pass",
        )
    if contract.is_simple_combinational_reduction:
        score = min(score, max(0, threshold - 1))
        reasons = reasons + (
            "fixed-width combinational reduction uses the direct-generation path",
        )
    if explicit_moore_table is not None:
        score = min(score, max(0, threshold - 1))
        reasons = reasons + (
            "complete explicit Moore table uses a machine-derived implementation contract instead of model planning",
        )
    enabled = mode == "always" or (mode == "adaptive" and score >= threshold)
    if mode == "off":
        reasons = reasons + ("reasoning mode is off",)
    elif not enabled:
        reasons = reasons + ("complexity is below the planning threshold",)
    tier = "complex" if score >= threshold else "simple"
    return ReasoningDecision(enabled, mode, score, threshold, tier, reasons)


def decide_repair_reasoning(
    prompt: str,
    *,
    failure_category: str,
    mode: str,
    threshold: int,
) -> ReasoningDecision:
    decision = decide_initial_reasoning(prompt, mode=mode, threshold=threshold)
    # Local compiler/interface failures have concrete diagnostics and should not
    # spend the accuracy budget on another architectural planning pass.  This
    # remains true when initial generation uses ``always`` planning.
    if failure_category in FAST_FAILURE_CATEGORIES:
        return ReasoningDecision(
            enabled=False,
            mode=mode,
            score=decision.score,
            threshold=threshold,
            tier=decision.tier,
            reasons=decision.reasons
            + (f"{failure_category} is handled by a fast direct repair",),
        )
    if mode == "adaptive" and failure_category == "functional_mismatch":
        enabled = decision.score >= threshold
        return ReasoningDecision(
            enabled=enabled,
            mode=mode,
            score=decision.score,
            threshold=threshold,
            tier=decision.tier,
            reasons=decision.reasons + ("functional behavior requires review",),
        )
    return decision
