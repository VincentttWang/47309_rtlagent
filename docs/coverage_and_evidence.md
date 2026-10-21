# Coverage and candidate evidence (2026-10-14)

## 2026-10-19: planning exits, typed predicates and native feedback

### Reading output allowance

The reading stage now has an independent `reading_max_tokens` configuration,
default 4096 rather than the old hard-coded 2048 shared with route/output fields.
The first reading and any existing format-recovery call use this same allowance;
their existing shared time budget and uniform reasoning policy are unchanged.
Official/bench entry uses `READING_MAX_TOKENS`; development CLI exposes
`--reading-max-tokens`. The applied value is recorded in `reading.json` and
Agent `run_manifest.json`. Baseline constants and scripts are unchanged. A larger
ceiling does not force a full-length answer or guarantee that all large relations
fit; optional truncation remains explicitly unverified, not reconstructed.

### State relation bridge: reading is connected to execution

This is a local implementation, not an uploaded/cloud L3 result. The existing
reading response may now carry `kind=state_machine`: named states, public input
conditions, transitions, Moore/Mealy output values, public next-state bindings
and (for stored state) a public reset state. These are behavior relations, not
model-written testcases or executable expressions. No additional extraction
request, larger token budget or new timeout was introduced. Large optional
relations may not fit the existing reading response; unavailable/truncated data
remains explicitly unverified rather than consuming recovery calls.

`state_relations.py` supplies a shared finite transition interpreter. Existing
literal external-state tables/graphs are adapted to it; their compact, exhaustive
SV renderer is retained to avoid replacing existing coverage with bounded model
histories. Model relations use the same state/input-to-next-state/output semantics
and the existing framework scenario renderer. External state is explicitly driven
as a public input; stored state is reached by public reset and reachable input
histories, never by forcing or reading DUT registers. An optional external-state
role prevents a weak FSM classification hint from requiring a nonexistent clock;
it grants no oracle authority and permits settled public-input observations only.

Structural validation binds roles and values to actual ports/ranges, rejects
overlapping guards/ambiguous output ownership/duplicate encodings and records
missing transitions. Missing behavior is never filled with a hold/default. Guard
maps are conjunctions of partial input assignments (omitted inputs are don't-care,
NOT priority). Next-state bit bindings respect declared ascending/nonzero indices.
The older Moore-table adapter can infer uniquely bound state/next-state vector
ports from complete public encodings instead of requiring fixed port names.

Model extraction is always advisory. A real simulated mismatch enters the existing
two-answer independent counterexample review, with no RTL or accepted plan given
to the reviewers. Agreement is fallible and authorizes only the executed point;
the existing controller/witness bank must replay it before a repair can replace
the incumbent. An incorrect/unknown test expectation does not authorize RTL edits.
A model-suite pass is not promoted to whole-machine correctness. If a trusted
literal suite already applies, it is retained; model relation histories are recorded
as deferred, with direct interpretation conflicts reported by public encodings and
observations rather than state label spelling. Mixed-authority suite execution is
still not implemented; it is not claimed as covered by this bridge.

Initial scope is finite combinational external-state logic and reset-established,
single-clock Moore/Mealy histories. Model relations are bounded to 2..16 states,
at most 4 data-input bits and 128 transition clauses; the existing literal adapter
retains its larger limits. Histories use the existing 3-trace/24-step ceiling and
report missing/unexercised cases. Multi-clock FSMs, unspecified initialization,
arithmetic/symbolic guard expressions, arbitrary images and minimal-state/resource
requirements are NOT established by this implementation. No claim of arbitrary
prose extraction accuracy or guaranteed live-model repair is made.

Verification for this bridge: 683 ordinary regression tests passed. Thirteen
selected actual LOCAL AMD cases passed across model-state observations, repair
retention, wrong-oracle containment, clockless external state, renamed literal
Moore logic, existing graph/numeric tables and sequential Moore shortcuts.
Counterexample reviewer responses in the closed-loop tests are controlled fixtures
processed by the real validator/controller, not live-model semantic-accuracy
measurements. Baseline source/script hashes are unchanged. Packaging includes
`agent/fpga_agent/state_relations.py`; no new runtime dependency is needed.

### Follow-up review: output authority, full histories and safe composition

The follow-up is local only; no cloud upload, restart or new scored result.

- Temporal parameters can explicitly carry `output_active_value`. Program-built
  expectations honor active-low as well as active-high outputs. Literal repair
  eligibility requires a recognized complete output clause and its opposite idle
  value; unexplained extra output mentions, contradictory annotations and
  unsupported qualifications remain advisory. A window output condition must
  bind to the same sampled-input/count relation. Model-supplied polarity never
  grants authority. This is bounded clause parsing, not arbitrary-prose proof.
- Sequence histories retain the entire repeated and near-match words instead
  of truncating them to eight bits. All sampling edges remain; pre-edge checks
  are concentrated at match boundaries and the final input. Exhaustive developer
  regression over 1,016 pattern/overlap configurations (binary words of lengths
  2..8) confirms two match opportunities and compliance with the existing
  24-step schema. This enumerates generator configurations, not all DUT traces.
- A trusted temporal history can compose with existing trusted checks in one
  simulation, with per-component complete public point records. An advisory
  history or unconfirmed matrix is explicitly deferred when mixing it would
  contaminate the trusted suite's single authority flag; the trusted components
  are preserved. Deferred scenarios/evidence remain recorded, not called passed.
  Executing mixed-authority components with independent verdicts is still a
  future capability, not silently claimed by this adapter.
- The existing compositor now chooses collision-free completion ports and wraps
  its success replacement in a statement block. This preserves conditional
  failure branches instead of accidentally parking them, and avoids collisions
  with the scenario renderer's local `completed` vector.

No inference calls or wall-clock ceilings were added. Full histories and mixed
trusted components increase bounded simulator work; live end-to-end latency and
scored efficacy still require a deployed run. The broad remaining limits below
(unsupported temporal semantics, no minimum-state proof, advisory bindings and
no live-model repair guarantee) still apply.

### Relation extraction entry and the matrix/Mealy/window gaps

This supersedes the earlier remaining-gap notes for 116/129/133 below. It is a
LOCAL implementation/verification update, not a new cloud score or official L3
claim. No source was uploaded and no cloud service or test was changed.

Extraction and execution are now separate for three bounded relation kinds:
`index_binding`, `sequence_match`, `window_count`. They share a single optional
typed representation (`signals`, `parameters`, `quotes`) rather than introducing
task-specific aliases or requesting expected-value lists. Literal public facts
and model reading proposals use the same executor but different authority.

- The existing reading call may provide ONE concise optional relation after
  completing its normal route/output evidence. Request count, reasoning policy
  and wall-clock budgets are unchanged; the output allowance is now independently
  configurable (default 4096, as described above). Invalid optional rows
  do not trigger a reading retry. If only the last optional relation is truncated,
  a fully decoded/validated core is retained; no missing routing fields or partial
  proposals are reconstructed. Broken required data keeps the old recovery path.
- Optional relations are stored separately with the exact prompt hash. Only the
  current selected reading is consumed. Stale/malformed optional artifacts cannot
  abort RTL generation. Relation parameters are NOT fed back into planning/RTL
  context as a new oracle. Every role is bound to a declared public port; event
  edge/reset facts still come from the established public contract.
- A complete literal relation takes precedence over a conflicting model proposal.
  Competing model interpretations remain unverified rather than choosing the
  newest. Model-only extraction always remains advisory: valid types and exact
  source excerpts establish provenance, not truth or permission to rewrite RTL.
  There is no renewed free-form model test-generator path.

**Variable binding / 116:** explicit packed ranges cannot be overridden. A
reader-proposed label map must cover the referenced labels and be a full input
bijection, but still has no semantic authority. An unconfirmed matrix is now
rendered as a framework-bound public-input history, not an isolated advisory SV
program. Existing independent failed-point adjudication can therefore retain the
confirmed point, replay the same history on a repair and compare progress. It
does not promote every cell or the global mapping to a trusted oracle. A passing
unconfirmed matrix remains advisory/unverified. Larger diagnostic maps are
bounded to the existing history budget and report omitted cases.

**Mealy/sequence visibility / 129:** a program-generated bounded matcher checks
settled inputs BEFORE the sampling edge and the result AFTER it, distinguishing
Mealy current-input dependence from Moore/registered output. Prefix fallback
supports overlap; non-overlap and contradictory overlap statements are distinct.
Patterns/ports/timing are parameters, not fixed to 101/x/z. State is established
by public reset and a bounded flushing input history, not private state writes
or assumed power-up values. Checks are bounded, not a minimal-state proof.

**Repeating windows / 133:** a separate parameterized window relation specifies
the one-time start, number of subsequent sample edges, exact count/value and
repeating non-overlapping groups. The entry edge is not counted as sample one.
Checks include exact/near counts, sample placement, ignored start changes after
launch, output at the completed-window boundary and unchanged output before the
next sampling edge. Parameters cover lengths 2..8 and counts 0..length; they are
not tied to three cycles/two highs or any signal names. Unsupported sliding
windows, extra latency and unresolved event contracts are not inferred.

The existing scenario renderer owns scheduling; these algorithms supply only
bounded public inputs and expectations. Trusted literal histories now produce
complete candidate/test-bound point IDs through the existing evidence mechanism.
Missing/duplicate point records cannot establish complete trusted-suite progress. Model-only
histories stay advisory and use the already existing failed-witness review path,
only when a real mismatch occurs. No new unconditional review layer is added.

Read-only historical RTL replay with actual LOCAL AMD tools:

| Saved candidate | New check result | Local execution time (s) |
| --- | --- | --- |
| baseline_low/116 | Passed under the unconfirmed binding, still advisory | 9.531 |
| run15/116 | Concrete failed points, still advisory until independently corroborated | 11.250 |
| baseline_low/129 | Passed | 8.140 |
| run13/129 | Passed | 8.172 |
| run15/129 | Failed before/after-edge observations | 8.484 |
| baseline_low/133 | Passed | 7.953 |
| run15/133 | Failed window/output timing observations | 7.937 |

These times exclude inference and final grading. The saved score was used only
as a post-hoc control label; no reference RTL or private test was read. A passing
baseline is not assumed to prove the entire specification.

Regression covers renamed signals, changed pattern/width/count, equivalent prose
through advisory reading, meaningful semantic changes, invalid/competing optional
relations, immutable declared ranges, truncated optional tails and stale packets.
Actual AMD tests execute phase-error mutations and replay repairs. The 116 repair
test exercises the real two-review validation protocol with controlled responses:
only one corroborated failed point is retained, the corrected candidate is
selected, and whole behavior remains unverified. This is not a live-model success
claim; same-configuration cloud testing is still required.

Literal parsers remain deliberately bounded. The advisory reading bridge broadens
how equivalent prose can reach an executor; it is not universal semantic parsing.
Its runtime hit rate, false interpretations, added prompt-token cost and live
corroboration/repair success still need measurement. Arbitrary multi-clock,
sliding-window and other compound protocol behaviors remain out of scope.

### Run15 evidence audit and scoped public-behavior checks

Run15 completed all 16 selected tasks: L3=4, L1=12, L0/L2=0. This is a
regression subset, not a new 145-task score. Against run13, 068/101/129 changed
from L3 to L1; all other selected levels were unchanged. Run15's manifest
recorded the 900-second limit and low effort. Its deployed source did not yet
contain the local model-self-test default-off policy or the matrix care-mask
extension. Do not attribute its score to undeployed local changes.

Evidence root (after the user's directory rename):
`/workspace/WYH_FPGA_SocChina/gptoss_20261016_164859_a8636bbc/runs/run15`.
Grades are in `grading/results/agent.<task>.s0.json`; per-task solve times are
in `solve_return.json`. Diagnostic paths below are relative to each task's
`diagnostics/` folder. Reference RTL and private tests were not used.

| Observed case | Existing recorded break | Implemented scope, not a whole-spec proof |
| --- | --- | --- |
| 063 | `public_self_test/coverage_inventory.json`: no selected check; `controller/rounds/round_00/candidate_semantic_review/response.json`: accepted/no issues. Initial=final RTL. | Serial bit-order loading followed by independent modular decrement and hold; never tests unspecified simultaneous controls. |
| 068 | Same empty inventory/accepted review; initial=final, enables omitted cascading lower-digit carry. | Packed decimal next-value recurrence from a known, legal observable state. No invented reset value or enable-output bit order. |
| 101 | Empty inventory, invalid generated scenario representation, accepted candidate review. Literal waveform samples were not executed. | Replay known combinational observations with exact named columns; unknown input rows omitted, unknown output bits unasserted, conflicting observations rejected. No inferred formula. |
| 134/135 | External current-state interfaces were treated as stateful; proposed scenarios had unsupported phase/clock/quote evidence and stayed unknown. | Explicit numeric tables / edge lists with public binary or one-hot encodings; partial next-state output binding supported. Unlisted illegal states remain unspecified. An unused clock input is checked at both levels. |
| 143 | Empty inventory and accepted review, despite explicit multihot semantics. | OR of all active public incoming edges and Moore annotations, not a priority choice. Check nonzero combinations only when public text permits multiple active states. |

These are four new builders in the EXISTING deterministic dispatcher, sharing
the existing AMD evaluator, retained point evidence, controller and repair path.
They add no model invocation, dependency, global timeout or parallel framework.
The public-state and waveform extractors record their source bindings in
`public_state_logic.json` / `public_observations.json`. The FSM extractor does
not invent private encodings or a reset state. The waveform builder only handles
explicit combinational samples; it does not claim general sequential waveform
inference. Binary-state ellipses require matching endpoints; named literal
encodings support arbitrary state labels. Unsupported forms abstain.

The state checker executes bounded SV loops over the literal table rather than
unrolling a large candidate-facing test. For the public 10-bit multihot example,
its source is a few KB rather than approximately 1.5 MB. This avoids creating a
new source/token-size problem while checking the same declared combinations.

The BCD transition property uses the prior observable legal packed value as its
operand, not as a trusted reset answer. A known-state counter that returns a
different next value fails; an unknown/nondecimal starting state does not yield
an invented reset counterexample or a passing certificate. Checks cover up to
10,001 cycles, not arbitrary long histories or every initial phase for larger
widths. A simulation that exits without a verdict is now `unavailable` and
behaviorally `unverified`, not a fabricated functional mismatch.

Actual local AMD replay of run15's already-generated wrong RTL:

| Task | Public check observations | Execution time (s, excludes inference/grading) |
| --- | --- | --- |
| 063 | 45 failed points; malformed insertion never establishes the loaded word | 7.828 |
| 068 | 900 failed recurrence points; first example 0090 -> expected 0091, actual 0191 | 8.031 |
| 101 | 2 failed public samples | 8.203 |
| 134 | 18 failed partial-next/output points | 7.735 |
| 135 | 2 failed points at public state F with either input | 8.453 |
| 143 | 3,072 failed next/output points | 9.329 |

Positive controls also passed local AMD execution: baseline_low/063 and
run13/068,101,091, with complete point records and zero mismatches (6.8..7.3 s).
Synthetic renamed/rewidthed regressions cover malformed/ambiguous public data,
unknown values, both clock edges and serial orders, binary and multihot state
bindings. A real controller test starts with a faulty serial candidate, invokes
a controlled repair fixture, reruns the identical suite and selects the repaired
candidate. This establishes the engineering path, NOT live-model repair quality
or future official L3 gains. Existing separate candidate review remains enabled
because the new checks are scoped, not whole-spec proofs.

Remaining run15 L1 gaps after this work: 116 (ordinal map still advisory),
129 (Mealy overlap/visibility), 133 (windowed timing), 136 (complete sequential
state graph without an established public reset contract), 137 (serial receive
history), 155 (compound FSM/counter behavior). None is claimed fixed here.
031 is official L3 but internally interface-unverified; do not silently rewrite
an ambiguous public API. Single samples do not isolate causes of instability.

The upload helper now targets the user's renamed `/workspace/WYH_FPGA_SocChina`
parent. Its existing resolved-target, active-job and checksum guards are retained.
No upload, service change or cloud task mutation was performed for this work.

### Model-generated self-tests disabled by default

Deterministic public test construction and its executed-counterexample repair
loop remain enabled. When no deterministic builder applies, initial generation
and controller recovery now record `deterministic_only`, `model_called=false`
and no RTL repair authority, without invoking scenario generation, blind oracle
review or legacy model-written testbench generation. Missing functional coverage
remains unverified, not a pass or an RTL defect.

Model self-testing remains an explicit experiment: `GenerationConfig` defaults
`model_self_test_enabled=false`; the development CLI has
`--enable-model-self-test`; the official task entry defaults
`AGENT_MODEL_SELF_TEST=0` (set 1 only for an intentional experiment). This does
not disable whole-candidate review or its targeted executable counterexamples,
nor does it change baseline, grading, sampling, task deadline or deterministic
oracle authority. The five previously identified deterministic functional
repair-to-L3 cases are observed cases, not a causal net gain of five passes.

### Public matrix care masks and axis bindings

The existing matrix parser now retains explicitly defined don't-care cells as
`None`, not zero. The existing test renderer checks only care cells. Point IDs
are dense among the checked cells and the completion count excludes ignored
cells; `public_matrix.json` records their actual input values and binding basis.
It does not emit DUT RTL or minimize a Boolean solution. Full row/column coverage,
unique labels and a unique table remain mandatory; malformed, duplicate and
all-don't-care matrices do not produce a passing checker.

Literal declared ranges, including ascending/nonzero ranges, are mapped in
declaration significance order, not automatically reindexed. A complete 1..N
axis on a width-only vector can produce an ordinal interpretation; that binding
is explicitly **unconfirmed**. Its test is advisory and cannot itself authorize
RTL repair or bypass candidate review. An explicitly bounded public vector is
never shifted to accommodate out-of-range labels. This distinction avoids
silently treating the label convention in a public diagram as a quoted API fact.

Regression includes the previously unsupported public four-variable don't-care
table, renamed ports, widths 2..8, reordered axes, ascending/nonzero declarations,
invalid/ambiguous labels and no-model deterministic selection. Actual AMD tests
must demonstrate both allowed assignments to ignored cells pass, a care-cell
error fails, and an ordinal interpretation does not acquire repair authority.

### Self-test scheduling correction

Unresolved candidate-specific public interface conflicts now suppress test
construction before inference, including controller recovery. Structural AMD
checking and candidate retention remain enabled; no interface repair or pass is
inferred. Scenario mode no longer silently falls through to the legacy raw-SV
generator when its interface/clock contract is unsupported. Explicit legacy
mode remains separate. Unsupported representation is not an RTL failure.

The first RTL code-generation call with public self-testing enabled now has a
180-second ceiling instead of 120. Its effective timeout remains bounded by
the client timeout and 55% of the remaining task time, leaving the rest for
verification/repair. Fallback generation scheduling, retry count, output-token
limit, sampling settings, baseline and the global task deadline are unchanged.

The former shared 90-second pool and repeated `remaining * 0.55` generation
slices are replaced. Initial and recovery tests share an allowance capped by
the configured self-test limit, 20% of the total task budget and the actual
remaining deadline after an execution/repair reserve (60..180 seconds). A
900-second task can allocate at most 180 seconds, not 180 seconds per retry.
No baseline, global deadline, model effort or independent-oracle policy changes.

Each scenario generation reserves 30 seconds for independent expectations (45
for a stage of at least 120 seconds), plus both possible 10-second syntax checks.
Generation can use up to 90 seconds; if less than about 30 seconds is available
after these reserves, it abstains without inference. A completed generation
does not automatically receive a second slot. Only the existing representation
repair/rebuild can use that slot, under the same deadline. Deterministic public
tests still run without a model and remain available at smaller allocations.
After a generation/review timeout the shared pool stops repeating the entire
same model-test protocol with a smaller remainder; deterministic tests and the
existing separate executable-witness path remain available. This retry decision
does not authorize an RTL rewrite or mark the candidate incorrect.

Scenario artifacts now preserve each call's requested and actual duration,
phase, usage, finish reason, effective request policy and partial text/reasoning
on a streaming timeout. Partial responses are never accepted as verified tests.
This establishes scheduling behavior, not a claim that the model will finish
within the new ceilings or correctly interpret a Karnaugh map.

- Failed planning no longer requires an all-format-only failure history to
  permit a fresh public-spec RTL candidate. The terminal checklist/review calls
  were removed from the live solve, not stacked with another fallback. At least
  60 seconds must remain for this path; the global deadline and verification
  policy are unchanged. Rejected plans, IR, corrections and expected values are
  withheld from the fresh generation. Rejection metadata remains in artifacts.
- Router-generated `public_interface_unverified` state is propagated even when
  the optional model conflict rows are absent. It cannot waive an established
  output contract, missing ports or widths. Only actual direction disagreements
  become unresolved specification evidence; no API correction is authorized.
  Initial checks and repair preflight use the same context as evaluation.
- JSON planning is retained. A bounded typed `guard` predicate can describe
  both output and transition conditions, with declared public-derived internal
  storage symbols. This is not arbitrary executable SV. Legacy event/state rows
  remain readable; duplicate competing representations are rejected. Unknown
  operations and explicitly unstructured public clauses are marked partial,
  not semantically disproven. Type acceptance does not prove behavior or force
  candidate RTL to use the planner's internal register names.
- Pyslang diagnostics carry location, native severity and bounded message text
  into static artifacts, existing candidate review and existing repair context.
  Native errors are still confirmed by AMD compile/elaboration; legal X-valued
  out-of-range reads and other warnings alone never authorize RTL rewriting.
  Wording-based unused-input and identity-mapping heuristics are advisory too.
- When executable witnesses are available, the existing whole-candidate call
  uses one executable-history protocol instead of requesting a global replacement
  formula plus a temporal history. Literal table headers/rows are admissible
  public excerpts. Unknown results do not stack another relation-derivation
  call. Existing execution, immutable histories, blind failure adjudication and
  equal-evidence incumbent preservation remain in force. Invalid witnesses
  still cannot cause speculative RTL edits.
- These changes add no model, dependency, mandatory model call or timeout.
  Baseline sources and official scoring are unchanged. Local mocked protocol
  tests and actual AMD tests establish engineering behavior only, not live LLM
  compliance, benchmark improvement, whole-spec coverage or pass@1 gains.

Remaining boundary: specialized public parsers are still conservative and some
old schemas remain readable. This change does not claim every wording trigger
has been replaced or every temporal relationship can be structured. Measure
actual emitted/executed witness coverage, empty outputs and weighted score on
the regression union and stable controls before promoting a new cloud version.

## 2026-10-18: scoped verification loop and native frontend (supersedes acceptance details below)

### Context and assertion-retention correction

- Native assignment grounding now supplies the original elaborated top-level
  integral parameters / enum constants, including their width and signedness.
  Public operands cannot override constants. Guarded witnesses must exercise
  the quoted branch. Scoped declarations / truncated driver inventories abstain
  rather than flattening shadowed names into an apparently valid counterexample.
- Independent confirmation asks for one public observable value at the stated
  phase, not a second complete equation. A unique direct output alias can expose
  old state; hidden state and unsupported events remain unknown. Numeric agreement
  applies to that point only, not to all inputs or the whole state machine.
- Partial scenario confirmation preserves the original `scenarios.json` and
  every drive, edge and cycle count. The separate executable subset omits only
  unconfirmed assertions. `assertion_retention.json` saves their original values
  and public quotes as `pending_confirmation`, not verified / not repair authority.
  Coverage counts refer to the executed subset. No automatic later retry or
  whole-spec completeness is promised by this retention record.
- The existing candidate-review response may supply one short scenario for
  uncovered behavior, including when an existing usable test is partial.
  It reuses the current driver, AMD execution and failed
  witness confirmation, not another full-review or test-generation model call.
  A grounded point with no old-state assumptions can be rendered directly from
  its public inputs. This takes the executable-failure route INSTEAD of formula
  confirmation, not in addition to it. Repairs replay the exact same history so
  the selector can distinguish actual progress from another unsupported candidate.
  Candidate-visible expectations are advisory. Explicit initialization can be
  sampled before the first edge; an observed X does not invalidate a known public
  expected value. Assumed initialization still cannot authorize repair.
- Optional reading evidence records unresolved public interface/behavior conflicts.
  Such a conflict is not permission to rewrite the API or delete functionality.
  Preserve the candidate and report the conflict as unverified; no oracle derived
  from that ambiguous interface is promoted to authority.

These corrections preserve the main path, 900-second budget, uniform reasoning
policy and baseline files. No new dependency or Hypothesis runtime is introduced.
They do not guarantee that the model proposes a useful scenario or that a local
point establishes reachability, all reset histories or transaction completeness.
The sticky-event test's established-history pass does not prove first-post-reset
history semantics. Unsupported cases remain explicit gaps, not guessed answers.

Regression tests use renamed synthetic public contracts, changed widths/constants,
inactive guards, shadowed declarations, partial/duplicated/null confirmations,
preserved histories, bad-oracle isolation and public specification conflicts.
Real AMD integration exercises initialization failure, independently corroborated
repair and replay without promoting a partial test to whole-spec verification.
Extra witness execution can add EDA time alongside an existing partial test and
consumes the existing solve budget; no measured cloud speed/score improvement is claimed.
Replacing one formula confirmation with the existing two failed-witness reviews
can also add one model call on that branch. It is a bounded correctness tradeoff,
not a promise of lower per-question latency. Existing usable suites are retained;
once the supplementary slot is occupied, further critiques keep the original
confirmation route instead of depending on another unexecuted proposal.

### Additive histories and comparable replay

- The controller retains at most ONE extra immutable framework scenario alongside
  the primary suite. The original suite, its authority and its artifacts are not
  overwritten or promoted by the supplement. Byte-identical primary proposals
  are not executed twice; arbitrary/unbound proposed programs are rejected before
  execution. Sidecar/driver binding is checked and the retained history is frozen.
- The existing review receives available primary input histories / observation
  positions WITHOUT their expected values, or deterministic check inventory.
  A temporal objection should include public reset/load/initialization setup,
  followed by the complete input history, not fabricated internal state. A valid
  history takes the executed-failure path instead of formula/relation recovery.
  There is no additional full-review or test-generator call for this supplement.
- Framework scenarios execute their entire fixed history after a mismatch and
  record every assertion. The driver emits PASS only if every executed assertion
  passed. Recording more failures does NOT make their expectations trusted: only
  independently corroborated failing points become repair/comparison constraints.
- Repairs run both the original suite and the same supplement. Retained failures
  can be replayed without another model adjudication. If a history is discovered
  later, the incumbent is evaluated on it too. Exact DUT/test byte hashes cache
  these results; backfilling one suite never erases other suites' known checks.
  Unknown/timed-out replay cannot erase a retained failure or justify replacement.
- Repeated constant-input setup uses bounded loops: at most 1024 cycles per step
  and 4096 total sampling edges, with exact boundary observations kept separate.
  This permits thousand-cycle setup without enumerating a thousand JSON rows.
  It does not increase model tokens, model timeout or the solve deadline.
  A repeated step checks only its LAST edge, not all intermediate states.
- Supplementary EDA execution is capped at min(90 seconds, remaining budget/3)
  per uncached candidate; below 30 seconds remaining it is explicitly skipped.
  This adds work when a genuine coverage gap is proposed. It is not a speedup
  claim. The global 900-second budget, uniform reasoning policy and baseline stay
  unchanged. Candidate-visible wrong/disputed tests do not authorize RTL rewriting.

Regression covers renamed/rewidthed serial histories, hold/output timing, counter
boundaries, late incumbent replay, repeated known failures, exhausted budget and
bad-oracle isolation. Real local AMD tests compile and execute faulty and repaired
designs on the same histories; model responses are controlled fixtures, not a live
LLM accuracy test. A model can still omit a necessary history or derive a wrong
expectation; unsupported multiple clocks / missing public state-establishment
remain unknown. Same-configuration cloud runs are still required for score claims.

- Model test success is `advisory_checks_passed`, not `public_self_test_passed`.
  It gets one independent candidate review, not repeated test recertification.
  Unknown verification preserves the candidate; it is neither L0 nor proof of L3.
- Trusted tests report checked cases, never whole-spec proof. Non-exhaustive
  trusted tests no longer automatically suppress independent candidate review.
  The complete labelled public binary matrix records every input point even on
  failure. IDs include exact test bytes, and execution binds candidate bytes.
  Incomplete/duplicate/timed-out records cannot establish comparative progress.
- Known point regressions block replacement even when aggregate mismatch count
  decreases. A different suite passing cannot erase unresolved retained points.
  The final verdict belongs to the selected/delivered candidate, not to any
  discarded attempt that happened to pass a different suite.
- Framework-generated scenarios emit per-assertion observations. Only the
  independently corroborated executed failing point is retained as a repair
  constraint. Replayed success on that same fixed history can establish local
  progress; the rest of the model oracle stays advisory. Arbitrary model-written
  test code cannot forge this authority: framework source is regenerated and
  compared before interpreting point records.
- Whole-candidate review includes existing guarded-update observations and public
  coverage cues. The mandatory early sampled review and repeat full critique
  are removed. Unknown gets at most one supported relation-recovery path;
  concrete objections retain independent confirmation. Per-run exact-source and
  plan keys reuse only that run's fixed task/model/settings/cues. No persistent
  cross-task verdict cache is introduced.
- Trace-level explicit public quotes can be shared by steps; numeric values,
  timing, history and expected behavior are not inferred by normalization.

### pyslang boundary and deployment

`rtl_frontend.py` uses pinned pyslang 12.0.0 / nanobind-backend 1.0.0 (Python 3.11+).
Typed facts
replace the supported candidate/header/assignment parsing and width extraction;
SV constant evaluation includes the assignment destination width, not Python
integer semantics. It does not execute a DUT or derive a correct public answer.
Signed or noncanonical indices are not fed into the old unsigned expression
interpreter. Unsupported types, missing/incompatible dependency and incomplete
syntax are explicit unknown/fallback states, not rejection or guessed scalars.
Existing higher-level behavior checks have NOT all become AST-based.

Framework driver syntax is checked against an interface-only stub by pyslang;
unsupported/error cases fall back to the existing AMD compile check. Actual DUT
compile/elaboration/simulation and final official AMD grading are unchanged.
The parser cache holds plain immutable copies, has a bounded size, and is local
to the solve process. Includes are disabled and native elaboration is bounded.

Docker installs `agent/frontend-requirements.txt` at build time. For source-only
cloud deployments, prepare target-specific wheels in advance, then explicitly
run `bash serve/install_frontend.sh /absolute/wheelhouse` while no solve is active.
The installer uses `--no-index`; no entrypoint downloads or installs anything.
Source upload alone does not enable this dependency. `run_provenance.json`
records the installed version and dependency-file hashes; static evidence records
which backend actually ran. A missing frontend keeps AMD checks available, but
must not be reported as a successful pyslang deployment.

Local tests cover renamed interfaces, parameter/range fidelity, context-sized
arithmetic, malformed/stale/partial evidence, bad-oracle isolation, no-regression
selection, review call counts and real AMD simulation of complete public vectors.
They do not establish a score gain or quantify end-to-end LLM wall-clock savings.
Fewer independent critique attempts can miss a defect an extra sampled audit
previously happened to find. Broader typed syntax support can expose new native /
AMD compatibility differences. Monotonic selection can keep a still-wrong
incumbent when a proposed repair improves many points but regresses a known one.
These are explicit regression risks, not reasons to claim universal coverage or
silently weaken the evidence rules. Measure them with same-config paired runs.
The target Linux image still needs offline integration and same-config paired
benchmark runs, including previously correct cases, before performance claims.

## Unchanged main path

Public reading -> direct RTL / general planning / state card -> RTL -> public
verification -> bounded repair. Private grading remains downstream, never repair
input. The original baseline entry and generation script are unchanged.

## Coverage, not another task classifier

The existing hybrid reading call can supply up to eight public requirements with
exact specification quotes, observable output names and timing hints. Unsupported
rows are rejected without disabling an otherwise valid route. Shared outputs can
suggest interactions, but cannot establish priority or expected values. This adds
no separate model call. Script-only reading remains available.

`initial_generation/reading_coverage.json` records these provisional hints. They
are forwarded to existing verification/review contexts, not treated as accepted
answers. Existing state-card `behavior_coverage.json` is a different artifact.

Deterministic public-test selection now checks all existing builders instead of
stopping at the first match. Existing applicability gates remain. Multiple
applicable tests use isolated DUT instances and a coordinator: global success
requires every component to finish successfully. One applicable test is unchanged.
`coverage_inventory.json` records selection and unsupported checks. No match still
uses the existing model-generated test path.

This does NOT make the old parsers universally applicable or prove full-spec
coverage. Capabilities are descriptive metadata, not semantic proof. Additional
LLM tests are not automatically appended to every deterministic suite. The prior
public-test acceptance policy is deliberately unchanged in this iteration.

## Index fidelity

Public explicit packed bounds and signedness are preserved. Equal bit counts do
not justify reindexing ascending or nonzero-based ports. Cleanup no longer rewrites
port ranges. Unresolved parameter widths are recorded as unknown. Built-in tests
requiring conventional unsigned indexing decline unsupported interfaces and leave
them to the normal fallback, rather than guessing a scalar or canonical range.

## Candidate comparisons

The repair working candidate and retained incumbent have separate roles. An
incomparable candidate can continue repair without silently replacing the incumbent.

- Diagnostic counts are not a correctness score.
- Functional mismatch counts are compared only with the same verification key and
  the same nonzero sample count. The key covers test bytes, task, tool/settings,
  accepted plan and semantic context. Missing/different evidence is incomparable.
- A smaller count is a search heuristic within that suite, not proof that every
  previously passing case remains correct. No monotonic-correctness claim is made.
- Repeating a count alone no longer means repeating a concrete failure. Plateau
  escalation requires repeated public failure signatures under comparable evidence.
- A candidate completing public verification can supersede an unverified one even
  after test recovery changes the key. Public success is still not private success.

## Reproducibility

`run_provenance.json` records effective generation/controller settings, tool
metadata, public prompt hash, knowledge hash, runtime file hashes (including
uncommitted changes), and Git commit when available. Trace request/response events
record effective model-call settings and content hashes without authentication
headers. Weight revision and server version remain explicitly unverified rather
than guessed from a model name. This is not a capture of GPU memory or server state.

`model/runtime_profiles.json` separates unchanged AWQ development budgets
(six rounds, 3600 seconds, 8192 output tokens) from the official entry's historical
defaults (four rounds, 360 seconds, 4096 tokens). Environment overrides still apply;
the profiles are NOT claimed performance-equivalent. The offline launcher now
targets AWQ and requires local weights plus an explicit GPU memory utilization.

## Verification boundary

Offline regression on 2026-10-14: 548 tests and 180 subtests passed. The updated
interface skill passed frontmatter/schema validation via skill-creator tooling;
this checks document format, not behavioral correctness.

Offline Python tests check routing, interface preservation, candidate comparisons,
composed-test structure, export and configuration. They do not prove that composed
tests simulate correctly in Vivado, that the new launcher runs on the competition
image, that GPU use is below 32 GB, or that L3 rate is unchanged. Those require the
postponed same-model/same-settings live regression. Do not overwrite historical
results or label them as results of this version.

## 2026-10-19: relation entry, mapping audit and bounded witness recovery

### Follow-up implementation contract (run17 findings)

Before edits, the follow-up is scoped as follows. Framework-bound histories will
replace copied test snippets ONLY when sidecar, exact rendered test and executed
log agree. Reviewers derive expected behavior blindly; wrong expectations and
sampling remain negative controls. Non-framework tests retain the strict legacy
protocol. Public state graphs will independently constrain planner transitions
and output sets; unknown resets/encodings must not be invented. Counter checks
require established event/reset/range facts; auxiliary decimal enables will first
be checked by permutation-invariant carry cardinality, without assuming missing
bit numbering. Existing relation/interpreter and candidate selection remain.
Literal and model-proposed mappings stay separate; sharing an interpretation does
not validate it. Reading experiments must use actual responses, not prefilled
relations, and do not create unconditional production calls. Validation includes
wrong RTL, wrong oracle/history, renamed interfaces and unchanged good candidates.
Only this user's current run17 generation/grading process tree may be stopped;
the inference backend and captain jobs must remain untouched. No automatic upload.

This increment reuses the existing reading call, public-test builders, state
interpreter and candidate ledger. It adds no package dependency, unconditional
model call, synthesis stage, deadline increase or task-number rule. Baseline
sources and the uniform reasoning setting are unchanged.

- Before reading, the same built-in builders report applicability and identified
  output comparisons. This is a bounded program inventory, not a semantic router
  or proof of complete coverage. Generating this inventory runs no EDA.
- The reading prompt no longer both forbids state transitions and requests them.
  It asks for a grounded extraction assessment in the same response: extracted,
  no supported relation, uncertain, or not representable. Missing assessments,
  missing evidence and typed-relation rejection reasons are recorded separately
  in `reading_relation_entry.json`; they cannot invalidate core routing or grant
  an RTL-repair permission. Older reading responses remain compatible.
- State relations may omit the data-input list, which is inferred only from the
  declared interface and explicitly chosen roles. Supplied contradictory lists
  still fail. Partial observable output maps retain only known values, using the
  same existing interpreter/driver; unknown outputs and missing transitions are
  not filled. These relations remain advisory and need executed witness review.
- Literal binary matrices record row/column bit bindings, declaration-order bit
  packing, every cell's input assignment, value and care mask. Explicit index
  mappings remain authoritative; ordinal or model-suggested mappings do not.
  Reused evidence dictionaries are cleared on parse failure. Unconfirmed mapping
  obligations are supplied to the existing independent witness reviewers rather
  than silently treating a driver convention as public fact. This does NOT claim
  the ambiguous width-only/one-based-label case has been solved.
- `coverage_inventory.json` describes output/bit comparisons and absent output
  comparisons separately from conditional/timing completeness. Dynamic bit
  selection is not expanded into a full-vector coverage claim. Evaluation copies
  this inventory and records suite execution status without upgrading whole-spec
  coverage. This is driver-comparison inventory, not semantic assertion analysis.
- Failed-witness review has one controller-local ledger, shared by primary,
  recovered and supplementary tests. Identity includes public prompt, DUT/test
  bytes, claimed test digest, observed diagnostics and mapping context. A transient
  timeout/connection failure may retry once, within the original allowance (at
  most 60 seconds total). Recovery does not reset that allowance. Non-transient
  unknown/disagreement and resolved verdicts are reused, not voted on repeatedly.
  Changed candidate/evidence gets a new identity. Each decision is saved in
  `managed_result.json`; an unknown review never authorizes an RTL change.

Limits: the prompt change is not evidence that a real model now extracts every
supported relation. Unsupported protocols/data paths and ungrounded mappings
remain explicit gaps. Advisory suites still cannot contaminate trusted suites;
deferred checks are not reported as executed. Live same-configuration testing is
needed for L3 rate, regression and model latency claims.

Validation: 746 ordinary offline tests passed, 59 opt-in tests skipped. A separate
opt-in local AMD Vivado run passed all 15 selected binary-matrix/state-relation
integration tests (correct/wrong DUTs, don't-care choices and index fidelity).
These include controlled model responses, not live model quality measurements. Existing
run16 candidate records for five repaired L3 cases were replayed through the local
candidate selector; all retained the historical best candidate, including rejection
of regressing waveform repairs. All 156 available public prompt files were replayed
through local builders/inventory without errors, without reading reference RTL or
private tests. These are extraction/selection checks, not a new 145-task score.

## Run17 follow-up: implemented changes and acceptance limits

This is a local source revision, not an uploaded release or a scored cloud run.
Baseline hashes remain unchanged. No new dependency, unconditional review call,
reasoning setting, synthesis stage, timeout increase or task-ID dispatch was added.

### Evidence closure

`executed_scenario_witness` binds one failure only when the rendered framework
test, sidecar, candidate/test identity, simulation point and diagnostic log agree.
The reviewer receives ordered stimuli, the sampling contract and one output
question, NOT RTL, previous test expectations or observed values. It returns its
independently derived value and public evidence, not copied code/diagnostics or
hashes. Two independent corroborating answers can authorize only that failed
point. The framework constructs the retained evidence record. Wrong expected
values yield test defects, unknown timing yields unknown, and changed/missing
execution cannot be reconstructed. Arbitrary non-framework tests retain the
strict legacy protocol; freeform model-self-test generation remains default off.

### Planning and implementation responsibility

Complete literal public state graphs independently constrain planner transition
targets and state-output sets. This check is currently scoped to a uniquely bound
scalar output and binary input with matching public state labels; unsupported
predicates, renamed semantic states and other graph forms are NOT claimed covered.
Complete stored-state graphs no longer need to exceed a prose-length threshold
to make semantic planning available. Externally supplied state does not select a
stored-state card just because the specification mentions flip-flops.

The same existing external-state parser supplies encoding/target-bit bindings to
initial generation and repair, including whether multi-hot combinations are
explicitly permitted. It supplies public constraints, not synthesized RTL. When
literal bindings establish scope, conflicting reader ownership interpretations
are rejected, and unconfirmed reader explanations cannot reframe generation.
This does not establish that the reading model understood every transition.

The saved run17/136 plan was replayed: its correct transitions plus output set
`[F]` are rejected with `public_graph_output_conflict`; correcting only the set
to `[E,F]` is accepted without altering transitions or inventing reset evidence.

### Counter and auxiliary-output checks

The shared relation/driver now supports an unsigned unit-step bounded wrapping
counter with explicit range, reset and optional enable/hold. The conservative
literal entry requires numeric range, matching declared period and established
event/reset facts. It declines missing wrap/reset, saturation, extra controls and
unsupported stride. Other prose can use the same typed relation but remains
advisory until its executed witness is corroborated. Sampling is performed by the
existing scenario scheduler; reset, hold and wrap are checked without forcing
private state. Long periods may omit wrap and remain explicitly bounded.

BCD checks now exercise enable cardinality before and after active edges, in
addition to digit recurrence. This catches a registered previous-cycle enable
without assuming an absent bit-to-digit ordering. A permuted enable vector passes
this property. Full enable bit ordering and an unspecified BCD reset value are
NOT thereby verified or guessed.

### Mappings and reading experiments

Confirmed literal matrix coordinates are recorded once and passed into initial
generation. Ordinal proposals do not expose guessed physical packing as an
accepted constraint. The width-only/one-based-label ambiguity in 116 remains
unresolved; no guarantee of its L3 result is made.

Reading receives only interface-compatible schema capabilities, not a keyword
family decision. It must still derive the relation from the public specification.
Six actual low-effort single-call A/B probes and one scope diagnostic are saved
under `runs/development/run17_followup_*probe.json`. They are not prefilled model
outputs. The paraphrased counter yielded a correctly typed 7..23 / reset-9 relation
in 23.4 s with the follow-up prompt; the old prompt hit its 60 s request limit.
The state-bit task still elicited incorrect current/next prose and no typed
relation, even with literal scope facts. The primitive combinational negative
control proposed an unsupported kind which was rejected, not accepted as an
oracle. These observations justify a bounded counter capability, NOT a general
state-relation extraction success or a model latency/accuracy claim. The first
remote probe wrapper errored after all six response records; this is recorded
in the artifact rather than treated as a successful production run.

Validation: 791 ordinary tests passed, 66 opt-in tests skipped. Nineteen actual
AMD tests passed across the new counter checks and existing behavior families;
one additional AMD controller test corroborated a framework-bound advisory reset
failure, selected the repaired candidate, and still refused to certify the entire
advisory suite. Controlled repair/reviewer fixtures validate engineering, not
live-model repair quality. Fresh same-configuration 32-task and full regression
are still required for claims of L3 gain or absence of regressions.

Run17 was stopped only after checking its exact bench PID/output path/cwd and
descendant identities. Eleven owned generation/grading processes received TERM;
no forced kill was needed. The inference health endpoint remained HTTP 200 and
existing artifacts were retained. No captain process or inference service was
stopped, and no upload was performed.

## Run18 follow-up: public facts, source evidence and repair recovery

The completed run18 has 114 L3, 30 L1 and one L0, no empty solutions, on the
same 145-task set. This implementation addresses the observed engineering
breaks; it does not claim that those historical scores have changed.

- Literal stored-state graph facts are retained independently of plan JSON.
  Initial generation, independent generation after rejected planning, existing
  candidate review and repair receive the same parsed public transitions and
  current-state output annotations. The parser and state interpreter are
  reused. A graph with explicit reset state, polarity and timing can use the
  existing sequential Moore driver. Missing reset facts do not acquire defaults.
  Thus the public facts of 136 survive a failed plan, but its omitted reset
  semantics still prevent claiming complete sequential verification.
- Framework-bound failed-point review accepts source excerpt identifiers.
  Exact excerpts are attached by the framework; models need not retype them.
  Legacy exact quotes still work. Invalid source references, unknown public
  premises and no observed difference have separate rejection diagnostics.
  IDs establish provenance, not truth: two independent value derivations are
  still required and authorize only that executed point. Runtime retry counts
  and deadline budgets are unchanged. The raw specification remains present;
  an initial experiment supplying only excerpt records made the live model
  misinterpret width/concatenation and was not retained.
- Sticky-event tests observe the first released edge using a non-event input,
  then immediately test a transition. There is no hidden priming clock between
  release sampling and the transition. At this stage the driver admitted both
  reset-cleared and continuously sampled history; the known reset-boundary
  observations below supersede that overly permissive assumption. It caught skipped first-sample updates
  without prescribing unspecified history behavior; it does not establish that
  all final-grader failures of 66 are resolved.
- Repairs receive up to two failed and two passed executed observations from
  their selected base candidate, including exact framework histories for bound
  scenarios or literal waveform values. The packet is capped at 6000 JSON
  characters and carries candidate/suite identities. Advisory or stale suites
  supply no such constraints. Existing whole-suite replay and witness regression
  protection still select the delivered candidate.
- Two invalid compiler edit representations use the final existing retry for
  complete-source recovery. This is only for compile/elaboration diagnostics,
  keeps the original source/diagnostic and shared deadline, skips replanning,
  rejects token-identical output, and recompiles an actual changed candidate.

Validation: 796 ordinary tests passed, 69 opt-in tests skipped in the local full
suite. An isolated in-memory cloud check ran eight unittest cases successfully,
including three real AMD integration cases: correct/incorrect graph outputs;
sticky falling/rising, positive/negative clock, two legitimate reset-history
policies and missed-first-sample mutants; and two no-op edits followed by source
recovery through the actual controller/compiler. These are engineering fixtures,
not a live-model end-to-end benchmark gain. The installed release and old run
artifacts were not overwritten by these checks.

Saved run18 records for 101 and 133 replay into concrete fail/pass packets.
A live low-effort probe of 118 with full public text and unchanged executed input
history yielded one validated test_defect (expected 64) and one unknown that
incorrectly treated an explicitly provided input value as missing. This removes
the quote-copying obstacle but does NOT demonstrate reliable two-review semantic
agreement. Changed-model/repeated-sampling effects must not be reported as a
proven fix. Fresh same-configuration regression is required before claiming
functional gains or absence of regressions.

## Run19 follow-up: literal behavior realization after confirmed failure

The run19 subset ended with 12 L3, three L1 and one L0. The remaining failures
were 57 (long/truncated model repairs), 66 (reset-boundary history hidden by the
driver), 133 (result retained through a later counting window), and 153 (late
local declaration; three model edit protocols made no substantive change).

The existing deterministic repair stage now has three finite public behavior
realizations. It runs only after an executable functional mismatch authorizes
RTL repair, with a complete, literal and uniquely bound public contract:

- A public binary matrix becomes a canonical lookup. Care entries are mandatory;
  explicitly marked don't-cares may be zero. Ordinal/unconfirmed coordinates,
  incomplete matrices and signed ports abstain. The existing matrix parser is
  reused; there is no minimizer or external answer source.
- An already established repeating-window relation becomes a start flag,
  bounded position/count and one-cycle result. Input roles, window size, target
  count, polarity and reset events come from the existing literal relation.
  Every non-result cycle returns the output to its stated idle value. This does
  not claim a proof of minimum FSM state count or area optimality.
- The per-bit sticky event parser is shared by the driver and implementation.
  Previous input is sampled each active edge; reset clears captured output.
  The driver now changes reset/data on the same inactive edge and checks the
  first released edge against the known last sampled input, without priming it
  away. This concerns observed input history across reset, not unspecified
  power-up state. Explicit extra history qualifications abstain.

Complete public realizations invalidate stale proposal equations/private names,
then re-enter normal interface checks, AMD execution and candidate selection.
They are not automatically passed or selected. The declared implementation is
derived only from public facts, never grader mismatch values or task IDs.

For diagnosed declaration-order failures, pyslang syntax positions can move
uninitialized scalar int/integer declarations to the declaration region of
their own block. UTF-8 byte offsets preserve non-ASCII comments. Initializers,
pre-declaration uses/shadowing and macros abstain. The transformed candidate must
still pass normal checking/compilation. No model call is added.

Validation includes synthetic names/widths, unconfirmed axes, initializers,
shadowing and Unicode positions. Actual AMD controller tests cover matrix
care cells, two capture directions, a declaration repair with no model repair
provider, and independent exhaustive window stimuli of sizes 2, 3 and 5 with
consecutive windows and changing start inputs. SSH's default /usr/bin/python3
lacks pyslang; the installed official-test environment is /opt/python/bin/python3
with pyslang 12. Tests and the next benchmark explicitly use the latter.

Final local validation: 799 passed, 73 opt-in skipped; diff whitespace check
passed. The four actual AMD integration cases passed after enabling safe
declaration relocation for both native/static declaration-order diagnosis and
AMD compile failure. The first isolation run used the wrong Python and the next
exposed a static-before-compile exit; these failures were corrected rather than
counted as passing. The compiler case was rerun successfully through the same
controller with no model repair provider. Fresh benchmark tasks are
57,66,101,133,135,136,153; results must be compared with run19 and baseline_low.

Run20 regression exposed the existing waveform repair weakness again on 101.
Its public combinational waveform specifies all 16 input valuations and the
single output bit. The same lookup realization therefore now accepts a complete
literal combinational waveform as a binary function, without a second renderer.
Incomplete input domains, unknown output bits, conflicting observations, signed
ports or unconfirmed table coordinates abstain. A separate actual AMD controller
test confirmed failure-to-repair-to-pass on a renamed complete waveform. The
run20 source remains frozen; this extension is deployed only after that run
finishes and is measured in a separate follow-up.

### Measured run20 and run21 outcomes

Run20 completed all seven generation and grading jobs: four L3, three L1,
no L0 or empty output. Solve time is separate from grading time below.

| Task | Run19 | Run20 | Run20 solve seconds | Run20 mismatches |
| --- | --- | --- | ---: | --- |
| 57 | L1 | L3 | 140.727 | 0/232 |
| 66 | L1 | L1 | 180.740 | 6/266 |
| 101 | L3 | L1 | 317.656 | 21/121 |
| 133 | L1 | L3 | 284.253 | 0/1414 |
| 135 | L3 | L3 | 249.400 | 0/100 |
| 136 | L3 | L3 | 163.166 | 0/200 |
| 153 | L0 | L1 | 237.176 | 529/1083 |

The seven solve times total 1573.118 seconds versus 2238.731 in run19.
This is a single-sample subset observation, not an official pass@1 estimate.
57 and 133 exercised public realization after a failed candidate, rather than
merely receiving correct first drafts. 153 exercised diagnosed declaration
relocation and recovered compilation, but did not recover functional correctness.
66 improved from 97/266 to 6/266 mismatches; those residual failures remain open.
No unspecified initial history was invented to match the grader.

After run20 finished, the complete combinational waveform extension was uploaded
and 101 alone was measured in run21. It obtained L3, 0/121 mismatches, with
135.975 seconds solve and 29.2 seconds grading. Its controller record shows an
initial executed waveform mismatch at inputs (1,0,0,1), deterministic public
rebuild, and a passing second candidate. Thus this follow-up demonstrates the
repair path, not only initial-generation variation. The source changed between
run20 and run21: their results must not be merged into a same-version seven-task
score. A full same-version regression has not been run.

Final validation including the waveform extension: 800 passed, 74 opt-in
skipped locally; the additional actual AMD waveform controller test passed.
Baseline files, official scoring and reference implementations were not changed.
Baseline_low had 57/101/133 at L3 and 66/135/136/153 at L1: the latest observations
recover 57/133, retain the prior 135/136 improvements, recover 101 only in the
separate follow-up, and do not establish a tier improvement on 66 or 153.

## Run22 follow-up: arithmetic boundaries and partial graph histories

Run22 measured 33/95/123/148: L1/L3/L3/L1, with mismatches 24/116,
0/200, 0/118 and 268/1054. All four controller records delivered round zero
without an authoritative functional test. The two L3 results therefore do not
demonstrate a repair contribution. The remaining gaps are addressed at the
public verification entry, not by changing the grading or supplying answers.

- Signed addition: bind two equal-width operands, a same-width result and a
  scalar overflow flag by their public interface roles and an explicit signed
  addition/overflow specification. Python integer sums determine truncation and
  signed range overflow independently of DUT code or carry bits. Widths 2--4
  are exhaustive; widths 5--64 use bounded sign/bit-boundary pairs. Packed ranges
  are preserved. Carry-in, saturation, subtraction, inverted flags, mixed widths
  and ambiguous interfaces abstain. This is not an arbitrary arithmetic parser.
- Partial FSM edge lists: parse conjunctive public bit equalities and explicit
  state-output annotations; resolve bit labels against the declared interface.
  Require an explicit reset state, reset event/polarity and clock edge. Only
  uniquely determined transitions reachable from reset are traversed. An
  overlapping conflicting condition is excluded locally; an unsupported outgoing
  condition blocks that source state's transitions. Missing states, transitions
  and output bits are never filled in. Paths through an unannotated state can
  reach an annotated output and expose an earlier wrong handoff. This supports
  up to four non-clock/reset input bits, 64 output bits and 16 states, not
  arbitrary graph prose. Alternative guard valuations on the shortest observable
  suffix are retained: one representative per destination could mask reciprocal
  wrong handoffs. Fair selection caps witnesses at 512; coverage records omitted
  paths, conflicts, blocked states and the limited witness count.
- Both drivers use the existing simulation/repair/selection entry. Failure
  messages contain actual arithmetic inputs or the complete reset/input history;
  only executed mismatches authorize RTL repair. Fixed-suite point records allow
  the existing evidence comparator to retain pass/fail progress. Passing this
  finite suite still does not prove the full public specification. No model
  calls, dependencies or time-budget increases were added to construct checks.

Local regression: 807 passed, 76 opt-in skipped. Regression cases vary names,
widths, packed ranges, explicit indexed/compact bit labels, unknown resets,
ambiguous bindings, conflicting edges and missing output annotations. The matrix
range regression still requires unsupported status for legacy range-unsafe
builders; the new range-aware builders must be not-applicable to those matrix
fixtures rather than being falsely labelled range-unsafe.

Isolated AMD validation ran nine tests successfully, including good and faulty
3/8-bit adders and good, one-directional and reciprocal faulty handoff FSMs.
Both run22 delivered failing candidates were then replayed without using grader
expected values. 33 failed at a=1,b=127 (sum=128, signed overflow=1); 148 failed
after reset with request history 1,2,3 (annotated B output g[0]=1, observed 0).
Both entered functional_mismatch with RTL repair authorized. The initial partial
graph experiment caught only one-directional mutants but missed the saved
reciprocal bug; retaining alternate suffix valuations corrected that coverage
gap. These are check/controller replays, not fresh live-model solutions or new
L3 grades. No deployment, official scoring changes or inference restart occurred.

## Run23 follow-up: reset-started finite output duration

Run23 measured 33/95/123/148 as L3/L1/L3/L3. 33 exercised the new signed-add
test, model repair and a passing second candidate. 148 passed its initial
candidate with 62 partial graph histories; that is not evidence of repair
contribution. 95 received neither new check, delivered its unverified first
candidate, and failed 102/200 grader samples. Its counter repeats instead of
remaining terminal, and its reset-state output is also wrong.

The existing public storage test module now binds a reset-started finite output
interval from an explicit public clock/reset/scalar-output interface and a
reset-triggered duration clause. Duration, interval value and terminal value
come from that clause, not output spelling, task IDs, candidate RTL or scores.
The reset-established state is the first interval cycle. Deassertion-relative,
delayed, recurring, contradictory or unspecified timing/value relations abstain.
This bounded parser supports literal English reset/duration/terminal clauses,
not every free-form temporal specification or an arbitrary model-proposed oracle.

The driver checks held reset, first observation/release without an edge, N-1
remaining active cycles, terminal entry, a further hold of at least two interval
lengths, and restart both after completion and during an interval. It distinguishes
synchronous reset-before-edge stability from asynchronous immediate reset.
Durations 1--64, both values, both clock edges and both reset polarities use the
same recurrence/driver. Passing these bounded histories does not prove forever
or full specification coverage. Fixed public point records retain the existing
candidate evidence comparison. No model call or enlarged timeout constructs
these checks; confirmed failures enter the existing RTL repair path.

Local validation: 810 passed, 77 opt-in skipped. Actual AMD validation passed
four unittest cases, including twelve correct/faulty implementation runs across
three duration/event configurations. Periodic, off-by-one and missing-restart
mutants are rejected; correct implementations pass. A first isolation attempt
found the deployed evaluation/check_candidate APIs inconsistent. The test then
used an in-memory complete local-source snapshot rather than editing deployed
files. A syntax error in the synthetic fixture's event control was corrected
before counting actual AMD results. No cloud code, service or old run was changed.
Saved 95 candidates were replayed with the same public prompt and new checker:
run22's correct implementation passed; run23's repeating implementation failed
at the first reset sampling edge (expected output 1, observed 0) and produced
functional_mismatch with RTL repair authorized. This establishes detection and
repair eligibility, not that a newly generated model repair already obtains L3.

## Run25 follow-up: prompt-only interfaces and local FSM relations

Official API_CONTRACT.md states that RTL evaluation supplies prompt and an empty
interface field. The importer intentionally does not export a reference-derived
module declaration. Therefore no supplemental task-specific interface, reference
header or user-supplied 116 declaration was added to model inputs or task files.
The original 116 prompt still lacks an explicit packed range. This uncertainty
is not automatically resolved by seeing a header outside the public task.

Public interface extraction previously returned as soon as width bullets were
found. It now preserves compatible explicit module declarations *already inside
the prompt*, including packed bounds/direction and signedness. Disagreeing names,
directions, widths or multiple headers produce a specification conflict; they
cannot silently replace the API or authorize RTL repair. Faulty example RTL in
bug-fix tasks does not override an authoritative bullet interface. Width-only
prompts retain their old interface and do not gain a supposedly known range.
This fixes information loss where explicit public declarations exist, not the
missing-information problem in the current raw 116 prompt.

A restricted pyslang-backed finite next-state cone evaluation now separates
explicit transition/output relations from unknown reset semantics. It accepts
one bounded pure case/if next-state process, one state register and a continuous
Moore output. Native symbols/constants determine private widths/codes; branches
are evaluated for both public control values. A bounded output-preserving graph
correspondence search allows renamed states and arbitrary private encodings.
No correspondence, after exhaustive bounded search, establishes a static
relation conflict only for a strongly connected, minimal public Moore machine.
Redundant or unestablished reachable-state domains abstain: graph isomorphism
alone is not behavioral equivalence for those machines. This safety restriction
was added locally while run26 remained frozen, and requires final deployment
after that run finishes. Search exhaustion, missing assignments, extra dependencies,
loops and unsupported forms abstain. No hierarchical state forcing, initial
state assumption or general-purpose RTL interpreter was introduced. A match
does not establish reset correctness or full behavioral verification.

The existing static-failure repair path consumes this diagnostic. An isolated
AMD controller test verified that a native relation conflict requests repair,
accepts a corrected candidate and compiles it, while retaining internal
behavior_unverified because no public reset contract was invented. Saved 136
run20 RTL matches; its run25 RTL fails the relation audit. All 21 L3 candidates
from run25 were checked for newly introduced range/relation rejections: none.

External-state coverage now records listed codes, zero-state and multi-hot
domain separately. For 91, only the listed single-hot codes are established by
the current parser. Extra encodings remain unestablished: no new OR oracle or
repair authority was added. The observed final-grade mismatch has not been
attributed to exact private stimuli, which were not read.

After that investigation, generation context now recommends the ordinary
one-hot implementation form: OR the incoming public arc conditions for each
next-state bit, or asserted public state bits for a Moore output. This is a
legal-domain-equivalent implementation preference, not an expected-value rule
for unestablished zero/multi-hot inputs. It is applied to externally supplied
one-hot state relations with resolved public encodings, independent of task IDs,
port names and private tests. Domain checks remain unchanged for 91. For tasks
that *explicitly* permit multi-hot combinations, the driver is also restricted
to combinations of declared state bits; unused packed bits are not promoted to
defined states. These follow-up changes are not hot-deployed into run26.

Validation: 816 local tests passed, 78 opt-in skipped; seven isolated tests
passed with actual AMD controller integration. Runtime source was uploaded only
after active-job checks and checksum verification. Run26 measures raw-prompt
33/91/95/116/136/148 with low, 900-second deadline and three grading workers.
No baseline, inference service, scoring asset or historical run was changed.

### Run26 raw-prompt measurement

All six tasks completed generation and AMD grading: four L3 and two L1, no
empty outputs or L0. Source remained frozen during the run.

| Task | Grade | Mismatches | Solve seconds (grading excluded) |
| --- | --- | --- | ---: |
| 33 | L3 | 0/116 | 62.715 |
| 91 | L1 | 216/600 | 63.563 |
| 95 | L3 | 0/200 | 464.930 |
| 116 | L1 | 33/100 | 152.403 |
| 136 | L3 | 0/200 | 196.821 |
| 148 | L3 | 0/1054 | 283.105 |

95 exercised the existing reset-duration checker and two model repairs: round
zero failed reset output, round one was a confirmed witness regression, and
round two passed the whole fixed suite and final grading. Its solve time
includes substantial planning and repairs, not just checker execution. 136's
first delivered candidate was correct; the saved wrong run25 candidate replay,
not this fresh L3, establishes the new relation check's detection contribution.
91 and 116 remain unresolved in this raw-prompt measurement; no missing
interface or off-domain expected outputs were supplied. The later safety gate
and one-hot generation preference are measured separately, not retroactively
credited to run26.

### Run27 one-hot generation preference and relation safety gate

Run27 separately measured 91 and 136: both L3, zero mismatches (0/600 and
0/200), solve times 70.780 and 222.834 seconds; grading took 33.0 and 46.7
seconds respectively. 91's first candidate adopted the public incoming-arc OR
form instead of vector equality decoding. Its executable oracle still tests
only the six stated one-hot codes; zero/multi-hot expectations were not added.
This is evidence of a useful generation choice on one sample, not proof that
the unestablished domain is fully verified or that the gain is stable.

The final native-cone safety tightening also abstains on signed state/control
types and indexed state expressions whose semantics are outside the adapter's
unsigned whole-value subset. This prevents interpretation with an incorrect
sign or bit-coordinate model. Final regression remains 816 passed, 78 opt-in
skipped; seven isolated tests with AMD integration passed. The final source
is deployed after run27 completes and 136 is checked separately; historical
measurements must not be merged into a same-version full regression.

### Output-decode coverage correction after run28

Run28's 136 was L3 (0/200), solve 155.193 seconds and grading 43.7 seconds,
but its local relation audit abstained: the candidate used a combinational
case output decoder rather than a continuous assignment. Run27 had the same
coverage gap. Neither run is evidence that the local audit checked that RTL.

The existing restricted evaluator now accepts either continuous Moore output
or a uniquely owned pure blocking combinational output process. It reuses the
same finite case/if evaluator; missing assignments, extra dependencies,
multiple owners, nonblocking output writes and wildcard cases still abstain.
Native case tokens and comma-separated syntax lists are used rather than
interpreting comments or list separators as expression text. No reset fact or
new behavioral family is inferred. The next-state process is selected by its
actual connection to the state-register update, not merely by finding a case.

Validation: 817 local tests passed, 78 opt-in skipped. Eight isolated tests
passed with real AMD controller integration. Saved 136 candidates from run20,
run27 and run28 match the local relation audit; run25 still produces a conflict.
Case-output mutations cover missing assignments, control-dependent outputs,
multiple owners, nonblocking writes and wildcard matching. Run29 separately
measures the deployed final source on 136; this is not a full 145-task run.

Run29 completed: 136 L3, 0/200 mismatches, solve 184.381 seconds, AMD grading
45.8 seconds, pipeline 230.2 seconds. Its actual initial static audit returned
`matched` with all six public states bound to private codes and reset unchecked.
Planning semantic review still timed out but generation continued; this is a
remaining efficiency issue, not evidence that planning was successfully verified.
The fresh first candidate was already correct: detection/repair contribution
is demonstrated by wrong-candidate replay and the isolated controller test,
not by attributing this first-draft L3 to a repair that did not happen.

### 2026-10-21: verification boundaries and first coverage increment

This change addresses three observed defects without changing baseline files,
scoring, model effort, total deadlines or enabling model-generated self-tests.

- Native syntax facts now use pyslang's comment-free printer. Comments are not
  identifier names or expressions. FSM ownership, expressions and exported
  assignment facts use the same conversion. Run30's 136 self-hold on reset is
  no longer hidden by a leading comment: both commented and uncommented forms
  abstain consistently. This does not infer a missing reset state.
- A cycle-delayed edge output has a testable inter-edge stability invariant
  even when the public text does not establish the active clock edge. The new
  check holds the clock fixed in both halves, changes data and compares the
  output with its previously known value. It checks no pulse truth table,
  initialization value or clock-edge choice. Unknown output history cannot
  become a pass without observations. This replaces reliance on a fallible
  expected-value interpretation for the run30 54 example, not all pulse tasks.
- Sticky capture tests no longer require retention of input history through
  reset. They check output clearing while reset is sampled, release at the
  event's non-triggering input level, establish a released sample, then check
  observed input pairs, hold and midcycle stability. Both cleared and sampled
  private reset histories are allowed. Previous opt-in tests that wrongly
  required sampled reset history have been corrected; missing hold, reversed
  edge, missing clear and lost released samples still have negative tests.
- Permanent deterministic capability gaps are cached inside one task. Recovery
  reads the generator's bounded nonretryable metadata and does not repeat an
  unchanged unavailable test. Transient/model-review errors retain their old
  recovery policy. No extra model call or broader RTL-repair permission is added.

The first P1 increment adds complete truth-table tests for scalar constants,
wire/buffer and standard unary/binary Boolean gates. It requires a complete
recognized behavior clause and compatible public ports; extra or contradictory
clauses abstain. It is intentionally not an arbitrary natural-language parser.
It constructs only testbenches, never candidate designs. Public prompt scanning
finds nine applicable examples (1,2,3,5,7,11,12,13,14), previously unverified in
run30; applicability alone is not performance or semantic-generalization proof.

Validation so far: 825 local tests passed, 81 environment-dependent skipped;
14 isolated tests with actual AMD compilation/simulation passed for the P0
snapshot, and three additional Boolean-family tests passed (including four
correct/faulty AMD executions). No upstream baseline/scoring asset was edited.
The whole-RTL canonical rebuild branches are unchanged pending official guidance;
their results must remain separate from model-repair contributions.

Run31 freezes the P0 source and measures 54,66,135,136 with low, 900 seconds,
three grading workers. The Boolean-family addition is developed/tested locally
and in isolated snapshots, not hot-deployed during run31. Do not merge these
versions into one purported all-task regression. Broad model-relation coverage
and complex-controller verification are still incomplete; this change does not
claim to solve the 101-task verification gap.

Run31 completed all four grades: 54 L3 (0/227, solve 144.950 s), 66 L1
(97/266, 151.963 s), 135 L3 (0/100, 315.089 s), 136 L1 (6/200,
129.725 s). 54's fresh first candidate was already registered: the new check
executed but did not repair it. The saved run30 wrong candidate fails the new
check in actual AMD replay. 135 required three model-repair rounds. 66's first
candidate passed the corrected public-domain test without canonical rebuilding,
but still failed final grading: its residual difference remains unresolved.
136's local match still excludes reset and does not establish a full pass.
Its unavailable-test recovery now stops after one cached nonretryable result.

The final source (including basic logic) was uploaded only after run31 ended.
Run32 separately measured 1,5,11,12: four L3 and four internal public-test
passes, solve times 24.308/27.255/25.603/30.719 s, pipeline 137.3 s.
All nine new basic-logic checks also passed saved run30 L3 candidates under
actual AMD. The new native relation audit rejected none of run30's 124 L3
candidates. Full static replay has no new rejection when preserving existing
public-specification conflict context; 31 still requires its recorded unresolved
input/output conflict and is not silently assigned a different public API.
Final local regression is 825 passed, 81 opt-in skipped; diff whitespace check
passed. These are targeted measurements, not a new 145-task score or proof of
stability. No baseline/scoring/weight/service changes, commit or push occurred.

### 2026-10-21: state-conditioned event closure

The saved run30 narrative two-state failure implemented a global event OR
toggle instead of state-conditioned events. It was not a deadline failure.
The card review's finite projection had been disabled by *any* history metadata,
including a redundant description of storing the current state. The revision
path therefore missed its existing complete state/input evidence protocol.

Finite review now tests executable dependencies: retained-state metadata alone
does not disable the projection when outputs are zero-latency state decodes,
conditions are public scalar inputs and no auxiliary updates/symbols or typed
guards need another interpreter. Real datapath/history dependencies abstain.
Typed guards are never treated as empty unconditional guards. Vector input
domains are never reduced to Boolean merely because a card used values 0/1.
Overlapping/missing transitions remain explicit; no priority/default is guessed.

Independent generation after rejected planning retains public clauses and a
bounded interface-derived input domain as **questions**. It still discards
rejected code, card destinations and proposed expected answers. The scope is
saved in `initial_generation/planning_recovery_scope.json`; it does not assert
that reviewer prose was correct or grant RTL-repair authority.

Accepted pure stored Moore cards can now adapt into the existing state relation
interpreter/scenario driver when reading extraction did not provide a usable
relation. No new oracle language or design generator was introduced. Competing
model relations still conflict rather than selecting the latest. Missing
transitions, complex predicates, priority and reset ambiguity are not silently
completed. The adapter's evidence envelope is at most four 1600-character
public excerpts; unsupported adapters record why in `semantic_card_relation.json`.
These checks remain advisory even after a model review accepts the card. A
failed executable observation still requires independent public-evidence review
before an RTL repair. A passing model-derived suite is not whole-spec proof.

The existing bounded state-history driver now resets/replays a public reachable
path when a walk becomes trapped, rather than spending remaining steps on
already checked edges. It checks specified Moore outputs on reset, preserves
pre/post-edge timing and still stays within three traces of 24 steps. Cases
outside that envelope are recorded, not claimed covered. No internal DUT state
is forced. This may add EDA work for newly applicable card-derived suites, but
does not add a model-call stage or increase timeout budgets.

Validation: local full regression **842 passed, 85 opt-in skipped**. Separate
isolated actual AMD execution passed four discriminating cases (state-specific
versus global-toggle specs, each with correct and wrong RTL), and both existing
repair-containment cases (trusted corroboration permits repair; wrong oracle
preserves the candidate). These integration fixtures do not prove model semantic
extraction is always correct. No new official grade for the dataset failure or
new full benchmark has been measured. Runtime source was tested through an
in-memory isolated import, not deployed over the cloud release. No baseline,
scorer, canonical whole-design generators or model service was changed.

### 2026-10-21: separate BenchMT variant evaluation pool

RTL-BenchMT source is pinned to `4a773170f80b80a216a6ecb6b5948f53684eee22`.
The original archive SHA-256 is
`ab0e5377f1a22cc7bb0a6839a9ee34f98fe66300c730653a7829f73631f18c0c`.
Raw data lives under `/workspace/WYH_FPGA_SocChina/datasets/RTL-BenchMT-<commit>`;
the prepared pool is
`/workspace/WYH_FPGA_SocChina/datasets/benchmt_ve2_variants_4a773170`.
This is independent of the old 145-task pool and model-release directories.

`scripts/prepare_benchmt.py` is a development-only data packager. It copies each
variant's `description.txt` byte-for-byte to `prompt.txt`, with no interface,
expected outputs or behavior inferred from a reference implementation added to
model input. It compares reference interfaces only for evaluator compatibility.
The existing differential testbench comes from the parent record's `test` field.
The variant golden RTL is the NEW evaluator reference, not the parent answer.
Only the evaluator copy's module identifier changes from TopModule to RefModule;
design logic, stimulus and grading policy are untouched. Parent tasks are not
submitted to the Agent and their scores are not mixed into variant results.
Original evaluator assets remain private to grading, as in the existing task
layout. The output includes task.json/ref.sv/tb.sv for the unchanged bench/judge.
Preparation refuses existing destinations, incomplete pools and unavailable
native interface parsing. The original source archive is not edited.

Static audit: 282 variants, 280 matching interfaces; two quarantined:
`VE2_case_0098_operator_substitution` (m2014_q6c, output port names differ), and
`VE2_case_0150_register_progression` (review2015_fsm, native interface analysis
unsupported). These are evaluator-compatibility exclusions, not Agent failures.
Existing bench.py was checked to discover exactly the prepared directories,
without its fallback to the old 145-task pool.

Actual AMD fixture checks sampled one case in each of five categories. All five
reference-as-DUT runs reached L3 with zero mismatches and positive sample counts.
Negative controls using OLD parent behavior were rejected in four categories:
operator 102/202, branch 114/114, control 396/439, progression 420/439 mismatches.
The sampled state-transition variant (`Prob087_bmt_case_0074_state_transition_behavior`,
counter_2bc) accepted old behavior too. Its public prompt changes fixed reset
into incrementing the current state without specifying initialization. A separate
non-driving observation module found its reference output contained unknowns in
all 525 observed falling-edge samples, despite zero reported mismatches. This is
not a valid functional-pass certificate. No expected values or reference logic
were changed to resolve it.

That case was recoverably moved into `quarantined_fixtures/` and added to the
pool's quarantine.json with the executed evidence path. The current active pool
therefore has **279 tasks; 3 quarantined of 282**, not 280 certified-good fixtures.
The raw source and prepared files for the additional exclusion remain intact.
Fixture reports are under the pool's `fixture_validation/` directory. Sampled
fixture checks are not complete coverage, a proof that all published references
match their prose, or Agent/Baseline performance measurements. No model benchmark
was started. Local regression after adding the packager: 851 passed, 85 opt-in
skipped; no solver, baseline, judge policy, service or existing dataset changed.

After isolating the unknown-reference case, the replacement state-transition
sample `Prob092_bmt_case_0078_state_transition_behavior` reached L3 with its own
reference (0/200), and the old parent behavior was rejected (133/200 mismatches).
Thus the sampled retained fixtures cover all five variant categories with both
positive and discriminating negative controls. Existing bench.py discovery was
rechecked at exactly 279 active tasks. This remains sampled fixture validation,
not a complete 279-task fixture or Agent evaluation.
# Vector entry migration: reader semantics, not original-sentence dispatch

The rotation/arithmetic-shift, sticky sampled-event, independently enabled
slices, distributed-feedback, local-cell-update and priority-index checks now
consume the existing public reading `behavior_relations` packet. The old
original-sentence builders, their dispatch/capability entries, the tap-specific
plan equation gate, and the sticky whole-RTL rebuild fallback were removed.
Public table/formula parsers remain; this is not a claim that every other
parser in the repository has arbitrary-prose support.

`vector_relations.py` defines six bounded representations and one history
execution path. Schemas are offered by interface capability, never task ID,
familiar port names, or an English family sentence. Controls, mode encodings,
reset/hold behavior, tap indices, cell boundaries and lane bindings must come
from the current public specification. Physical lane/tap indices are distinct
from packed significance. Missing controls or unknown initialization are not
filled with familiar defaults. Event metadata can preserve a reader's explicit
clock/reset interpretation when a literal event parser abstains; it cannot
override an established conflicting fact and remains advisory.

All model-derived histories use the existing advisory execution and independent
counterexample-review policy, NOT literal-oracle authority. A passed scenario
does not prove the interpretation or the entire design. No new reading call,
free-form model testbench generation, timeout expansion or scoring change is
introduced. An unavailable relation records a coverage gap; the old sentence
builder is not used as a fallback. Existing trusted checks and advisory histories
are not combined into a suite with mixed authority.

Regression evidence is deliberately separated: hand-authored relation fixtures
test validators/executors/driver binding; opt-in live-reader cases supply ONLY
public prose/interface to the actual reading call and compare its extracted
relations afterward. Live variants rename every role and change behavior
(direction, priority, event polarity, lane mapping or cell table/boundary).
These finite cases are not evidence of arbitrary-language comprehension.
Opt-in AMD tests execute both correct and incorrect fixture RTL and check that
advisory failures do not directly authorize RTL changes. New task-set runs must
still measure extraction omissions, false rejections, actual repairs and solve
time independently of grading time; old-template benchmark scores are not a
reason to restore the removed narrow entries.

Validation note (2026-10-21): local regression: 880 passed, 102 opt-in/skipped;
AMD fixture execution: six correct implementations passed and six deliberately
incorrect implementations failed, without direct advisory repair authority.
Live reading is NOT uniformly successful. In the production-size reading audit
(4096 default output allowance, 60-second reading cap), an event paraphrase
explicitly describing a high-to-low transition was extracted as low-to-high.
The schema accepted its types/provenance, not its truth. Another mode relation
omitted the load polarity and was rejected. These are recorded extraction gaps,
not successes and not reasons to restore sentence-specific fallback rules.
The existing independent counterexample confirmation remains necessary; the
migration alone does not establish better hidden-set accuracy or lower latency.
