# Pinned organiser self-test kit

Source: https://gitee.com/Vickyiii/rtlagent2026/tree/master/selftest

Revision: `9df176717fec16751d02f4fb5c67dbd40a22fc15` (2026-10-15).
Files copied without editing; upstream MIT license applies. Their checksums are
recorded in `upstream_checksums.json`. The separate wrapper
`scripts/run_official_selftest.sh` selects this project's root as `--agent`,
sets the local model backend, and preserves the organiser's fixed baseline.

Run on Linux/WSL with Vivado and local inference prepared:

```bash
python3 tools/official_selftest/veval_import.py --src /path/to/dataset_spec-to-rtl --out /tmp/rtl_tasks
bash scripts/run_official_selftest.sh --tasks /tmp/rtl_tasks --reference
bash scripts/run_official_selftest.sh --tasks /tmp/rtl_tasks --samples 5 --out /workspace/results/paired_run
```

The reference run is grading-environment validation, not an Agent input. Keep
reference/test assets outside the exported solution package. This kit is a
developer tool and is excluded from the submission exporter.

Do not source `env.sh.example` unchanged: it deliberately selects mock mode.
Its commented `GAIN_FULL_MARK=2.5` is an upstream stale comment; the current
score implementation and rules use **0.6**. Leave that variable unset.
The wrapper does not automatically remove the eleven flawed development tasks;
use a declared filtered task directory for the recommended 145-task report,
and state the denominator explicitly. This filtering is never a solver rule.
