---
name: vivado-diagnostic-retrieval
description: Select local Vivado/RTL troubleshooting guidance from concrete public diagnostic signatures without category-only matches or private evaluator feedback.
---

# Diagnostic-matched local knowledge

## Current implementation

`fpga_agent.knowledge.VivadoKnowledgeBase.retrieve` reads
`knowledge/vivado_errors.json`. Each entry contains an ID, category, stage,
regular-expression patterns, summary and guidance. Consult
`knowledge/README.md` for maintenance and evidence requirements.

The controller calls retrieval during eligible repair feedback. This skill is
documentation of that implementation, not another copy of its prompt text.

## Selection and use

1. Collect the actual public static/tool diagnostic and its failing stage.
2. Require at least one entry pattern to match the diagnostic. The same category
   alone is insufficient. Category agreement only boosts an existing match.
3. Return up to the configured limit (default three); no hit is a valid result.
4. Check relevance to the failing file and scope before adopting guidance.
   A stage field is metadata, not currently a hard retrieval filter.
5. Treat guidance as a hypothesis, not a verified diagnosis or replacement RTL.
   Recheck the changed candidate and retain the retrieval trace entry IDs.

## Maintenance boundary

Add broadly reusable signatures only after inspecting real failure evidence.
No task-ID routing, reference answers or hidden testbench expected values.
Test a positive diagnostic, a similar non-match and category-only non-match.
Do not bulk-index vendor manuals until offline licensing, retrieval relevance,
memory overhead and enable/disable regressions are verified.

Validation: `tests/test_knowledge.py`. No vector index or ROSS document-search
MCP is currently installed; the project uses its small local signature library.
