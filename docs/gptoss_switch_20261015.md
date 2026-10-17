# GPT-OSS 20B default, 2026-10-15

## Selected configuration

- Source: https://huggingface.co/openai/gpt-oss-20b
- Selected revision: `6cee5e81ee83917806bbde320786a8fb61efebee`.
  The repository API confirmed this revision and its MXFP4 quantization metadata.
  This pins the intended download, not proof that a running instance loaded it.
- Served name: `gpt-oss-20b`; default local weights:
  `/workspace/models/gpt-oss-20b`; context 16384; max concurrent sequences 1.
- Inference: local vLLM, dtype auto, MXFP4, `openai_gptoss` parser, eager mode;
  retain the 30 GiB allocation budget. Actual peak VRAM remains unmeasured.
- Official baseline is unchanged. It sends no model-specific effort override;
  the same inference service handles Agent and baseline.

## Effort and budgets

Agent legacy `none` requests map directly to GPT-OSS **low** before HTTP, without
a failed 400 probe. Explicit low/medium/high are preserved; unspecified effort
remains unspecified. Qwen's binary thinking switch and native R1 handling remain
separate. Trace request policy records requested and sent values.

Reading/routine review, RTL generation and local compiler fixes use low. Existing
adaptive initial planning chooses medium for ordinary interpretation and high
for protocol/history/storage complexity. Semantic repair planning now uses that
same selector; it uses configured token headroom rather than a 1024-token cap.
At most 60% of the repair request time goes to the planning proposal, preserving
time for RTL. Plan revision uses low with configured token headroom. A truncated
proposal remains unaccepted. None of these choices guarantees completion.

The development wrapper keeps six rounds, 3600 seconds and 8192-token limits.
Sampling is temperature 0 and top_p 0.01, matching prior GPT development settings.
The official historical budget profile remains separate and request deadlines
still take precedence. No new task-ID-specific branch is introduced.

## Offline vocabulary assets

The two public Harmony tables are bundled under `serve/tiktoken/` with source URLs
and SHA-256 hashes. They total about 5 MiB and are copied into exported packages
and images. Default startup selects these tables, validates their hashes, and
sets both vocabulary environment variables. Explicit table paths are supported
but must contain the same verified files. Startup sets Hugging Face offline mode
and never downloads. Weights remain separate and must be prepared before startup.

## Commands

Local Windows preparation (uses the current SSH alias; does not start a model):

```powershell
cd E:\FPGA-Agent
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\prepare_amd_cloud_gpt_oss.ps1
```

The preparation script now requests the selected revision and will not silently
accept an unknown/different cached revision. Keep the full code checkout or
exported package on the cloud before calling its Linux startup:

```bash
export MODEL_PROFILE=gptoss
export MODEL_NAME=gpt-oss-20b
export MODEL_DIR=/workspace/models/gpt-oss-20b
# Remove stale custom paths to use the bundled, validated vocabularies.
unset TIKTOKEN_ENCODINGS_BASE TIKTOKEN_RS_CACHE_DIR GPU_MEMORY_UTILIZATION
bash serve/start.sh
```

Stop the old model first when using the same GPU/port. Resident startup refuses
to reuse a live endpoint that serves a different model. This document does not
claim the remote service was switched by editing the local checkout.

Local Windows Agent invocation after the service and SSH tunnel are ready:

```powershell
cd E:\FPGA-Agent
& .\scripts\run_gpt_oss_agent.ps1 -TaskIds @("Prob127_lemmings1")
```

This development command does not replace the paired official Linux harness.
Use the same new official baseline and same run/service for scored comparisons.

## Retained AWQ option

`MODEL_PROFILE=awq MODEL_NAME=qwen3-14b-awq MODEL_DIR=/workspace/models/qwen3-14b-awq`
selects the retained AWQ service configuration. The existing AWQ PowerShell Agent
wrapper keeps its model and sampling settings. Historic outputs are unchanged;
new GPT development outputs go under `runs/gptoss/`. Existing Git ignore rules
keep those outputs out of the submitted source package.

## Teammate checkout: internal synthesis disabled (2026-10-16)

The local teammate checkout now defaults `AGENT_SYNTHESIS=0`. Agent candidates
still undergo the existing interface/static checks, compilation, elaboration,
public self-tests and repair. Full internal synthesis is not required before
returning a candidate; records explicitly show `not_run` and
`disabled_by_configuration`, not a synthesis pass or an official L3 result.

Independent final grading is unchanged and still runs full synthesis. For
diagnostics only, explicitly set `AGENT_SYNTHESIS=1` before invoking `run.sh`,
or use `--agent-synthesis` with the Python development CLI. This opt-in performs
synthesis only at the delivery gate, supports bounded repair on a synthesis
design error, and never turns a license/environment failure into an RTL defect.

This is a local source change only: no cloud pull, service restart, push or
model-weight change was performed. Existing planning/review budgets and the
teammate grading concurrency are unchanged. Assess further speed changes
separately; do not use independent private grading feedback to repair Agent RTL.

## Complete-scope local scoring (2026-10-16)

Batch grading and the unified `scripts/bench.py` entry share
`scripts/grading_report.py`. After generation stops, every selected task is
represented exactly once: missing/empty output is L0, not a dropped denominator.
Nonempty but ungraded output and tool/environment errors remain explicitly
ungraded. Reports with such gaps have a null complete score and expose the
graded-subset average only as a diagnostic; investigate/regrade instead of
silently declaring a complete high score. Known dataset exclusions still occur
before selecting the task scope, unchanged from the official 11-task list.

Reports record expected task IDs, empty-output IDs and ungraded IDs. Gain
comparison refuses old or incomplete reports and mismatched task sets, and
handles a perfect baseline according to the official boundary rule. These are
single-sample development reports, not proof of five independent official runs.
Historical cloud reports are not automatically rewritten or rescored; run a
new local grading pass after syncing code, preferably with a new output folder.

## Unified benchmark merge (2026-10-16)

The captain's `scripts/bench.py` replaces the deleted legacy batch, watcher and
auto-pipeline entries. Use `--mode agent --all --grade --stream --workers 8` for
sequential generation with concurrent independent grading. Completed grades are
printed while generation continues; the final scope-complete report is saved to
`<output_dir>/grading/grade_report.json`, including missing outputs as L0.

Each newly executed solve records `solve_return.json` beside `solution.v` and
prints its Beijing return timestamp and elapsed solve time. This measures local
subprocess return, not the official HTTP observer's done time; independent
grading is excluded. Cached solutions do not acquire a fabricated new timestamp.
The upload helper prints the unified entry with output at
`/workspace/FPGA_SocChina_2026/runs/WYH_agent`, refusing an existing output directory.
Already uploaded snapshots and running cloud jobs are not modified by this merge.

## Reading, planning and oracle recovery (2026-10-16, local pending deployment)

Public quotations tolerate only whitespace layout changes and are canonicalized
back to the actual source substring. A bounded reading-schema/evidence repair
stays inside the same reading-stage deadline; public interface conflicts are
not silently corrected. Normal reading has up to 60 seconds, not 5% of the
remaining task budget. A failed reading is recorded as unavailable/invalid,
never as evidence that the model agreed with a script classification.

Wide fixed permutations and ordinary sampled registers are no longer promoted
merely by width or by double-counting the same clocked behavior. A counter's
own state does not by itself require high-effort auxiliary-architecture planning.
Ordinary plans can use low effort; real protocol/history/datapath complexity
retains deeper planning. These are routing policies, not correctness proofs.

The active compact planning stage reserves implementation/verification time:
reserve=min(180, max(30, 0.4 * total_task_budget)) seconds. Its requests and nested
reviews share one stage deadline. GPT-OSS drafts use a bounded first call and
low-effort compact format recovery after truncation, not identical high-effort
retries until the task deadline. Only format/truncation-only failures may start
one independent solve from public facts, with no rejected plan and mandatory
public behavioral verification. Known contract or semantic conflicts do not
qualify. Legacy text planning remains an optional compatibility path.

Independent review of model-generated self-test expected values now applies
to every model, not just Qwen. Review failures are not DUT defects and do not
authorize changing correct RTL to fit a rejected oracle. Built-in public tests
and independent final grading are unchanged.

Streaming requests ask for usage and retain usage-only final chunks, including
reasoning-token counts when supplied. Trace records distinguish empty final
content from reasoning-only truncation and record plan validation/review issues.
Before temporary EDA directories are removed, bounded planning, reading and
self-test diagnostics are copied under <out_dir>/diagnostics (2 MB per file,
32 MB total; waveforms and tool workdirs excluded). Missing usage is not zero.
These artifacts are evidence only and are never read by later solves as answers.

Cloud findings: the ringer task delivered L3 while its own generated test had
a false expected value; the 0..999 counter reproduced the quotation-layout,
unnecessary high planning and empty-output failure. The DFF public interface
lists q as an input: this remains an explicit input-data issue, not a hard-coded
port repair. No current cloud job, weights or historical outputs were changed.

Validation: 86 tests in this checkout and 258 selected compatibility regression
tests (107 subtests) passed. Coverage includes public relation audits, semantic
IR/review, controller recovery, index contracts, rotation/storage tests and
stream parsing. An exploratory full run of the separate older project's suite
is not fully passing unchanged: some fixtures assume the replaced routing,
oracle-call count or exact trace layout; other failures involve that project's
benchmark API, vendored-byte checks or cross-checkout test imports. No claim of
an unchanged full legacy-suite pass or new model/Vivado L3 results is made.

## Shared recovery policy completion (2026-10-16, local pending deployment)

Repair planning now uses the same implementation-time reserve policy as initial
planning. Initial repair plans, consistency checks and plan revisions share one
DeadlineClient stage deadline. A revision cannot take all remaining repair time;
final RTL generation receives only the actual remaining request budget even
when the caller did not explicitly supply remaining_seconds.

Compact planning records complete normalized structured signatures of confirmed
rejected proposals. Repeated JSON with whitespace/key-order differences does not
earn another semantic review. One public-spec rebuild is allowed, retaining
confirmed diagnostics but withholding the rejected plan. If that rebuild repeats
known rejected content, the attempt stops without claiming correctness. Changed
content requires fresh review. Signatures include boundary_checks because they
may define real expressions; this is repeat detection, not logical equivalence.
The former Qwen-only duplicate-card switch was replaced by this shared policy.

Semantic review grouping depends on public rule count and available time, not
model identity: more than four rules can be grouped in scopes of four only if
there is at least 15 seconds per scope (including one remaining-obligations
scope). Every scope sees the full public prompt and plan, and all scopes share
one deadline. Simple or time-limited designs retain a full-scope single batch.
GPT-OSS first reviews reserve retry time. Its output cap increases from 2048 to
4096 only after observed truncation and when at least 60 seconds remain; Qwen/R1
native reasoning headroom and actual effort-control differences are retained.

Validation: 106 tests in this checkout passed, including new shared-budget,
duplicate-rebuild, preserved boundary-definition, backend-independent scope and
remaining-obligations recovery cases. 169 selected compatibility tests plus
50 subtests passed. Old tests that demand repeated review of identical rejected
cards or model-name-triggered scopes intentionally no longer describe this policy.
No model/Vivado rerun, cloud upload, service restart or push was performed.

## Per-run output organization (2026-10-16)

New upload instructions place outputs inside the user's own code directory at
`runs/run1`, `runs/run2`, etc. `allocate_run_directory` atomically creates the next
number without changing previous runs. The printed command backgrounds the
existing streaming benchmark, saves its full console output to the selected
run's `pipeline.log`, and follows that log. Each run includes its selected task
folders, `run_manifest.json`, and the existing grading report/results.

Use `--tasks 31 35 37 38 40` to select exact dataset task numbers, not filtered
pool positions; no missing number silently falls back to another task. The
upload helper defaults to that requested retest; `-Tasks all` selects all tasks.
The dataset remains a read-only input from the shared project, but no new output
goes into the captain's runs directory. Old outputs are not migrated or deleted.
109 local tests passed after this change; upload command syntax and source
archive verification passed. No cloud upload or model test was started here.

## Executed public-test recovery (2026-10-16, local pending deployment)

Cloud task 54 exposed a functional counterexample that was discarded when an
advisory model test failed and DUT-only compilation succeeded. Task 57 instead
had two compiler-invalid model tests, with intervening review timeouts. Neither
case warrants trusting all model-generated assertions or editing RTL for a test
syntax error. These observations are diagnostics, not task-specific routing.

Public evaluation now preserves the original executed functional failure before
DUT isolation, bound to candidate/test byte hashes. An optional failure-only
review derives the concrete expected behavior and check timing from the public
specification and actual test stimulus, without the candidate RTL, accepted plan,
private grader or previous review conclusion. Two independently requested,
grounded reviews must agree on the diagnostic, test quotation and distinguishing
values. Ambiguity, unsupported initialization assumptions, incomplete responses
and stale hashes leave the witness unknown. This is fallible model corroboration,
not a deterministic proof; only that witness can authorize an RTL repair attempt.
The whole test remains advisory and no pass verdict is manufactured.

For missing/invalid tests, each recovery now receives the actual executed
compiler/simulator diagnostic and corresponding public test source. Each recovered
test is evaluated before deciding whether a second recovery is needed, so the
second attempt sees its own new errors rather than stale generator feedback.
Invalid-test compilation bypasses unrelated generic RTL review. New witness
review is failure-only, capped at 60 seconds and one third of remaining controller
time; both independent calls share that deadline. Existing total deadlines and
two test-recovery attempts remain bounded. No task IDs, stored truth tables or
reference answers are used by the new mechanism.

Validation: 122 local tests passed, plus 50 selected legacy compatibility tests
and 4 subtests. New tests cover advisory-evidence preservation, independent-review
grounding/abstention, functional repair versus test recovery, and fresh compiler
feedback on successive recoveries. Model and EDA execution are mocked in these
regressions: task 54/57 L3 has NOT been demonstrated. Cloud code, running jobs and
existing outputs were not changed.

## Shift-storage routing and live-run snapshot (2026-10-16)

Removed the blanket two-point multi-mode-shift score for any mention of a shift
register. Ordinary shift storage gets one point; explicit bidirectional,
variable-distance, arithmetic or barrel shifting retains the deeper cue. Storage
depth alone does not force high planning. Other semantic/protocol/history
requirements still independently influence the route; the main read/plan/RTL/
public-test/repair path is unchanged. No task number is consulted.
Explicit local retain/preserve-current-value clauses no longer independently
enable history-recovery planning; other history evidence in the prompt remains
effective. Regression cases vary storage depth and preserve deep paths for
multi-mode shifts and protocols. 129 local tests plus 63 selected compatibility
tests and 9 subtests passed; source archive verification passed (97 files).

Read-only snapshot of the OLD cloud run WYH_agent at 20:11:34 Asia/Shanghai:
59 solve returns, 48 L3, two L1 (54, 57), nine empty outputs (23, 31, 35, 37,
38, 40, 49, 60, 61). Empty outputs are reported separately as effective L0,
not fabricated grader results. Task 63 was in progress, not counted as failed.
Grades came from the streaming console log; no per-task grading JSON had yet
been persisted in this run. All nine empty outputs terminated with
compact_planning_failed. This snapshot is not the completed 145-task result.

Updated read-only snapshot at 20:14:21: 60 solve returns, 48 L3, two L1,
ten empty outputs. Task 63 also returned an empty output; task 64 was running.
Retest set: 23,31,35,37,38,40,49,54,57,60,61,63. Grading-pending/running tasks
are not classified as failures.

## Representation-completion recovery (2026-10-16, local pending deployment)

The new cloud run's task 35 returned no code after 71.909 seconds, not a
deadline expiry: duplicate output readings survived a format retry; compact
planning corrected reset representation but repeatedly omitted boundary_checks.
This exposed contradictory guidance (leave inapplicable lists empty versus a
mandatory nonempty scenario list) and a recovery guard that excluded completeness
errors. The fix is generic and does not supply counter equations or task answers.

Reading now supports multiple behaviors under each unique public output. Legacy
same-name rows are grouped while retaining every quote, timing and explanation.
All nested interpretations are validated; bad quotes, invalid timing and missing
outputs cannot be hidden by grouping. Disagreement remains visible to routing
and subsequent public-spec interpretation, not resolved by a script.

Plan prompts now explicitly require nonempty outputs and boundary_checks. Missing
fields receive path-specific feedback and a complete field checklist; content
must come from the model and public text. Repeated representation defects after
a targeted repair stop identical JSON retries. One independent six-section
behavioral checklist may then be attempted, with no rejected plan supplied,
inside the existing planning deadline/reserve (at most 60 seconds including
review). It is not accepted without semantic review. Missing/incomplete/unavailable
alternate representation can still use the existing independent-public-spec RTL
generation path when sufficient time and public self-testing are available;
the failed plan is not forwarded or relabeled accepted. A confirmed semantic or
interface/contract conflict never qualifies for this representation fallback.
Subsequent compilation, public simulation, review and repair remain required.

Validation: 155 local tests passed, plus 74 selected legacy compatibility tests
and 9 subtests. Coverage includes multiple output clauses, invalid nested evidence,
exact missing-field repair, repeated empty scenarios, alternate representation
acceptance/abstention, semantic-conflict blocking, and actual Agent orchestration
from rejected JSON through reviewed checklist to nonempty RTL. LLM responses and
EDA/controller outcomes are stubbed in these tests; no new task-35 L3 result is
claimed. Source-package checksum verification passed (97 files). Cloud code,
services, current runs and prior outputs were not modified.

## Literal relations, sampled updates and useful recovery budgets (local)

Read-only run1 diagnosis: 9/12 L3, task 35 empty, task 57 L1 and task 63 L1.
The older run's task 50 was L3, not a second failed map. Task 57 included two
incorrect public matrix cells, spent 189.5 seconds on reasoning-only RTL output,
then 37 seconds on fallback; public tests and subsequent reviews/recovery timed
out, including calls with only 2.8 seconds available. Task 63 did not shift its
lower stored bits, while its model-written oracle also confused serial order
with physical insertion position. These diagnoses do not feed private grading
assets or private expected values into the Agent.

The former fixed four-bit/single-port map recognizer is replaced by a complete
explicit binary-matrix parser. It supports 2..8 declared input bits, split scalar
or packed ports, uniquely resolved axis labels and arbitrary explicit binary
row/column order. It checks all cells without minimizing logic or generating
the DUT. Missing/duplicate labels, ambiguous tokenization, partial matrices,
multiple outputs and sequential contexts abstain. The old helper name remains
only as a compatibility adapter, not a task-family dispatch rule.

Simple flat positive-edge if/else-if nonblocking updates with directly observable
unsigned state now have a public-only next-state relation audit. Two independent
model derivations receive public ports/specification, neither RTL nor the other's
answer. Scripts check explicit guard applicability, old-state unsigned arithmetic
and agreement across bounded probes before reporting a distinguishing witness.
Public word-level/transaction sanity obligations distinguish transfer order,
source/destination mapping and observation phase. Each proposed next-state
relation must also supply an independently derived complete-operation result
and 2..12 explicit input steps. Scripts replay the recurrence on bounded OLD
output probes and compare the whole-operation expression, without assuming a
zero initial state. Incoherent model relations are excluded and logged. This
checks consistency, not the semantic truth of the model's public interpretation. Unsupported
SV syntax, internal guards, arithmetic, hidden state, signed or large domains
remain unknown; no generic semantic-proof or task-63 success claim is made.

This audit is part of the existing candidate-review deadline, not a new unbounded
stage. If self-testing is enabled, primary RTL generation is capped at 120 seconds
and 55% of its remaining time; fallback retains up to 90 seconds/40% for later
validation. Unfinished reasoning is no longer replayed as fallback evidence.
Model test generation/review/review retry require useful minimum time instead
of making 2..5-second calls. Agent model-test recovery requires 60 seconds of
controller remainder; custom fast deterministic recovery providers retain their
old budget contract. Baseline entry and final private grading are unchanged.

Validation: 175 local tests pass, including renamed/reordered/partial matrices,
multiple port forms, next-state relation agreement/disagreement, guarded witnesses,
unsupported-syntax abstention, tiny-budget suppression and RTL fallback reserves.
75 selected compatibility tests plus 11 subtests pass (three legacy fixtures
that assume old oracle/retry policies were explicitly deselected). The full older self-test
suite is not claimed unchanged: some fixtures expect pre-unified oracle review
or sub-minimum model retry budgets. Source archive verification passes (99 files).
LLM/EDA test responses are stubs; no live model/Vivado success on 57/63 has been
demonstrated. No cloud upload, process restart or run mutation was performed.

## Shared scenario driver and bounded model-test lifecycle (local)

Run3 finished 10/11 L3: the nine regression tasks remained L3, task 35 was L3,
and task 63 regressed to L1. Task 35 spent about 20 seconds reading and 8 seconds
writing correct RTL, but later generated self-comparing, compiler-invalid and
race-prone tests. Task 63 spent about 18 seconds reading and 10 seconds generating
RTL, then approximately 230 seconds generating/reviewing tests; the reviewer
incorrectly equated transfer order with insertion direction. Independent
sampled-relation review was starved to a 14-second draft. A passing final private
grade did not imply that internal self-testing had produced valid evidence.

For canonical unsigned single-clock (known positive/negative edge) and
combinational interfaces, the Agent now requests model-authored scenario JSON
instead of a complete procedural testbench. The model still selects concrete
input histories, expected outputs, public quotations and limitations. A shared
renderer controls drive, specified sampling edge, NBA-settled comparison and
independent DUT instances per trace. It contains no reset value, shift equation,
counter rule, task number or reference answer. Hardware state starts unknown;
the model must establish it via public input stimuli. Setup steps may omit
expectations. Each trace explicitly drives all non-clock inputs initially.
Numerical literals only prevent oracle self-reads/code injection. Multiple or
unknown clocks, noncanonical/signed/ambiguous ports use the recorded legacy
restricted path; model-declared unsupported scenario behavior remains unknown
rather than forcing a driver or silently weakening checks.

Before semantic review, model tests are compiled against an interface-only
stub using xvlog when tools are available. The stub has no implemented behavior,
is never simulated, delivered as RTL or passed to the model, and its compile
success is not a DUT verdict. Compiler failures therefore do not consume an
expected-value review or authorize RTL edits.

A critic cannot rewrite a scenario's expected values. Disputed/unavailable
verdicts may receive one bounded independent adjudication from the public prompt
and full input histories/questions, WITHOUT original expectations, rejected
critic text or DUT RTL. Agreement can retain the original advisory scenario;
disagreement remains unverified and no numeric expectation is overwritten.
All model-authored tests stay repair_eligible=false; execution and the existing
counterexample confirmation policy still apply before functional RTL repair.

Observable sampled updates are audited immediately after RTL generation while
time remains. Review results, including unknown, are reused only for identical
source within the run. A grounded objection routes the controller to correction
before spending time testing that candidate. Initial and ALL recovery model-test
calls share a maximum 90-second actual-time envelope, with an initial allocation
of at most 60 seconds. Fast deterministic tests remain usable even when model
time is insufficient. Main total task deadline, baseline and final scoring are
unchanged. These bounds are engineering policies, not claims of correct model
semantics or guaranteed performance on every difficult task.

Validation: 201 local tests passed; three opt-in local Vivado tests were also
executed separately and passed (positive-edge driver, negative-edge driver, and
detection of an intentionally incorrect update). These are generic fixture
designs, not model-generated competition answers. 75 selected legacy tests and
11 subtests passed; three pre-existing legacy-policy cases were deselected.
Coverage includes invalid/self-referential oracles, clock ownership, overflow,
unknown initialization, unsupported interfaces, compiler-before-review ordering,
independent adjudication, same-source audit reuse and the shared time envelope.
Source archive checksum verification passed (100 files). No live-model task
rerun, cloud upload/service restart, commit or push was performed.

### 2026-10-17: unavailable tests must not replace the design

The live run exposed a correct initial arithmetic candidate replaced by an
incorrect independently regenerated candidate after the model supplied an invalid
oracle and subsequent test recovery failed. Removed the verification-unavailable
design-regeneration branch. Test recovery remains bounded; exhaustion preserves
the current best candidate and explicitly reports behavior_unverified, not pass.
Executed, corroborated functional counterexamples still authorize RTL repair.
Equal stage evidence or equal mismatch counts on the same suite no longer prefer
a newer candidate. Strictly improved comparable evidence can still select it.

Scenario scheduling now has behavior-neutral normalization: clockless settled
steps default to settled/0, including redundant count=1; clocked steps require an
explicit phase and may omit the default count. No input, expected output, clocked
phase or oracle value is inferred or corrected. Original responses and scheduling
normalizations are recorded. Disputed or wrong model expectations remain rejected
tests, never evidence that the DUT is wrong. No task-ID or arithmetic-answer rule
was added. Local regressions cover preservation of a correct initial candidate,
unavailable/invalid tests despite spare budget, evidence ties, valid functional
repair, and neutral scheduling. Cloud jobs and source were not modified.

### 2026-10-17: evidence ordering and representation recovery after run5

Candidate ranking now uses contiguous PASSED tool stages, rather than the name
of the attempted/failed stage. Static validation participates in structural
progress. A shared structural scope uses the configured public task, interface,
tool paths and verification settings; it no longer changes because one candidate
failed before producing toolchain metadata. This allows a repaired compile or
elaboration failure to advance even if the model test changed. Equal evidence
still preserves the incumbent. Replaying saved run5 evaluations for 137, 140,
146 and 150 now selects the structurally repaired candidate; this does not
establish that those repaired candidates satisfy the full functional contract.

Semantic IR validation resolves constant output bit/part selects against public
index ranges, checks disjoint full coverage, deduplicates identical input rows,
and recognizes public sampling clocks separately from data control conditions.
Conflicting duplicates, invalid indices, uncovered bits and reset contradictions
remain errors. Explicit wildcard rows are expanded losslessly for state-specific
semantic review; an exact duplicate of the dedicated reset row is removed.
The prior narrative-only wildcard prohibition was removed. State-card format or
truncation failures now share the existing independent public-spec generation
recovery used by compact JSON plans, within the same total deadline. Failed-card
content and partial reasoning are not supplied to independent generation.
Confirmed semantic objections and contract conflicts cannot use that fallback.

Public test scenarios accept bounded fixed-width integer/hex/binary patterns,
including width-checked two's-complement encoding, signed ports, constant public
index ranges and widths through 4096 bits. The driver retains original public
ranges. Missing nonbehavioral trace labels/limitations are supplied by the
framework. Mechanical retry feedback asks for local representation repairs.
No stimuli or expected behavior are inferred from these conversions.

When independent public derivation disagrees with a rejected proposed oracle,
complete answers with valid public clauses may produce a SEPARATE advisory
scenario/test artifact. Original scenarios and expected values are retained.
No additional model call is introduced for this handoff. Executed failure and
the existing counterexample corroboration are still required before functional
RTL repair; independent model values alone are not authoritative or a pass.
Unknown, incomplete, ungrounded and out-of-width answers cannot be promoted.

Generation and repair share concise completeness guidance for repeated logic,
state encoding capacity, declaration placement and full affected-domain repair.
Explicit omission placeholders and constant enum encoding errors receive static
diagnostics; scripts never fill in missing behavior. Initial model-test work is
deferred when static errors already require RTL correction. Existing bounded
fallback handles explicit incomplete output, without replaying partial thoughts.

Validation includes generic renamed/indexed/width-varied fixtures, preservation
of real contract failures, same-config structural-key consistency, state-card
format-only versus semantic-conflict routing, separate independent oracle
artifacts, and failure repair regression. Six actual local Vivado integration
checks passed, including wide signed vectors, noncanonical ranges and injected
wrong designs. Selected legacy checks found two tests requiring superseded
policies (prefer newest on ties; regenerate when tests are unknown); other
selected checks passed. No live-model benchmark rerun, cloud upload, service
restart, commit or push was performed. The 18 regressed tasks still require
live-model verification, plus regression of the ten newly solved tasks.

### 2026-10-17: official inference/budget configuration

Pinned official reference documents and unmodified baseline to rtlagent2026
f7a8bd465c2a820e006c7a00ecc7df468974635b. The official baseline SHA-256 is
17aaa609d4dbd36a94d1390e39f769394448f8588f3ccdd2bd37db9e34ed05e2;
max_tokens is 16384 and request timeout is 840 seconds. Both packaging paths
verify those exact bytes. Its generation settings come from manifest.json.

The same manifest now declares reasoning_effort=low. Every real Agent HTTP
request uses these settings, including planner/reviewer/recovery calls that
previously requested higher efforts. Requested and actual settings are recorded.
Adaptive routing and bounded tool/retry policies still operate. low is not
reasoning-off, and its quality effect versus the previous default-medium
baseline must be measured; historical scores cannot be reused as current gain.

The active official profile and development GPT profile use a 900-second total
ceiling. Request deadlines and finalization reserves still bound individual
tasks. Agent output remains independently bounded; it is not expanded to 16384.
Service context defaults to 24576, with a startup guard against a baseline
output-plus-prompt budget that cannot fit. Existing vLLM metadata reporting an
old smaller context will not be accepted by the startup readiness check.
Changing local source does not restart an already running cloud model server;
the new context and 32GB peak VRAM need a cloud restart and measurement.

EDA scratch defaults to /var/tmp/eda, helper scratch to /var/tmp, and OMP threads
to 16. Explicit environment overrides remain supported. The upload command
prints the new defaults explicitly to avoid inheriting old interactive-shell
values. Streaming Agent grading defaults/caps at three workers, reserving one
EDA slot for the solver; grade-only/baseline grading caps at four. No cloud jobs
were modified. Baseline and Agent must be rerun in one controlled environment.

Validation: 261 local tests passed (six opt-in EDA tests skipped in this run).
Tests check actual HTTP payloads for all requested effort levels, official
baseline constants/hash/settings, 900-second defaults and smaller deadlines,
service context overrides and detection of an old server context. Source-only
archive verification passed for 100 files and official-layout export passed.
