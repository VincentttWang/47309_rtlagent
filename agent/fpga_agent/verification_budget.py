"""Deadline-aware self-test allocations; no per-task or model-name rules."""
import json
import time


class RecoveryBudget:
    """One per-task allowance for NEW local recovery calls, not RTL repair.

    Each recovery kind is attempted once. Wall time and remaining task time
    both bound allocations; unused allowance is not a request to make calls.
    """
    def __init__(self, total, remaining, *, artifact=None):
        self.limit=min(180.0,max(0.0,total*.2))
        self.reserve=max(60.0,min(180.0,total*.2))
        self.remaining_task=remaining
        self.artifact=artifact
        self.used=0.0
        self.attempts=[]

    def available(self, kind, requested):
        if any(a['kind']==kind for a in self.attempts):return 0.0
        return max(0.0,min(requested,self.limit-self.used,self.remaining_task()-self.reserve))

    def call(self, kind, requested, operation):
        allowed=self.available(kind,requested)
        if allowed<10:raise TimeoutError('shared recovery allowance unavailable')
        entry=dict(kind=kind,allocated_seconds=allowed,status='started')
        self.attempts.append(entry);started=time.monotonic()
        try:
            result=operation(allowed)
            entry['status']='returned'
            return result
        except Exception:
            entry['status']='failed'
            raise
        finally:
            entry['elapsed_seconds']=time.monotonic()-started
            self.used+=entry['elapsed_seconds']
            if self.artifact:
                self.artifact.write_text(json.dumps(dict(limit_seconds=self.limit,used_seconds=self.used,
                    task_reserve_seconds=self.reserve,attempts=self.attempts),indent=2),encoding='utf-8')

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
