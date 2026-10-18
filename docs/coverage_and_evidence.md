# Coverage and candidate evidence (2026-10-14)

## 2026-10-18: scoped verification loop and native frontend (supersedes acceptance details below)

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
