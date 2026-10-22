"""Deterministic (model-free) prompt understanding for the generation front end.

This module is the single place where the rule-based reader in ``understand``
is attached to RTL generation.  Both the agent tree and the scoring tree use
it, so the acceptance rule lives in exactly one file.

The reader never calls a model.  A contract is only injected when it was
produced by a formal source (table / minimisation / truth conditions / FSM
structure) *and* the pipeline audit verified it.  Everything else is recorded
and ignored, so a rejected read can never influence generation.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

FORMAL_SOURCES = {"table", "minimize", "truth_conditions", "fsm_contract"}
FORMAL_TABLE_KINDS = {
    "waveform",
    "kmap",
    "truth",
    "state_transition",
    "state_diagram",
}

CONTRACT_HEADER = (
    "MACHINE-DERIVED, AUDITED PUBLIC BEHAVIOR CONTRACT:\n"
    "The following contract was derived without a model and passed the "
    "understanding pipeline audit. Preserve its exact truth-table, "
    "transition, output, and cycle semantics. If it conflicts with "
    "an interpretation, re-read the public prompt and do not invent behavior.\n\n"
)


def _persist_metadata(run_dir: Path, metadata: dict[str, Any]) -> None:
    """Record the verdict, creating the run directory if the caller has not.

    Diagnostics must never break generation: a rejected read used to raise here
    because the caller's directory did not exist yet, and the raise happened
    inside the fallback branch.
    """

    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "deterministic_understanding.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _load_build_spec():
    """Import the rule reader, tolerating both repository layouts.

    In the agent tree ``agent`` is already on ``sys.path``; in the scoring
    tree only ``agent/fpga_agent`` is packaged, so ``agent`` itself has to be
    added before ``understand`` can be imported.
    """

    try:
        from understand.bridge import build_spec  # type: ignore

        return build_spec
    except ImportError:
        pass
    agent_root = Path(__file__).resolve().parents[1]
    if str(agent_root) not in sys.path:
        sys.path.insert(0, str(agent_root))
    from understand.bridge import build_spec  # type: ignore

    return build_spec


def build_contract_context(
    task_id: str,
    prompt: str,
    run_dir: Path | None = None,
    *,
    include_tree: bool = False,
):
    """Return ``(prompt_suffix, metadata)`` for one task.

    ``prompt_suffix`` is empty unless the contract was accepted.  Metadata is
    always written to ``<run_dir>/deterministic_understanding.json``; an
    accepted contract is also dumped to ``<run_dir>/deterministic_understanding``.

    ``include_tree=True`` appends the reader's result as a third element, so a
    caller can build the structured IR from the same read instead of running
    the reader twice. A rejected read still comes back as ``None`` when the
    reader raised; when it merely failed acceptance the result is returned
    with ``verified False`` and callers must not consume its tables.
    """

    metadata: dict[str, Any] = {"status": "not_applicable"}
    try:
        build_spec = _load_build_spec()
        spec = build_spec(task_id, prompt)
        context = spec.context
        kind_detected = bool(
            context and FORMAL_TABLE_KINDS.intersection(context.table_kinds)
        ) or bool(context and context.artifacts.get("fsm"))
        accepted = bool(
            spec.ok
            and spec.verified
            and spec.source in FORMAL_SOURCES
            and kind_detected
        )
        metadata = {
            "status": "accepted" if accepted else "rejected_or_unavailable",
            "source": spec.source,
            "verified": spec.verified,
            "table_kinds": list(context.table_kinds) if context else [],
            "notes": list(spec.notes),
            "accepted": accepted,
        }
        suffix = ""
        if accepted:
            suffix = CONTRACT_HEADER + spec.spec_text
            if run_dir is not None:
                spec.dump(run_dir / "deterministic_understanding")
        if run_dir is not None:
            _persist_metadata(run_dir, metadata)
        if include_tree:
            return suffix, metadata, spec
        return suffix, metadata
    except Exception as error:  # never break generation because the reader failed
        metadata = {
            "status": "unavailable",
            "error": f"{type(error).__name__}: {error}",
            "accepted": False,
        }
        if run_dir is not None:
            _persist_metadata(run_dir, metadata)
        if include_tree:
            return "", metadata, None
        return "", metadata
