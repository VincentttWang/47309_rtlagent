# Official alignment, 2026-10-15

Pinned source: https://gitee.com/Vickyiii/rtlagent2026 at
`9df176717fec16751d02f4fb5c67dbd40a22fc15`.

## Historical GPT-OSS baseline

Reading saved scores without regenerating, grading, or modifying any result:
take the last available record per task in chronological run-directory order
under `runs/archive/baseline/gptoss20b_*`.

| Scope | L0 | L1 | L2 | L3 | Weighted score |
| --- | ---: | ---: | ---: | ---: | ---: |
| First completed 156-task run, 20261001_235238 | 74 | 8 | 0 | 74 | 0.4846 |
| Latest recorded outcome per task, 156 tasks | 27 | 24 | 0 | 105 | 0.703846 |

The latter merges different dates and Vivado 2025.2/2026.1 and uses the old
baseline source. It is historical development evidence, not a current paired
run, a five-sample estimate, or proof of current Agent gains. It does not take
the best outcome per task. Current official 145-task filtering was not applied.

## Implemented alignment

- Unmodified updated baseline, normalized-gain score and pinned checksums.
- Official files use exact upstream Git blob LF bytes; Windows checkout CRLF
  hashes from older development runs are kept only as historical metadata.
- Full unchanged official Linux self-test kit, with a separate project wrapper.
- HTTP 202 job submission, authenticated job lookup, nonce deduplication,
  conflicting-nonce rejection, serial execution, and queue-inclusive deadlines.
- Empty completed results after task failure; the queue continues to later jobs.
- Idempotent resident startup with separate sessions and readiness checks.
- Linux subreaper and task-group cleanup; tool local timeout stays scoped to
  that tool's subtree. Official tools inherit their task's process group.
- 30 GiB default vLLM allocation budget derived from detected card size; reject
  explicit GPU fractions exceeding the allocation budget.
- `<team_number>_rtlagent` export, including official team identifiers such as
  T042; no runtime outputs, datasets, private fixtures, weights or credentials.

The current AWQ solving prompts, planning/review policies and development
sampling budgets are unchanged by this alignment. GPU memory allocation and
HTTP timing behavior intentionally change. No GPT-OSS switch was performed.
Historical records and development Git tracking are preserved; submit the
exported package to the required private Gitee repository, not the entire
development checkout with its tracked run outputs.

## Still requires target validation

Pin the official base image and model source/revision; build the exported image;
run with no outbound network; measure actual total/peak VRAM; verify AWQ kernels
and Vivado 2026.1 licensing on the target card; run paired Agent/baseline samples
and a long HTTP soak. Allocation budgeting is not a measurement of actual peak.
The 360-second historical entry default is not an announced official time limit;
remote requests supply the actual deadline.

## Validation performed

Offline tests cover asynchronous HTTP, authentication, nonce identity, serial
execution, expiry, failure recovery, sampling/gain rules, hashes, and export.
The worker is also tested with 200 independent nonces for the same task.
Linux/WSL smoke tests execute the actual baseline shell entry against a fake
loopback model, verify its self-hash, reap orphan task children, preserve an
unrelated process, recover from a tool timeout, and launch fake resident services
twice to verify readiness, separate sessions and startup idempotency.
No real model or Vivado was run during this alignment.

Final offline regression: **556 tests and 180 subtests passed**. Linux smoke
completed successfully on local WSL Ubuntu. Canonical upstream Git blob hashes
were checked independently for all ten vendored self-test files.

Freeze: 2026-10-31 10:00 Asia/Shanghai. Report submission: 2026-11-04 18:00.
