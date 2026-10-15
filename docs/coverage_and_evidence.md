# Coverage and candidate evidence (2026-10-14)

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
