from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fpga_agent.design_contract import DesignContract
from fpga_agent.semantic_contract import SemanticContract, find_priority_contradictions


@dataclass(frozen=True)
class PlanIssue:
    severity: str
    code: str
    message: str


@dataclass
class PlanQualityResult:
    issues: list[PlanIssue] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "issues": [asdict(issue) for issue in self.issues],
        }

    def write_json(self, path: Path) -> None:
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _positive_mentions(text: str, keyword_pattern: str) -> bool:
    for line in text.splitlines():
        if not re.search(keyword_pattern, line, re.IGNORECASE):
            continue
        if re.search(
            r"\b(?:no|none|without|avoid|do not|does not|not required|unnecessary)\b",
            line,
            re.IGNORECASE,
        ):
            continue
        return True
    return False


def evaluate_plan(
    plan: str,
    contract: DesignContract,
    semantic_contract: SemanticContract | None = None,
) -> PlanQualityResult:
    result = PlanQualityResult()
    stripped = plan.strip()
    if not stripped:
        result.issues.append(PlanIssue("error", "empty_plan", "Planning produced no usable content."))
        return result
    if re.search(r"\bmodule\s+[A-Za-z_]\w*\b[\s\S]*\bendmodule\b", stripped):
        result.issues.append(
            PlanIssue(
                "error",
                "plan_contains_complete_rtl",
                "Planning emitted a complete RTL module instead of an architectural plan.",
            )
        )
    if len(stripped) > 6000:
        result.issues.append(
            PlanIssue(
                "warning",
                "overlong_plan",
                "The plan is longer than 6000 characters and may contain unfocused reasoning.",
            )
        )

    if contract.design_type == "combinational":
        if _positive_mentions(stripped, r"\b(?:posedge|negedge|always_ff|clocked|clock)\b"):
            result.issues.append(
                PlanIssue(
                    "error",
                    "unrequested_clocked_state",
                    "The plan introduces clocked behavior into a combinational contract.",
                )
            )
        if not contract.reset_ports and _positive_mentions(
            stripped, r"\b(?:synchronous|asynchronous)?\s*reset\b"
        ):
            result.issues.append(
                PlanIssue(
                    "error",
                    "unrequested_reset",
                    "The plan introduces reset behavior absent from the public contract.",
                )
            )
        if _positive_mentions(stripped, r"\b(?:pipeline|state register|finite state|fsm)\b"):
            result.issues.append(
                PlanIssue(
                    "error",
                    "unrequested_state_or_latency",
                    "The plan introduces state or latency into a combinational contract.",
                )
            )

    if contract.is_simple_combinational_reduction:
        if _positive_mentions(
            stripped,
            r"\b(?:lookup table|look-up table|\bLUT\b|ROM|memory|initial block)\b",
        ):
            result.issues.append(
                PlanIssue(
                    "error",
                    "unnecessary_lookup_architecture",
                    "The plan adds lookup/memory initialization to a direct fixed-width reduction.",
                )
            )
        if not re.search(
            r"\b(?:accumulat|sum|reduc|count|every input|each input|all input|for loop|for-loop)\b",
            stripped,
            re.IGNORECASE,
        ):
            result.issues.append(
                PlanIssue(
                    "warning",
                    "reduction_coverage_unexplained",
                    "The plan does not explain how every input contribution reaches the output.",
                )
            )
    if contract.operation == "bit_permutation":
        inputs = [port for port in contract.ports if port.direction == "input"]
        outputs = [port for port in contract.ports if port.direction == "output"]
        if inputs and outputs and inputs[0].width == outputs[0].width:
            source = inputs[0]
            destination = outputs[0]
            maximum = source.width - 1
            identity_concatenation = re.search(
                rf"\{{\s*{re.escape(source.name)}\s*\[\s*{maximum}\s*\]"
                rf"[\s\S]*?{re.escape(source.name)}\s*\[\s*0\s*\]\s*\}}",
                stripped,
            )
            if identity_concatenation:
                result.issues.append(
                    PlanIssue(
                        "error",
                        "identity_concatenation_for_permutation",
                        f"The proposed concatenation starts with {source.name}[{maximum}] "
                        f"and ends with {source.name}[0], which preserves those positions "
                        "instead of proving the required non-identity permutation.",
                    )
                )
            endpoint_language = re.search(
                rf"{re.escape(destination.name)}\s*\[\s*(?:0|{maximum})\s*\]\s*(?:=|maps?\s+to|<-|←)\s*"
                rf"{re.escape(source.name)}\s*\[\s*(?:0|{maximum})\s*\]",
                stripped,
                re.IGNORECASE,
            )
            if not endpoint_language:
                endpoint_language = re.search(
                    rf"{re.escape(destination.name)}\s*\[\s*(?:0|{maximum})\s*\]\s*"
                    rf"(?:=|maps?\s+to|<-|->)\s*"
                    rf"{re.escape(source.name)}\s*\[\s*(?:0|{maximum})\s*\]",
                    stripped,
                    re.IGNORECASE,
                )
            if not endpoint_language:
                result.issues.append(
                    PlanIssue(
                        "warning",
                        "permutation_endpoints_unproven",
                        "The plan does not state a concrete destination-to-source endpoint mapping.",
                    )
                )

    if semantic_contract and semantic_contract.enabled:
        for contradiction in find_priority_contradictions(
            stripped, semantic_contract
        ):
            result.issues.append(
                PlanIssue(
                    "error",
                    "semantic_priority_contradiction",
                    contradiction,
                )
            )
        for section in semantic_contract.required_plan_sections:
            if not re.search(
                rf"(?im)^\s*(?:[-*]\s*)?{re.escape(section)}\s*:", stripped
            ):
                result.issues.append(
                    PlanIssue(
                        "error",
                        "missing_semantic_section",
                        f"The narrative control plan must include a concrete {section}: section.",
                    )
                )

        missing_inputs = [
            name
            for name in semantic_contract.semantic_inputs
            if not re.search(rf"\b{re.escape(name)}\b", stripped, re.IGNORECASE)
        ]
        if missing_inputs:
            result.issues.append(
                PlanIssue(
                    "error",
                    "semantic_inputs_uncovered",
                    "The plan does not explain the behavior of public input(s): "
                    + ", ".join(missing_inputs)
                    + ".",
                )
            )
        missing_outputs = [
            name
            for name in semantic_contract.semantic_outputs
            if not re.search(rf"\b{re.escape(name)}\b", stripped, re.IGNORECASE)
        ]
        if missing_outputs:
            result.issues.append(
                PlanIssue(
                    "error",
                    "semantic_outputs_uncovered",
                    "The plan does not define the timing/meaning of public output(s): "
                    + ", ".join(missing_outputs)
                    + ".",
                )
            )
        missing_anchors = [
            anchor
            for anchor in semantic_contract.exact_anchors
            if not re.search(rf"(?<!\w){re.escape(anchor)}(?!\w)", stripped, re.IGNORECASE)
        ]
        if missing_anchors:
            result.issues.append(
                PlanIssue(
                    "error",
                    "exact_semantic_anchors_uncovered",
                    "The plan omits exact public timing/pattern anchor(s): "
                    + ", ".join(missing_anchors)
                    + ".",
                )
            )
    return result
