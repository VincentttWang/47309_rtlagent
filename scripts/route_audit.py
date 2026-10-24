"""How good is the router? Measure it instead of arguing.

    python3 scripts/route_audit.py <tasks_dir> --taxonomy <WORKFLOW_CLASSIFICATION.md> \
        [--results run.json] [--choice choice.jsonl]

Three questions are answered, in order:

1. **Cue precision.** For each literal cue, of the problems it fires on, how many
   belong to the class it claims? This is the only honest way to size a router,
   because a cue that fires on half the corpus (measured: keyword families fire
   on 91 problems and are right on 43) cannot be a decision.

2. **Evidence coverage.** How many problems print something a parser can read at
   all? This is the split that predicts outcome, not the topic taxonomy: with
   evidence the pipeline is +8 problems over the baseline single shot, without
   it the pipeline is -3 (docs/expert_routing_20261024.md).

3. **What a route is worth.** With ``--results`` (one JSON record per graded
   task: task, level, path, reason, rounds, elapsed) and the baseline levels, the
   policies are simulated so a router change can be priced before it is run.

Nothing here calls a model. The point is that a routing decision should be
measurable without running the whole pipeline.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

from verilogcoder import router  # noqa: E402

WEIGHTS = {"L0": 0.0, "L1": 0.2, "L2": 0.6, "L3": 1.0}

# cue -> the taxonomy label it is claiming to identify
CLAIMS = {"kmap": "W2", "waveform": "W3", "fsm": "W4"}


def taxonomy(path: Path) -> dict[str, str]:
    """``{task: W label}`` from the hand-written classification document."""
    labels, current = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        header = re.match(r"###\s+(W\d)\.", line)
        if header:
            current = header.group(1)
        elif current:
            for task in re.findall(r"`(Prob\d+_[A-Za-z0-9_]+)`", line):
                labels[task] = current
    return labels


def problems(directory: Path) -> dict[str, str]:
    out = {}
    for prompt in sorted(directory.glob("Prob*/prompt.txt")):
        out[prompt.parent.name] = prompt.read_text(encoding="utf-8", errors="replace")
    return out


def read_results(path: Path) -> dict[str, dict]:
    records = []
    if path.suffix == ".jsonl":
        records = [json.loads(line) for line in
                   path.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        records = data if isinstance(data, list) else list(data.values())
    return {record["task"]: record for record in records if record.get("task")}


def read_baseline(path: Path) -> dict[str, str]:
    levels = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        found = re.match(r"(Prob\w+)\s+(L[0-3])", line.strip())
        if found:
            levels[found.group(1)] = found.group(2)
    return levels


def read_choice(path: Path) -> dict[str, dict]:
    return {json.loads(line)["task"]: json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks_dir", type=Path)
    parser.add_argument("--taxonomy", type=Path, required=True)
    parser.add_argument("--results", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--choice", type=Path)
    args = parser.parse_args()

    prompts = problems(args.tasks_dir)
    labels = taxonomy(args.taxonomy)
    print(f"problems {len(prompts)} | taxonomy {len(labels)}")
    if set(prompts) - set(labels):
        print(f"  not in the taxonomy: {sorted(set(prompts) - set(labels))}")

    routes = {task: router.decide(text) for task, text in prompts.items()}
    kinds = Counter(route.kind for route in routes.values())
    print(f"routes: {dict(kinds)}  (of {len(routes)})")

    # ---- 1. cue precision against the human labels -------------------------
    print("\n== cue precision (fired -> taxonomy label) ==")
    for kind, claimed in CLAIMS.items():
        fired = [task for task, route in routes.items() if route.kind == kind]
        spread = Counter(labels.get(task, "?") for task in fired)
        hit = spread.get(claimed, 0)
        print("  %-8s fires %3d  %s=%d (%2.0f%%)   %s"
              % (kind, len(fired), claimed, hit, 100 * hit / max(1, len(fired)),
                 dict(sorted(spread.items()))))
    abstained = [task for task, route in routes.items() if not route.verified]
    missed = [(task, labels.get(task)) for task in abstained
              if labels.get(task) in CLAIMS.values()]
    print("  abstained %d, of which the taxonomy expects a tool: %s"
          % (len(abstained), missed or "none"))

    # ---- 2. evidence coverage ---------------------------------------------
    print("\n== evidence coverage by taxonomy label ==")
    print("  %-4s %4s %8s %s" % ("label", "n", "evidence", "route kinds"))
    for label in sorted(set(labels.values())):
        tasks = [task for task in prompts if labels.get(task) == label]
        if not tasks:
            continue
        with_evidence = sum(1 for task in tasks if routes[task].verified)
        spread = Counter(routes[task].kind for task in tasks)
        print("  %-4s %4d %6d/%3d %s" % (label, len(tasks), with_evidence,
                                         len(tasks), dict(spread)))

    if args.choice:
        choice = read_choice(args.choice)
        print("\n== what the model's own choice would have added ==")
        extra = []
        for task, record in choice.items():
            cue = routes.get(task)
            if cue is None or cue.verified:
                continue
            if record.get("effective") in CLAIMS:
                extra.append((task, record["effective"], labels.get(task)))
        print("  cue-silent problems the model routed to a tool: %d" % len(extra))
        for row in extra[:10]:
            print("    %-30s -> %-9s taxonomy %s" % row)
        false_positives = [(task, record["effective"]) for task, record in choice.items()
                           if routes.get(task, router.PROSE).verified is False
                           and record.get("effective") in CLAIMS
                           and labels.get(task) not in CLAIMS.get(record["effective"], "")]
        print("  model routed a problem with no such evidence: %d %s"
              % (len(false_positives), false_positives[:6]))

    # ---- 3. price a policy ------------------------------------------------
    if args.results and args.baseline:
        current = read_results(args.results)
        baseline = read_baseline(args.baseline)
        graded = [task for task in current if task in baseline]
        print("\n== policy pricing over %d graded problems ==" % len(graded))

        def score(tasks, value):
            return sum(WEIGHTS.get(value(task), 0.0) for task in tasks)

        now = score(graded, lambda t: current[t].get("level", "L0"))
        print("  as run                : %.4f" % (now / len(graded)))

        checked = {"kmap", "wave_table", "fsm", "invariants", "logic_spec"}
        keep_verified = score(graded, lambda t: current[t]["level"]
                              if current[t].get("path") in checked
                              else baseline[t])
        print("  keep verified paths,\n"
              "  else baseline single  : %.4f  (%+.4f)"
              % (keep_verified / len(graded),
                 (keep_verified - now) / len(graded)))

        cue_only = score(graded, lambda t: baseline[t] if not routes[t].verified
                         else baseline[t])
        print("  (reference) baseline  : %.4f" % (score(graded, lambda t: baseline[t])
                                                  / len(graded)))

        print("\n  per-cue outcome (as run):")
        for kind in ("kmap", "waveform", "fsm", "prose"):
            tasks = [t for t in graded if routes[t].kind == kind]
            if not tasks:
                continue
            levels = Counter(current[t]["level"] for t in tasks)
            base = Counter(baseline[t] for t in tasks)
            print("    %-8s n=%3d  run %s   baseline %s"
                  % (kind, len(tasks), dict(sorted(levels.items())),
                     dict(sorted(base.items()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
