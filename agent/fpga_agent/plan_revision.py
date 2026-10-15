from __future__ import annotations

from fpga_agent.llm import GenerationResponse, OpenAICompatibleClient, reasoning_request_policy
from fpga_agent.plan_quality import PlanQualityResult


PLAN_REVISION_SYSTEM_PROMPT = """Revise a rejected RTL implementation plan.
Return only a concise corrected plan, not SystemVerilog. Resolve every supplied
quality-gate issue. Keep valid parts, remove contradictions, and state concrete
endpoint, boundary, width, control-priority, or state-timing checks that apply.
If the public context contains a SEMANTIC CONTROL PLANNING CONTRACT, preserve
every required section label and cover every listed input, output, and exact
anchor. If it also contains a SEMANTIC_IR_JSON schema, append exactly one valid
compact JSON object using only public ports and public-derived states. Preserve
explicit event levels and priority direction exactly. Do not replace concrete
semantic decisions with generic advice.
Use no more than eight short actionable bullets plus the compact JSON object.
"""


def revise_rejected_plan(
    *,
    client: OpenAICompatibleClient,
    model: str,
    public_context: str,
    rejected_plan: str,
    quality: PlanQualityResult,
    top_p: float,
    max_tokens: int,
    seed: int | None,
    timeout_seconds: float,
) -> GenerationResponse:
    issues = "\n".join(
        f"- [{issue.severity}] {issue.code}: {issue.message}"
        for issue in quality.issues
    ) or "- The plan did not satisfy the quality gate."
    prompt = (
        public_context
        + "\n\nREJECTED PLAN:\n"
        + rejected_plan
        + "\n\nQUALITY-GATE ISSUES:\n"
        + issues
        + "\n\nReturn a corrected plan only."
    )
    revision_seed = None if seed is None else seed + 7919
    native_r1 = reasoning_request_policy(model, "none")["mode"] == "native_r1_reasoning"
    gpt_oss = reasoning_request_policy(model, "none")["mode"] == "gpt_oss_reasoning_levels"
    return client.generate(
        model=model,
        messages=[
            {"role": "system", "content": PLAN_REVISION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.6 if native_r1 else 0.0,
        top_p=top_p,
        max_tokens=max(256, max_tokens if native_r1 or gpt_oss else min(max_tokens, 2048)),
        seed=revision_seed,
        reasoning_effort=reasoning_request_policy(model, "none")["sent_effort"],
        timeout_seconds=max(1.0, timeout_seconds if native_r1 else min(timeout_seconds, 300.0)),
    )
