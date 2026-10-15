# Official baseline grading files

These are byte-identical files from
<https://gitee.com/Vickyiii/rtlagent2026>, commit
`9df176717fec16751d02f4fb5c67dbd40a22fc15`:

- `veval-judge`: `selftest/judge/veval-judge`
- `l3_synth.tcl`: `selftest/judge/l3_synth.tcl`
- `score.py`: `selftest/score.py`

Do not edit these files. The runner checks their SHA-256 hashes, as well as
the root `baseline.py` and `run_baseline.sh`, before starting.

`fpga_agent.official_baseline` adapts only process launching and Vivado version
discovery. The original judge still decides L0-L3, fixture/license failures,
simulation sample validity, and out-of-context synthesis. Its synthesis Tcl
and score aggregation run unchanged. Windows Vivado 2026.1 is a development
environment; using the official logic does not verify cross-version equality
with the competition's Linux Vivado 2026.1.

Baseline generation uses the original root `baseline.py` once per task. Inputs
contain only `prompt.txt`. The dataset reference/testbench are passed to the
local judge after generation and never enter model prompts or repairs.

Run on the local Windows host (the cloud vLLM service is reached through the
existing SSH port forward):

```powershell
cd E:\FPGA-Agent
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_official_baseline.ps1
```

By default, this generates and grades all dataset tasks, one sample each, in
a new `runs/official_baseline/gptoss20b_<timestamp>` directory. `score.json`
contains the baseline coefficient average and L0-L3 counts; `results.csv`
and `results/baseline.<task>.s0.json` contain per-task results. Infrastructure
failures are explicitly excluded, and partial runs are marked incomplete.
One sample per task is not a five-sample pass@5 measurement. No Agent or gain
score is produced.

The 2026-10-15 baseline now strips thinking sections before extracting RTL.
The score aggregator uses normalized gap gain, with 0.6 earning the full 40
gain points; negative gain earns zero and a perfect baseline earns full marks.
Environment failures remain excluded rather than reclassified as model failures.
The unchanged complete Linux harness is in `tools/official_selftest/`; invoke it
through `scripts/run_official_selftest.sh --tasks <converted> --samples 5` to
generate Agent and baseline together. This is distinct from merging old batches.

To grade previously generated files without calling a model, supply the run
directory that contains `outputs/<task>/solution.v`:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_official_baseline.ps1 -ScoreOnly -RunDir E:\FPGA-Agent\runs\official_baseline\your_existing_run
```
