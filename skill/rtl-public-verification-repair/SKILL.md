---
name: rtl-public-verification-repair
description: Verify and repair model-generated RTL using the public specification, conservative static checks and bounded Vivado runs; distinguish self-test evidence from private final grading.
---

# Public RTL verification and repair

## Applicability and implementation

Use when a model-generated candidate requires verification or an existing
Agent repair needs diagnosis. Inputs are the public prompt/interface, candidate,
tool configuration, remaining deadline and public validation artifacts.

Implemented by `fpga_agent.controller.run_controller`,
`fpga_agent.evaluation.evaluate_public_candidate`, `fpga_agent.self_test`,
`fpga_agent.vivado` and `fpga_agent.repair`. Inspect
[implementation-map.md](references/implementation-map.md) before modifying this
workflow. This skill documents current code; it is not injected into prompts.

## Workflow

1. Check the public interface and conservative structural findings before Vivado.
2. Compile/elaborate the DUT; when an accepted public-specification test exists,
   run its bounded simulation, then the applicable synthesis check.
3. Read the first causal diagnostic and distinguish candidate defects, testbench
   defects, environment failures and timeouts. Inspect actual files/stages;
   do not infer a functional error merely from a generic failure category.
4. Retrieve only diagnostic-matched knowledge. Repair the candidate only from
   eligible public evidence. An invalid or advisory LLM-generated test must not
   become an authoritative behavior oracle.
5. Revalidate changed RTL under the existing round/deadline budget. Preserve
   candidate hashes, evaluation results, repair decisions and termination reason.
6. Report exactly what passed. Compilation or synthesis alone is not functional
   proof; a public self-test pass is not an official L2/L3 grade.

## Evidence boundaries

Fully recognized neighbor-vector and arithmetic-shifter specifications receive
public-derived directed tests, without a model-written oracle. Neighbor tests
cover every walking bit, complementary patterns and explicit zero/wrap endpoints.
Shift tests cover all public selector distances, signed right shifts, load over
enable priority and disabled hold after initialization by load. Missing clauses
reject these templates; they do not infer omitted behavior or key on task IDs.

For local direct diagnostics retain current RTL: first request a local edit,
then targeted correction of the diagnosed expression/declaration, then replacement
of its enclosing affected block after repeated ineffective edits. Exact duplicate
responses use the same scoped escalation rather than discarding the entire design.
Require preserving unrelated interface, logic and timing; this is a model repair
instruction, not a proof that arbitrary generated edits are behavior-preserving.
Whole-design regeneration remains a separate route for recognized structural
conflicts or repeated executed functional counterexamples. Two exact duplicate
semantic-error repairs may also request fresh model generation; compiler syntax
errors keep their local/block recovery. Behavioral fresh generation omits the
initial plan and IR as well as rejected code, avoiding stale-plan anchoring.
Keep that invalidation for subsequent model repairs and mechanical preflight;
do not reintroduce the rejected plan as an implementation constraint.
Normalize compiler
source paths for repetition detection; distinct diagnostic messages are not the
same error merely because their stage matches. Literal-count mixed replication
and concatenation is diagnosed with generic brace syntax, not auto-rewritten
into a task solution. Regression includes valid nested concatenations.

Retain at most eight bounded executed public SELFTEST_FAIL observations across
repair rounds. Label them as failures of older candidates, not proof that the
current candidate still fails or a substitute for the full public specification.
Repeated public failures request causal replanning even when the failing input
changes; this alone does not require discarding the whole candidate. Recheck the
complete affected public table/control modes rather than patching only its first
counterexample. For Qwen, this escalation enables thinking for the repair-plan
call with configured token headroom and bounded time reserved for final RTL.
Final RTL generation remains a separate non-thinking call; raw or truncated
reasoning never becomes a usable repair plan.

Repeated identical executed SELFTEST_FAIL assertions can trigger fresh
generation, even without private mismatch counts. Different DUT actual values
do not hide the same public assertion plateau. On functional plateaus, omit
the suspect initial plan and IR from
repair prompts instead of asking the model to preserve their equations; rebuild
from the original public clauses and executed diagnostic. Ordinary local repairs
retain the fallible plan context.
Repair plans use completed final
content only: truncated output and raw thinking are never accepted as a plan.
The Qwen wrapper permits six evaluations within the unchanged one-hour ceiling;
this is not a promise to run each task for an hour or to achieve a passing grade.

- Private reference RTL, evaluator tests and private mismatch values belong only
  to final grading, never to planning, retrieval or repair feedback.
- A generated test is evidence only after successful execution; tests sharing a
  model's misunderstanding cannot independently prove the specification.
- Do not weaken assertions or turn infrastructure failures into RTL edits.
- Diagnostics record first causal evidence and repair ownership. Explicit license,
  runtime-library and unsupported-command failures are environment problems;
  tool crashes are suspected defects, not proof of a reproducible tool defect.
  No RTL repair or speculative semantic review is called for those failures.
  Combined compiler failures use actual source locations and DUT-only isolation;
  an independently compiling DUT must not be changed to repair a broken test.
  Incomplete terminal verdicts remain unverified and use existing test recovery.
- MCP is not connected. Existing execution uses subprocess/Tcl scripts. Do not
  claim an MCP call or official score from documentation alone.

## Validation and provenance

Direct DFF specifications with a fully recognized plain sampling clause now
receive deterministic public sampling/hold tests in `self_test.py`. Tests drive
away from the active edge, check after NBA settling, and do not assert a hidden
power-up value. Feedback, reset, enable or extra unrecognized behavior rejects
this narrow template and falls back to an advisory test. Width and port names
are derived from the public interface, never a dataset task identifier.

Conditional reset/history and mux-intent review is shared through
`public_boundaries.py`; each run records its public-only obligations. It does
not elevate model-generated tests into authoritative repair evidence. Final
private scoring remains separate and can disagree with public checks.

For explicitly per-bit sticky events and independently enabled storage slices,
use `public_storage_tests.py` only when the public clock/reset and relevant
behavior are recognized. Per-bit checks vary one bit while others do not have
an event, then accumulate multiple events. Prime history with a constant level
that suppresses the specified event, so unspecified reset-history treatment
cannot supply a hidden expectation. Slice tests require complete, nonoverlapping
enable-to-source mappings from public clauses; cover every enable combination
with walking/complementary data. Establish slice state by a full write rather
than asserting an unstated reset value. Missing clauses, extra controls, priority
variants and unsupported timing abstain. These builders produce testbenches only;
model-generated RTL and repairs remain mandatory. Executed discrepancies enter
the existing controller budget, not private evaluator feedback.

Per-bit quantification and independent-slice obligations are shared by planning,
generation, repair, test generation AND test-oracle review. Keep a model review
advisory even with correct evidence quotes: an authentic quote can still be
misinterpreted. Do not accept a scalar-wide effect merely because the review
repeats the public sentence. Independent public tests are a narrow fallback,
not a universal semantic proof.

The same public-only guidance now covers packed versus unpacked ports,
operator/result widths, vector endpoints, counter rollover/control priority,
shift/rotation pre-edge mapping and complete combinational assignments. Load
only guidance whose feature is present in the public prompt; do not demand an
FSM or introduce reset, latency, default values or feedback positions absent
from that prompt. Generation and repair share this guidance in Python.

Distributed-feedback public tests, classification evidence and parameter guidance
share `public_vector_contracts.py` instead of duplicating tap parsers or requiring
a Galois/LFSR name. Left/right direction and one/zero-based tap conventions are
derived from public clauses, not from a named algorithm. A local-update test is eligible only with a
complete local truth table, explicit zero endpoints, recognized load/clock and
symmetric neighbor behavior (no unstated left/right index convention).
Neither the cellular-automaton name nor a particular rule number is required;
explicit per-clock local behavior is. Routing recognition is weaker than test
eligibility and must not bypass complete-table/control/boundary validation.
Tests propagate the old generation simultaneously, sample after NBA settling,
and exercise walking bits, complements and repeated steps. Unknown variants
abstain. These generators create test expectations, never a DUT or a solution;
Agent RTL and repairs must still be generated by the actual model.

Separate token exhaustion from request timeout and broken transport. Preserve
partial final content and reasoning separately; a stream ending without a
completion marker is not a completed answer. Do not promote a JSON example
inside unfinished reasoning into a final plan. Baseline diagnostics are for
reporting only and never enter the Agent repair prompt.

Regression coverage: `tests/test_public_boundaries.py`. Existing grading levels
and completed benchmark artifacts are unchanged. No live score improvement has
been measured for these additions.

## Offline lint-assisted diagnosis

`vivado_lint.py` adapts the evidence policy of ROSS `vivado-rtl-lint`, rather than
installing its MCP skill verbatim. During public Agent evaluation, run lint only
after DUT compile/elaboration succeeded and an actionable DUT failure remains.
An already passing design has no additional lint process. Only Vivado 2026.1 is
enabled; the caller can disable it with `lint_enabled=False`.

Cap the extra process at 90 seconds and 10% of the remaining evaluation budget;
less than 100 seconds remaining skips it. Use a fresh candidate-only non-project
session and explicit public top/part. Save script, transcript, seven-column CSV,
candidate hash, normalized findings and status. Explicitly request vendor CSV
format; extension/version alone does not guarantee CSV. Require normal exit,
the actual completion marker and finding count agreement with the transcript.
Unknown schema, unsupported command, timeout or missing report means unavailable,
not zero findings. Do not inspect private grading files or scan external sources.

Lint findings are supplementary in the normal model repair prompt, never a new
failure gate or an official grade. Preserve public ports/widths, clock edges,
reset requirements and intentional truncation. Do not mechanically apply vendor
recommendations to remove ports, add default zero/reset values, unify clock edges
or change operators. A warning alone is not an executed behavioral counterexample.
Revalidate every model-produced change with the existing public checks and final
private scoring boundary. No new task-specific test or RTL generator is introduced.

Sources: [ROSS simulation diagnostics](https://github.com/Xilinx/ross-ai-assistant/blob/main/skills/vivado-simulate-rtl/references/diagnostics.md),
[ROSS lint skill](https://github.com/Xilinx/ross-ai-assistant/blob/main/skills/vivado-rtl-lint/SKILL.md),
[CSV Tcl setup](https://github.com/Xilinx/ross-ai-assistant/blob/main/skills/vivado-rtl-lint/tcl-reference.md).
Implementation is original project code; upstream scripts are not vendored.
Validation: `test_diagnostics.py`, `test_evaluation.py`, `test_controller.py`,
`test_vivado_lint.py` and local `scripts/check_ross_public_tools.py`. No measured
LLM pass-rate gain is claimed; online research and cross-simulator arbitration
remain unavailable in the offline competition path.

## Incomplete tests and explicit reset timing

Keep test-generation failure separate from DUT failure. `self_test.py` retries
invalid or truncated model output once on the same public specification, within
one shared deadline. Preserve final content and reasoning separately. The retry
requests concise directed reset, no-event, single-event and simultaneous-event
traces; it must not receive candidate RTL or private grading feedback.

`rtl_checks.py` checks an explicit asynchronous reset only in recognizable
clocked blocks that directly use the sole public reset. Do not require reset
on unrelated history/datapath registers or infer missing polarity. Agent public
evaluation and repair preflight enable this check; private final grading does
not use this added check. Findings enter the existing repair round budget.

When requested self-testing has no successful execution, report behavior as
unverified or advisory-failed even if structural checks passed. Do not promote
a model-written test to an authoritative repair oracle, or treat a public test
pass as an official grade. Final private grading remains an independent step.

Validated compact plans also enter public static evaluation and repair preflight.
An explicitly combinational public output assigned only in clocked RTL is a
plan/implementation timing conflict, even when optional latency metadata is null.
This conservative check does not prove equations or forbid alternate internal
register names. Findings use existing RTL repair rounds, never baseline answers.

Clock/reset review requirements apply only when supported by the public behavior
or an actual testbench timing construct. Positive observations such as "no races
because there is no clock" are not missing-clock requirements. Review JSON must
separate `oracle_error`, `timing_error`, `test_code_error` and `coverage_gap`.
Each rejection requires a real public-specification quote, a real test-code quote
and a concrete explanation. An expected-value rejection also requires an input
witness and differing expected/asserted values; equivalent numeric literals do
not constitute a difference. Coverage gaps call for additional cases, not changes
to correct assertions or speculative DUT edits. Re-review invalid grounding once
within the shared deadline; preserve both verdicts. Unavailable or still-invalid
reviews remain invalid evidence. Quotation and schema checks are mechanical
grounding checks, not a proof of every model review claim.

Public priority-encoding tests obtain index direction only from explicit prose
or discriminating multi-hot input/output examples. Illustrative example widths
may differ from the interface; test widths and port names come from that interface.
One-hot examples do not establish priority. Conflicting clauses/examples, malformed
literals, missing zero behavior and unrecognized variants abstain. For recognized
combinational inputs up to eight bits, enumerate every input as well as directed
cases. These scripts generate test expectations only, never DUT implementation;
the actual model must still generate and repair RTL. The same public-example
obligations enter planning, generation and repair guidance without a task-ID rule.

Testbench hierarchy checks inspect executable code, ignoring comments and string
literals. Named port connections and diagnostic prose are not internal signal
access; actual `dut.state` reads remain forbidden. This lexical distinction does
not relax bans on private references or external file/tool access.

Test-oracle review must accept independent reference state computed from public
inputs as legitimate methodology. A rejection requires an actual trace/value or
identified drive/sample/check timing defect; lack of DUT-internal access is not
a defect. Qwen test retries use non-thinking complete-code output after the first
reasoned attempt, and first generation/review calls reserve time for recovery.

When requested behavior verification remains unavailable after structural success,
the controller attempts up to two public-only test recoveries within the same
remaining global deadline, including evaluations already marked failed with
behavior_unverified. Record each attempt separately; evaluate a recovered test
before selecting an RTL repair. Recovery receives no DUT/private feedback.
Unavailable or failed advisory tests never trigger speculative RTL edits or stop
as success; an unrecovered case terminates explicitly behavior_unverified.
Each recovery receives at most 180 seconds and half the remaining global budget.
Preserve a complete public-only test as `review_candidate.sv` even when its review
fails. Invalid/incomplete/timed-out reviews re-review that same test with direct
JSON output; confirmed test defects repair the previous test with its diagnostic,
not a context-free replacement. Neither path receives DUT or private test data.
After two unavailable reviews, independently regenerate the public test once,
without old test expectations or DUT input. Confirmed test defects retain their
repair context. If verification remains unavailable and sufficient round/deadline
budget remains, permit one independent model-generated design proposal, not an
edit based on a fabricated failure. Omit old RTL, plans and rejected expectations;
review its complete repair plan for internal contradictions before coding. Require
two distinct real plan quotes for a model consistency objection and use the existing
bounded revision path. Unknown consistency review is not correctness proof.
The new candidate receives normal verification and never passes merely because it
was regenerated. This route is uniform across task families, not a task-ID fallback.

Enumerated public control modes must each receive semantic review even when their
wording contains no if/when. Compare the actual equation and an asymmetric trace,
not a prose label or width/popcount invariant. Slice-direction syntax repairs
must recheck affected endpoint mappings; syntactically valid is not equivalent.
`public_rotation_tests.py` tests only complete explicit rotation/load/hold tables.
Derive names, widths, selector encodings, directions and distances from public
clauses; missing/conflicting modes and unsupported timing/control abstain. Initialize
by load, exercise load under every selector, walking/complement data and repeated
rotations. For an unstated clock edge check after a full cycle, without asserting
power-up state or choosing an edge from a private evaluator. These are testbench
oracles, not DUT implementations. No task IDs or stored dataset solutions are used.

Relevant unit suites: `tests/test_evaluation.py`, `tests/test_controller.py`,
`tests/test_self_test.py`, `tests/test_diagnostics.py`, `tests/test_repair.py`.
Measure pass rate and wall time separately before changing runtime policy.

### Uniform unconfirmed-review recovery

For compact state cards with at most four binary inputs, eight states and 64
enumerated cases, a transition rejection must provide an exact public quote,
actual source/input case, actual planned targets and a distinct model-derived
required target. Check the planned targets mechanically; do not derive a
reference transition table from task names. Only grounded comparisons enter
planning revision, not unrelated prose objections. Independent rechecks omit
previous conclusions. Unsupported timing/output/reset objections or unresolved
priorities remain unknown, not accepted and not invented transition defects.
Grounding proves the comparison refers to the actual card, not that the model's
interpretation of the public clause is correct; independent public checks remain
necessary. A declared binary event must be considered even if the card's guards
never use it.

Acceptance of an enumerable binary state card now requires `transition_checks`
for every projected source/input case, not merely consistent rule prose. Each
check identifies the case, exact public clause, model-derived required target
and source-specific explanation. The script computes the actual card target;
missing/duplicate/unsupported coverage is unknown, and a grounded disagreement
uses existing bounded revision/confirmation. Quote presence and coverage are not
proof of correct public interpretation. Reset/output timing remain separately
reviewed. Auxiliary history/counters, more than four binary inputs/eight states
or more than 64 cases abstain from this projection; do not invent a temporal
reference machine to fill the gap.

Retain verified coverage in `behavior_coverage.json` and generation context.
Public test generation/recovery and actual-RTL review receive only scenario
inputs, abstract context labels and public clauses, with required targets and
old plan equations omitted. Independently derive test expectations and establish
contexts through public stimulus, never internal DUT reads. These cues improve
coverage but do not automatically generate a test, prove it executed or resolve
the current procedural/temporal candidate-review limitations.

Every task family uses the same recovery guard after bounded review retries.
A complete, structurally validated final-content plan may remain a conditional
proposal when public self-testing is enabled and no known mechanical conflict
exists. Do not require any particular deterministic test builder to recognize
the prompt. Compact cards and legacy semantic-card/prose paths share this guard.
Confirmed conflicts still trigger revision; incomplete plans still require format
recovery. Disabled self-testing retains the unavailable-review stop for all families.

Keep `semantic_review_accepted=false` and `behavioral_verification_required=true`.
The actual model generates RTL; repair receives neither the conditional plan nor
its IR as accepted semantic context. Require executed public behavior verification:
missing/failed advisory tests use the existing bounded test recovery and remain
unverified, never pass through compilation alone. Keep current deterministic
self-tests unchanged as optional evidence tools, not flow-permission gates.

Numeric packed-expression objections may include a quoted public clause, a plan
expression, pre-edge values and differing planned/required values in any compact
card. `review_evidence.py` checks supplied witness arithmetic, not the correctness
of the claimed public interpretation. Miscomputed/malformed supplied witnesses
are invalid review evidence. Other supported conflict categories may use the
existing concrete public-clause/plan comparison without invented numeric values.
Neither valid arithmetic nor unavailable arithmetic proves semantic correctness.
Non-enumerable review paths and private final grading remain unchanged.

For explicit compact-plan concatenations, give the reviewer bounded mechanical
endpoint observations derived from the model's own expression. Compare those
observations with public clauses and plan prose rather than trusting direction
labels alone. Calculations explicitly assume unsigned descending packed ranges;
ascending slices require compatible declarations and unavailable calculations
are not automatic defects. Scripts do not invent the required update equation,
approve the semantic plan or emit RTL. The actual model still reviews semantics.

Repair also receives bounded endpoint probes of supported concatenation
assignments in the current model RTL and proposed repair expressions. Use
literal unsigned descending declarations only; ambiguous names, signed or
parameterized/ascending declarations abstain. Retain the observations and final
code-generation prompt as artifacts. They describe actual expression values,
not expected behavior. Compare them against public clauses; an accepted repair
plan or structurally validated IR is not an authority to preserve a wrong
datapath equation. Clean regeneration omits rejected-code expression probes
and may use declaration widths solely to explain the new model proposal.

### Shared index-relation audit

Public vector interfaces and indexed internal/shift behavior receive the same index audit in planning,
semantic review, RTL generation, public test generation/oracle review and
repair. Derive each output/update's source indices, operation, control scope
and endpoint behavior independently. Declaration order, numeric index order,
shift direction and serial transmission order are not interchangeable. Use
public examples and asymmetric endpoint/interior probes; do not impose a
default convention or assert an unspecified endpoint value.

Model plans may place up to three JSON witness objects (legacy `INDEX_CHECK` JSON
strings remain accepted) in the existing `boundary_checks` list, or prefixed JSON
on separate repair-plan lines. Nonempty descriptive objects are retained for
semantic review. Unsupported optional witness arithmetic does not discard a
complete design; essential interface/equation validation remains strict.
Witness keys are `spec_quote`,
`expression`, `values`, `expected`. Quotes must occur in public text and the
probed expression must also occur outside its witness in the proposed equation.
The bounded interpreter checks literal unsigned slices/concats, bitwise
operators and constant logical shifts. It never infers expected behavior,
generates DUT code or approves a semantic interpretation. Unsupported syntax,
missing values/quotes/checks and ambiguous declarations remain explicitly
unknown. Arithmetic conflicts use existing plan revision; consistent arithmetic
still needs independent semantic review and executed behavior verification.

Current-RTL scalar/word assignments and compact-plan expressions supply
bounded actual-value observations, not only concatenation probes. Preserve
repair `index_witness_audit.json` and revised audit artifacts. The old
literal-English wiring rejection and duplicated named serial/Galois repair
branches have been removed; existing independent public test builders remain.
The shared index audit itself adds no mandatory plan fields or model calls.
Baseline policy and private feedback boundaries remain unchanged.
Unit coverage is not a measured model pass-rate improvement.

### Actual-candidate semantic review

After public evaluation, `candidate_review.py` reviews actual RTL for both direct
and planned paths when no public behavior pass exists and structural preflight
passed. Give public text and actual candidate, omitting the old plan to avoid
anchoring. Share at most 180 seconds and half the remaining deadline across review,
coverage and confirmation. Require complete JSON, a public quote, actual assignment
RHS, destination, model-derived required expression and distinguishing numeric witness.
Check both actual and required arithmetic; this is still not semantic proof.
For outputs with literal numeric bit examples, `index_relations.py` additionally
checks a model-authored indexed relation against the complete quoted example
sentences. Require the same relation at the public example and criticized
destination; check literal source-index dependencies and bounded numeric probes.
Share relations per output, not per task or English direction keyword. Individual
bit and whole-vector assignments use the same evidence check. Missing, contradictory
or unsupported relations cannot initiate repair. This is limited to unambiguous
single-destination numeric sentences and bounded unsigned expressions, not arbitrary
prose/temporal proof; model-declared unspecified exceptions remain fallible.
Independent confirmation must also satisfy this check and agree on additional
distinguishing probes, not just the original all-zero/all-one witness. Preserve
the relation and example checks in review evidence. No DUT is generated here.
For supported continuous assignments, independently derive each selected destination's
relation from public text without showing RTL or old answers. Search bounded small-input
or walking-bit probes mechanically, including constant assignments. Unsupported,
procedural, duplicated-driver or unspecified relations abstain; sampling is bounded
and not exhaustive equivalence. Any differing witness must receive independent
public-only confirmation before it can initiate repair. No numerical disagreement
alone authorizes a private answer or a pass. Label confirmed model objections separately from
executed `SELFTEST_FAIL` evidence and retain requests/responses/results. They
never establish a pass, generate DUT code or override an executed public pass.
Unconfirmed test-oracle reviews remain test-owned failures. Baseline and private
grading do not use this review. Temporal/control-only objections unsupported by
the arithmetic validator are an explicit coverage limitation, not correctness.

Agent preflight diagnoses a nested branch-local variable assigned with <= and
then consumed before NBA commit. Limit this check to that declaration scope;
do not reject module-level/outer-block pipeline registers or globally rewrite
nonblocking assignments. Matching knowledge describes same-cycle computation
versus real storage, without specifying a task's update equation.
After a Qwen self-test verdict timeout or rejection, the second public-only
review requests direct complete JSON rather than another open-ended reasoning
pass. Verdict validity and concrete oracle checks remain mandatory; retrying
with thinking disabled does not make an advisory test authoritative.

## Evaluator watchdog accommodation

`testbench_timing.py` may extend a literal watchdog in the staged scoring copy
only when a bounded sequential stimulus and a unique constant-period clock
prove that normal completion cannot precede that watchdog. Unsupported timing,
mixed units, conditional completion and multiple clocks abstain. Preserve the
original dataset, candidate, stimuli, comparisons and timeout rejection.
Record original/staged hashes, old/new delay and duration bounds in
`testbench_compatibility.json`; label the result watchdog-adjusted local
verification, not an untouched official run. Do not send private evaluator
data into the Agent or change RTL to repair an evaluator scheduling defect.
Keep historical scores unchanged and recheck an existing final candidate in
a new evidence directory before claiming simulation/synthesis passed.

Original project adaptation inspired by AMD ROSS's separation of applicability,
preflight, verdict and evidence, not a vendored copy of its skill:
https://github.com/Xilinx/ross-ai-assistant/tree/main/skills/vivado-simulate-rtl
