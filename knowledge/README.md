# Local diagnostic knowledge maintenance

## Scope and runtime

`vivado_errors.json` is the active, offline signature library. Runtime retrieval
is implemented in `agent/fpga_agent/knowledge.py`. Skill documentation describes
how to use it; Python contracts enforce checks; this library explains observed
diagnostics. Do not repeat all three sources in every model request.

This documentation update does not edit the JSON or change retrieval scoring.
There is no ROSS vector database or online document service in the current Agent.

## Entry admission

For a new entry record the observed error, failing stage/file, the public source
of the diagnosis, applicability/exclusions, the attempted correction and its
rerun result. Keep that evidence in the relevant development run or report;
never embed a particular task's answer into knowledge.

Before activating a new entry, add positive, near-miss and category-only tests.
Measure candidate behavior with and without the entry on relevant different
tasks. Prefer no retrieval to loosely related guidance.

## Existing limitations to address separately

- Some patterns are broad single-word/phrase alternatives. A pattern hit is not
  sufficient to prove that all guidance applies to the offending file.
- `stage` is recorded but not enforced by the current retriever.
- Some historical entries mention evaluator adaptation/reference comparisons.
  They must not be used to expose private evaluator evidence to Agent repair.
  The public controller boundary remains authoritative. Do not silently claim
  that every entry has already been audited for every runtime context.

## ROSS resources

AMD offers separate local document bundles and online documentation access.
Downloading/installing a bundle does not integrate retrieval into this Agent.
Before using a local bundle, verify its own redistribution terms, provenance,
version, indexing/runtime costs, relevance and competition offline operation.
Do not assume the ROSS skills repository's MIT license covers all document data.

References: https://github.com/Xilinx/ross-ai-assistant and
https://www.amd.com/en/support/downloads/ross-agentic-ai.html
