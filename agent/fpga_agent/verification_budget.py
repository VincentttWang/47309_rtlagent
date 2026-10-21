"""Deadline-aware self-test allocations; no per-task or model-name rules."""

MIN_GENERATION_SECONDS = 30.0
MIN_EXPECTATION_SECONDS = 30.0
SYNTAX_SECONDS = 10.0


def self_test_allowance(total, remaining, configured_limit):
    """One shared allowance, leaving time for execution, witnesses and RTL repair."""
    reserve = max(60.0, min(180.0, total * 0.2))
    return max(0.0, min(configured_limit, total * 0.2, remaining - reserve))


def scenario_generation_allowance(remaining, *, syntax, review_seconds):
    # Retain both driver compilation slots: independent expectations may differ.
    reserve = review_seconds + (2 * SYNTAX_SECONDS if syntax else 0.0)
    available = min(90.0, max(0.0, remaining - reserve))
    # Millisecond bookkeeping must not turn a nominal 60-second no-EDA budget
    # into a rejected 29.999-second generation slot. Never extend its deadline.
    return available if available >= MIN_GENERATION_SECONDS - 0.01 else 0.0
