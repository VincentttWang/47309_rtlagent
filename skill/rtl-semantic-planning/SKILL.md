---
name: rtl-semantic-planning
description: Review public-specification RTL plans for interface, timing, priorities and state/history obligations using the existing semantic contracts and plan checks.
---

# Public semantic planning

Use when a public specification needs temporal/state reasoning or an existing
plan fails quality/coverage checks. Do not select a solution by task name.

## Existing responsibilities

- `design_contract.py`: public interface and design obligations.
- `public_vector_contracts.py`: behavior evidence shared by vector routing,
  parameter normalization and public self-tests. Family labels are not gates.
- `semantic_contract.py`: evidence-backed temporal, priority and history needs.
- `semantic_ir.py`, `plan_quality.py`: structured plan parsing and checks.
- `generation.py`, `semantic_review.py`, `plan_revision.py`: model planning,
  review and revision under the current configuration.
- `compact_plan.py`: shared JSON planning for non-narrative designs, with
  interface/clock/reset checks and independent public-spec review.

These contracts already enter model inputs through Python. This file must not
be appended to those inputs as a second contract without a measured experiment.

## Review method

1. Tie each obligation to wording in the public specification; retain unresolved
   ambiguities rather than inventing a reset, latency, state or priority.
2. Identify combinational versus registered outputs, sampling edges and reset
   behavior; use cycle-based boundary examples where the specification demands it.
   A neighbour/adjacency mention alone does not identify a cellular automaton.
   Require local next-state AND temporal evolution evidence (a name is optional);
   ordinary neighbour-bit equations remain
   combinational unless the public specification requires stored updates. Even
   an automaton label does not add rollback or override a next-state-only scope.
3. For state/history behavior, verify capture, preservation, transition conditions
   and simultaneous-event priority. Do not demand FSM structure for every design.
4. Check that the structured plan covers the obligations without substituting
   mere schema completeness for semantic correctness.
5. Record truncation, incomplete output and parse failure separately from an
   incorrect plan. Preserve current budgets; raising them is not a correctness
   proof and changing policy requires regression.

## Bounded focused review

The default planning format is compact JSON, only when adaptive routing calls
for a plan. Simple direct generation is unchanged. The shared skeleton has
ports, clock/reset, register updates, output equations/timing, rules, optional
states, boundary checks and unresolved intent. Leave inapplicable arrays empty;
do not make every datapath an FSM or select schemas by problem identifier.
Retain validated narrative FSM cards and machine-derived public state tables.
Generic proposals and reviews share one planning deadline and at most five
semantic proposals. Each proposal has at most two format/transport recovery
calls (fifteen draft calls total at most); those calls do not spend a semantic
revision. A completed malformed object is retained for path-specific format
repair, never replaced with raw thought or silently given invented behavior.
Validation identifies exact field paths, missing/extra keys and required types
across output, register, interface, reset, rule and state rows. If a format
recovery stalls, rebuild JSON containers using a full key checklist while
preserving behavioral values, within the existing two-call recovery limit.
Missing nullable latency/initial metadata canonicalizes to null (unspecified),
with the transformation recorded. Never replace missing metadata with zero,
guess a clock/reset or fill absent equations; all plans still require semantic
review, including initialization and output timing. Truncated content is unusable
even when its visible JSON could be normalized.
State outputs may be string equations or scalar output maps; explicit initial
values may be expressions or integers, but schema validity does not authorize
initialization absent from the public specification.
Only a confirmed semantic rejection requests a new compact proposal. Recheck
a complete objection on the SAME plan before turning it into behavioral
feedback; withdraw invented initialization, misnumbered taps, globalized
state-specific predicates and unsupported extra cycles. This is a second
model review, not proof. Reviewer protocol failure keeps the same plan:
two verdict attempts reserve one additional confirmation only if a format
retry used the second slot before the first complete objection. They can
otherwise fall back to bounded assigned-clause review (at
most eight clauses), including rejection recheck, plus remaining behavior
when needed. Recovery is non-recursive and shares the original deadline.
If recovery is exhausted, report review unavailable, not a proven RTL defect.
For Qwen/vLLM, drafting, format repair and the first correction of a confirmed
counterexample request complete direct JSON. Repeating the same rejected card
enables thinking on the next semantic revision; independent review still reasons.
Each draft reserves time for review within the existing shared deadline.
Use the existing token budgets; incomplete final
JSON is still unusable. Neither schema validity nor review is a proof.
Only complete final content is usable. Never replace missing content with raw
thought, even if a JSON example occurs inside it. A truncated plan is not usable.
Record schema/review/transport failure separately and do not proceed with an
unvalidated generic plan. `legacy_text` is an internal compatibility path, not
the default or a fallback for an invalid JSON plan; it also cannot consume raw
thought as final content. Tests of that old path use it explicitly. Old labelled
section requirements apply only to that compatibility path, not to JSON cards
or concise repair planning. Each stage requests one output format.

`plan_consistency.py` rejects explicit state-selector encodings that cannot
represent their guarded named states. For fully recognized public feedback
updates, it safely interprets only bounded bit equations and supplies a concrete
pre-edge/post-edge counterexample. Unknown notation abstains; no successful
mechanical check proves an arbitrary equation correct or generates a DUT.
It also checks explicit predicate-scope declarations against concrete state
guards. A promise that a predicate applies only in one named state cannot
justify guarding other states with it. Unknown wording abstains; no protocol
length, state machine or destination is inferred from a task identifier.

Interface declarations and the standard one-bit-port boilerplate are owned by
the contract/schema validator, not extracted again as conditional prose.
Behavioral conditions retain their public text but use assigned rule IDs in
review output; copying a long sentence verbatim is not a semantic requirement.
An unnumbered remaining-behavior scope uses an empty rule_checks example and
list; it must not recycle IDs from conditional scopes or the plan. Protocol
recovery rechecks the same plan and may use only a complete final verdict,
not partial content or raw reasoning. Qwen can correct a completed protocol
error with thinking disabled; truncated semantic review still needs a complete
semantic verdict. Never erase a real counterexample merely to repair formatting.
Output timing describes the output itself: reading a register does not make
a combinational equation registered, and zero latency does not override old
sampled values in sequential assignments. Reject with a concrete public
condition/trace and conflicting effect, not equivalent redundant updates.
Complete coverage and concrete evidence remain mandatory. Partial verdicts or
unfinished reasoning do not become revision feedback. Only a complete focused
counterexample can reject a plan; acceptance requires every assigned scope and
remaining output timing/history obligations to pass review.

- Check an explicit card's binary transition guards mechanically first. If
  overlapping guards lead to different destinations without a priority table,
  report the witness valuation and request an explicit resolution based on the
  public specification. This diagnoses an underspecified card, not the correct
  destination. Do not invent ordering or mutual-exclusion assumptions.
- Leave priority-bearing cards and contextual wildcard/hold transitions to
  semantic review. Compatible guards with the same destination are not by
  themselves evidence of a transition conflict.
- Treat the dedicated, public-validated reset field as separate from normal
  transitions. Matching reset-only rows are redundant, not competing event
  priorities; conflicting reset destinations and extra effects still need
  review. Never suppress overlap between two normal events.
- Review event effects in every applicable state and include no-event cases.
  An event naming a destination is not necessarily a global toggle. Do not
  derive destinations from a task name or private grading evidence.
  For small binary cards, use `_card_input_cases` as explicit plan evidence:
  retain all matching targets, do not choose a priority or assume uncovered
  cases hold. Focus Qwen3/R1 reviews on bounded groups under one shared deadline;
  request concrete condition/effect evidence, not vague verification promises.
  Qwen3's switch is binary: bounded semantic review may enable thinking with a
  complete thinking-plus-verdict token budget, while schema repair and RTL
  generation remain direct. Do not describe this as GPT-style low effort.
- Review-directed revisions consume only diagnostic-matched knowledge entries.
  Record unchanged cards and explicitly request concrete guard/destination
  corrections on the next bounded revision; reworded explanations alone are
  not evidence of progress. Keep review acceptance mandatory before generation.
- A failed attempt is not a validated-plan cache. Preserve old artifacts but
  generate a fresh plan on rerun. Keep incomplete reasoning separate from final
  verdicts; never treat truncation as a proven semantic flaw.

Relevant tests: `tests/test_semantic_contract.py`, `tests/test_semantic_ir.py`,
`tests/test_semantic_review.py`, `tests/test_reasoning.py`, `tests/test_agent.py`. Public self-tests and official
grading provide separate evidence; none of these checks proves every plan right.

## Boundary review and unresolved intent

`public_boundaries.py` adds conditional public-only guidance to Agent planning
and generation and semantic review, and records `public_boundary_review.json`. It is not applied to
the official baseline. Keep this guidance separate from authoritative facts:

- Distinguish unspecified power-up state from specified reset/initialization.
  Never derive an initial zero from a private reference or add it to chase a grade.
- Review output state and input-history state independently. An output reset
  alone does not define whether history is reset, frozen or continuously sampled.
  Cover input changes during reset and the first post-reset sampling edge;
  document competing interpretations if public wording does not resolve them.
- For buggy mux examples, review width, operator sizing and selection mapping
  separately. Do not reverse selection merely to match a private evaluator.
- For explicit distributed-feedback shifting, normalize public tap locations
  to packed indices without requiring a Galois/LFSR label. One-based numbering
  needs explicit evidence (such as an N position in an N-bit register);
  zero-based indices are handled separately. Unresolved conventions abstain.
  For a local cellular table, update all cells from the same old generation.
- Keep transaction-start conditions scoped to synchronization, not payload,
  unless the public clauses explicitly extend them. Compare pre/post-edge
  traces rather than infer timing from state labels alone.

These are review obligations, not new ground-truth behavior. Generated tests
that choose an unsupported interpretation remain advisory and ineligible for
behavioral repair. Test coverage does not resolve an ambiguous specification.

Classification is performed by Python, not a separate model classifier.
`classification_evidence` records public behavior separately from keyword hints.
Recognized feedback shifting and local temporal updates override incidental
operator/family labels; other families still retain heuristic routing. A routing
feature does not authorize a deterministic oracle: the latter also validates
the interface, clock/reset, complete behavior parameters and boundaries.
Test renamed/omitted family labels, paraphrases and missing/contradictory clauses;
parameter changes alone do not demonstrate wording generalization.

For sequential public self-tests, propagate expected state through the entire
stimulus trace. Repeated events need not repeat their initial effect. Derive
expectations independently of candidate RTL; on a mismatch, distinguish a DUT
defect from an incorrect oracle or sampling race before behavioral repair.
Qwen3/vLLM self-test generation and a separate oracle review may enable thinking
with a complete budget. An invalid/truncated review does not accept the test;
both calls share the self-test deadline. This does not promote an LLM-generated
test to authoritative evidence.
