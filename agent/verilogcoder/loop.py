"""The five-stage loop: plan, complete, simulate, trace, repair.

Budgets are checked before every call, so a slow task degrades to "deliver the
best module so far" instead of running past the deadline.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from verilogcoder import entities as entity_stage
from verilogcoder import planner, prompts, retrieval, simulate, waveform
from verilogcoder.icl import ICL_EXAMPLES
from verilogcoder.client import Client
from verilogcoder.task import Budget, TaskState, extract_module

_INPUTS = re.compile(r"\binput\b[^,;)\n]*", re.I)


@dataclass
class Result:
    module: str = ""
    passed: bool = False
    reason: str = "unknown"
    rounds: int = 0
    stages: list[dict] = field(default_factory=list)


def input_ports(module: str) -> tuple[str, ...]:
    """Names declared as inputs; used to tell the model which signals it may not touch."""
    names: list[str] = []
    for chunk in _INPUTS.findall(module or ""):
        chunk = re.sub(r"\[[^\]]*\]", " ", chunk)
        for token in re.findall(r"[A-Za-z_]\w*", chunk):
            if token.lower() not in {"input", "output", "inout", "logic", "wire",
                                     "reg", "bit", "signed", "unsigned", "var"} \
                    and token not in names:
                names.append(token)
    return tuple(names)


def solve(task: TaskState, client: Client, budget: Budget, workdir: Path, *,
          top: str = "TopModule", max_debug: int = 2) -> Result:
    workdir.mkdir(parents=True, exist_ok=True)
    result = Result()

    started = time.monotonic()
    plan, seconds = planner.make_plan(client, task.prompt, max_subtasks=6,
                                      timeout=budget.slice(0.25, 120.0))
    task.record("plan", seconds, bool(plan), f"{len(plan)} subtasks")

    started = time.monotonic()
    entities, seconds = entity_stage.extract(client, task.prompt,
                                             timeout=budget.slice(0.2, 90.0))
    task.record("entities", seconds, bool(entities.get("signals")),
                f"{len(entities.get('signals') or [])} signals")

    started = time.monotonic()
    graph = retrieval.build(plan, entities)
    retrieved = {item["id"]: retrieval.query(graph, item["id"]) for item in plan}
    task.record("retrieval", time.monotonic() - started,
                any(retrieved.values()),
                f"{sum(1 for text in retrieved.values() if text)}/{len(plan)} subtasks with context")

    started = time.monotonic()
    module, steps = planner.write_module(
        client, task.prompt, plan, top=top, retrieved=retrieved,
        examples=ICL_EXAMPLES, timeout_each=budget.slice(0.5, 120.0))
    task.record("complete", time.monotonic() - started, bool(module),
                f"{len(steps)} subtasks completed")
    if not module:
        result.reason = "no_module"
        return result
    result.module = module

    if budget.remaining() < 90:
        result.reason = "delivered_without_verification"
        return result

    started = time.monotonic()
    testbench, seconds = planner.write_testbench(
        client, task.prompt, module, top=top, timeout=budget.slice(0.4, 120.0))
    task.record("testbench", seconds, bool(testbench), f"{len(testbench)} chars")
    if not testbench:
        result.reason = "no_testbench"
        return result

    diagnosis = ""
    for round_index in range(max_debug + 1):
        if budget.remaining() < 40:
            result.reason = diagnosis or "deadline_before_simulation"
            return result
        sim = simulate.run(module, testbench, workdir / f"sim_{round_index}",
                           top=top, timeout=min(180.0, max(30.0, budget.remaining() - 20)))
        task.record(f"simulate_{round_index}", 0.0, sim.ok, sim.kind)
        result.rounds = round_index
        if sim.ok:
            result.passed = True
            result.reason = "passed"
            return result

        if sim.kind == "compile_error":
            diagnosis = f"stage={sim.kind}\n" + sim.log[-2000:]
        elif sim.kind in {"sim_error", "timeout"}:
            # The testbench ran but printed neither a mismatch nor a pass. That
            # is a broken test, not an observation about the design: repairing
            # the module on it would be editing something nobody faulted.
            result.reason = "testbench_inconclusive"
            return result
        else:
            first = sim.mismatches[0]
            diagnosis = (f"testbench mismatch at t={first.get('time')} on "
                         f"{first.get('signal')}: expected {first.get('expected')}, "
                         f"got {first.get('actual')}")
        if round_index >= max_debug or budget.remaining() < 90:
            result.reason = sim.kind
            return result

        evidence = waveform.evidence(module, sim.mismatches, sim.vcd,
                                     inputs=input_ports(module))
        prompt = prompts.DEBUG.format(spec=task.prompt, module=module,
                                      diagnosis=diagnosis, evidence=evidence or "(no waveform)")
        answer = client.ask(prompt, max_tokens=2048, timeout=budget.slice(0.6, 180.0))
        repaired = extract_module(answer.text, top)
        task.record(f"repair_{round_index}", answer.seconds, bool(repaired), answer.error)
        if not repaired or repaired.strip() == module.strip():
            result.reason = "repair_declined"
            return result
        module = repaired
        result.module = module
    result.reason = diagnosis or "not_passed"
    return result
