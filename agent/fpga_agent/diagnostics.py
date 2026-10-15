from __future__ import annotations

import re
from dataclasses import dataclass

from fpga_agent.models import VerificationResult


IMPORTANT_PATTERN = re.compile(
    r"(?i)(?:^|\s)(?:ERROR|FATAL|CRITICAL WARNING|SELFTEST_FAIL|FIRST_MISMATCH|"
    r"mismatch|test_fail|expected\s*[:=].*actual\s*[:=])|"
    r"(segmentation fault|SIGSEGV|SIGABRT|EXCEPTION_ACCESS_VIOLATION|"
    r"error while loading shared libraries|cannot open shared object|license checkout failed|"
    r"failed to (?:obtain|check out).*license|no valid license|not supported yet for simulation)"
)

ENVIRONMENT_PATTERN = re.compile(
    r"no valid license|license checkout failed|failed to (?:obtain|check out).*license|"
    r"could not (?:obtain|check out).*license|cannot find.*license|"
    r"error while loading shared libraries|cannot open shared object|"
    r"not supported yet for simulation|unknown (?:command line )?(?:option|argument)|"
    r"executable.*not found|command not found", re.IGNORECASE)
CRASH_PATTERN = re.compile(
    r"SIGSEGV|SIGABRT|EXCEPTION_ACCESS_VIOLATION|segmentation fault|"
    r"simulator kernel has discovered an exceptional condition|internal (?:compiler|tool) error",
    re.IGNORECASE)
WRAPPER_PATTERN = re.compile(r"USF-XSim-62|(?:compile|elaborate|simulation) step failed|"
                             r"static elaboration of top level.*failed", re.IGNORECASE)


def first_causal_diagnostic(diagnostics: list[str]) -> str | None:
    """Prefer the inner stage error to a wrapper; do not invent a root cause."""
    causal = [line for line in diagnostics if not WRAPPER_PATTERN.search(line)
              and not re.search(r"(?i)^critical warning\b", line)]
    return next(iter(causal),
                diagnostics[0] if diagnostics else None)


def extract_diagnostics(output: str, limit: int = 30) -> list[str]:
    diagnostics: list[str] = []
    seen: set[str] = set()
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or not IMPORTANT_PATTERN.search(line):
            continue
        compact = " ".join(line.split())
        if compact not in seen:
            diagnostics.append(compact[:1000])
            seen.add(compact)
        if len(diagnostics) >= limit:
            break
    return diagnostics


@dataclass(frozen=True)
class FailureSummary:
    stage: str
    category: str
    diagnostics: list[str]
    failure_class: str = "unknown"
    repair_target: str = "unknown"
    rtl_repair_allowed: bool = False
    first_causal_message: str | None = None
    suspected_tool_defect: bool = False


def classify_failure(result: VerificationResult) -> FailureSummary | None:
    if result.passed:
        return None
    stage = result.stop_reason.split("_", 1)[0]
    stage_result = result.stages.get(stage)
    diagnostics = stage_result.diagnostics if stage_result else []
    combined = "\n".join(diagnostics).lower()
    failure_class, target = "design", "dut"
    suspected_tool_defect = False
    if (stage_result and stage_result.status == "tool_missing") or ENVIRONMENT_PATTERN.search(combined):
        category, failure_class, target = "environment_error", "environment", "environment"
    elif CRASH_PATTERN.search(combined):
        category, failure_class, target = "tool_crash", "environment", "environment"
        # A crash is not proof that legal input reproduces a tool defect.
        suspected_tool_defect = True
    elif "timeout" in result.stop_reason:
        category = "timeout"
        failure_class, target = "timeout", "unknown"
    elif "required simulation pass marker not found" in combined:
        category, failure_class, target = "verification_incomplete", "inconclusive", "testbench"
    elif "timescale" in combined:
        category = "timescale_mismatch"
    elif "port" in combined and ("not found" in combined or "doesn't exist" in combined):
        category = "interface_mismatch"
    elif stage == "compile":
        category = "compile_error"
    elif stage == "elaborate":
        category = "elaboration_error"
    elif stage == "simulate":
        if re.search(r"selftest_fail|mismatches?:|test_fail|expected.*actual", combined):
            category = "functional_mismatch"
        else:
            category, failure_class, target = "verification_incomplete", "inconclusive", "unknown"
    elif stage == "synthesize":
        category = "synthesis_error"
    else:
        category = "unknown"
        failure_class, target = "unknown", "unknown"
    if failure_class == "design" and stage in {"compile", "elaborate"} and result.testbench_file:
        # In a combined compile, identify the diagnosed source, not just the stage.
        normalized = combined.replace("\\", "/")
        tb = result.testbench_file.replace("\\", "/").lower()
        dut = result.rtl_file.replace("\\", "/").lower()
        tb_name, dut_name = tb.rsplit("/", 1)[-1], dut.rsplit("/", 1)[-1]
        tb_hit = bool(tb_name and re.search(re.escape(tb_name) + r"(?::\d+|\(\d+\)|\])", normalized))
        dut_hit = bool(dut_name and re.search(re.escape(dut_name) + r"(?::\d+|\(\d+\)|\])", normalized))
        if tb_hit and not dut_hit:
            failure_class, target = "testbench", "testbench"
        elif not dut_hit or tb_hit:
            failure_class, target = "unknown", "unknown"
    return FailureSummary(stage=stage, category=category, diagnostics=diagnostics,
                          failure_class=failure_class, repair_target=target,
                          rtl_repair_allowed=target == "dut",
                          first_causal_message=first_causal_diagnostic(diagnostics),
                          suspected_tool_defect=suspected_tool_defect)
