from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from fpga_agent.llm import OpenAICompatibleClient
from fpga_agent.verilog_eval import PublicRTLTask


CODE_FENCE_PATTERN = re.compile(
    r"```(?:systemverilog|verilog|sv)?\s*\n(?P<code>.*?)```",
    flags=re.IGNORECASE | re.DOTALL,
)

IMPLEMENTATION_COMPLETENESS = """
Implement every required case. Do not use ellipses, TODOs, omitted cases or
example-only branches in delivered RTL. Prefer a compact expression or bounded
loop for regular repeated behavior rather than enumerating a large domain.
Every enum value must fit its declared width and be unique. Procedural variable
declarations must precede executable statements. On functional repair, preserve
all previously established public requirements and fix the underlying relation,
not only the one failing input. Recheck the affected domain and boundary cases.
Before returning, reconcile each public/accepted-plan initialization, reset,
hold, update and output-visibility obligation with the actual RTL. An initial
value in a plan or comment does not initialize hardware. Apply initialization
ONLY when publicly specified; do not fabricate a reset port. A combinational
output of registers must not acquire an extra registered stage. Verify complete
transactions and boundary transitions, not only an isolated direction label.
"""


def rtl_completeness_issues(text: str, design_top: str) -> list[str]:
    """Detect explicit incomplete output, without guessing its missing logic."""
    source=extract_rtl(text)
    comments=re.findall(r'//[^\n]*|/\*[\s\S]*?\*/',source)
    issues=[]
    for comment in comments:
        body=re.sub(r'^//|^/\*|\*/$','',comment).strip()
        if (re.fullmatch(r'(?:\.\.\.|…)+',body)
                or re.search(r'\b(?:remaining|other|rest of)\b[^\n]{0,60}\b(?:omitted|not implemented)\b',body,re.I)
                or re.match(r'TODO\s*:\s*(?:implement|complete)\b',body,re.I)):
            issues.append('Explicit placeholder omits implementation: '+body[:120])
    clean=re.sub(r'//[^\n]*|/\*[\s\S]*?\*/','',source)
    if re.search(r'\bmodule\s+'+re.escape(design_top)+r'\b',clean) and not re.search(r'\bendmodule\b',clean):
        issues.append('Required top module has no endmodule; response is incomplete.')
    return issues


@dataclass(frozen=True)
class GenerationConfig:
    model: str
    temperature: float = 0.0
    top_p: float = 0.01
    max_tokens: int = 4096
    seed: int | None = 0
    reasoning_effort: str | None = None
    reasoning_mode: str = "off"
    planning_effort: str = "none"
    planning_max_tokens: int = 192
    planning_timeout_seconds: float = 75.0
    planning_initial_timeout_seconds: float = 90.0
    complexity_threshold: int = 2
    planning_format: str = "compact_json"
    read_routing: str = "script"
    reading_max_tokens: int = 4096
    self_test_enabled: bool = False
    model_self_test_enabled: bool = False
    self_test_max_tokens: int = 4096
    self_test_timeout_seconds: float = 300.0

    def __post_init__(self):
        if type(self.reading_max_tokens) is not int or self.reading_max_tokens<=0:
            raise ValueError('reading_max_tokens must be a positive integer')


def extract_rtl(model_text: str) -> str:
    """Decode RTL from a model response without changing its logic."""

    fenced = CODE_FENCE_PATTERN.findall(model_text)
    if fenced:
        source = max(fenced, key=len)
    else:
        module = re.search(r"(?m)^\s*(?:module|interface)\b", model_text)
        source = model_text[module.start() :] if module else model_text
    return source.strip() + "\n"


def has_complete_top_module(model_text: str, design_top: str) -> bool:
    """Return whether a response contains a complete required top module."""

    return bool(
        re.search(
            rf"\bmodule\s+{re.escape(design_top)}\b[\s\S]*?\bendmodule\b",
            model_text,
        )
    )


def run_baseline(
    *,
    task: PublicRTLTask,
    client: OpenAICompatibleClient,
    config: GenerationConfig,
    run_dir: Path,
) -> Path:
    """Generate exactly once with the original question and no tool feedback."""

    run_dir.mkdir(parents=True, exist_ok=True)
    task.write_json(run_dir / "public_task.json")
    response = client.generate(
        model=config.model,
        messages=[{"role": "user", "content": task.prompt}],
        temperature=config.temperature,
        top_p=config.top_p,
        max_tokens=config.max_tokens,
        seed=config.seed,
        reasoning_effort=config.reasoning_effort,
    )
    (run_dir / "candidate_raw.txt").write_text(response.text, encoding="utf-8")
    if response.reasoning:
        (run_dir / "reasoning_raw.txt").write_text(
            response.reasoning, encoding="utf-8"
        )
    candidate = run_dir / "candidate.sv"
    candidate.write_text(extract_rtl(response.text), encoding="utf-8")
    metadata = {
        "mode": "baseline",
        "policy": "single generation; original question only; no tools; no retry",
        "task_id": task.task_id,
        "request": asdict(config),
        "response": {
            "model": response.model,
            "elapsed_seconds": response.elapsed_seconds,
            "finish_reason": response.finish_reason,
            "usage": response.usage,
            "reasoning_characters": len(response.reasoning or ""),
        },
        "adaptive_reasoning": {
            "applied": False,
            "reason": "strict baseline remains one call with the original question",
        },
        "candidate_file": str(candidate.resolve()),
    }
    (run_dir / "generation.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return candidate
