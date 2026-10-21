param(
    [string]$HostAlias = "amd-fpga-cloud",
    [string]$ReleaseName = "gptoss_20261016_164859_a8636bbc",
    [string]$Tasks = "31,35,37,38,40"
)
$ErrorActionPreference = "Stop"
if ($ReleaseName -notmatch '^[a-zA-Z0-9_-]+$') { throw "Invalid ReleaseName." }
if ($Tasks -ne 'all' -and $Tasks -notmatch '^\d+(,\d+)*$') { throw "Tasks must be all or comma-separated task numbers." }
$taskArguments = if ($Tasks -eq 'all') { '--all' } else { '--tasks ' + ($Tasks -replace ',', ' ') }
$uploadName = "$ReleaseName-upload-" + [guid]::NewGuid().ToString('N')
$archive = Join-Path $env:TEMP "$uploadName.tar.gz"
$remoteArchive = "/tmp/$uploadName.tar.gz"
$remoteCode = "/workspace/WYH_FPGA_SocChina/$ReleaseName"
# Refuse active testing before overwriting source. Never kills any process.
# Avoid embedded double-quoted messages: Windows PowerShell 5.1 strips those
# quotes in native arguments, so a semicolon in a message becomes shell code.
$idleCheck = 'if ! command -v pgrep >/dev/null; then echo Cannot_check_active_jobs--upload_stopped. >&2; exit 1; fi; if pgrep -f ''[a]uto_agent_pipeline.py|scripts/[b]ench.py|[r]un_batch_baseline.py|[w]atch_and_grade.py|[g]rade_solutions.py|fpga_agent[.]official_entry'' >/dev/null; then echo Generation_or_grading_is_running--finish_it_before_overwriting_code. >&2; exit 1; fi'
& ssh.exe $HostAlias $idleCheck
if ($LASTEXITCODE -ne 0) { throw "Active-job check failed; no files uploaded or overwritten." }
& py -3.11 (Join-Path $PSScriptRoot 'package_cloud_test.py') --out $archive
if ($LASTEXITCODE -ne 0) { throw "Packaging failed; no upload attempted." }
& scp.exe $archive "${HostAlias}:$remoteArchive"
if ($LASTEXITCODE -ne 0) { throw "Upload failed; no remote code extraction attempted." }
# Only update this existing, resolved code directory. Old runs/weights are not packaged.
$targetCheck = 'test -d ''TARGET'' && test "$(readlink -f ''TARGET'')" = ''TARGET'''
$targetCheck = $targetCheck.Replace('TARGET', $remoteCode)
$obsolete = @('agent/fpga_agent/public_rotation_tests.py', 'auto_agent_pipeline.py', 'scripts/run_agent_after_baseline.sh', 'scripts/run_batch_baseline.py', 'scripts/run_batch_baseline.sh', 'scripts/watch_and_grade.py')
$obsoletePaths = ($obsolete | ForEach-Object { "'$remoteCode/$_'" }) -join ' '
$deploy = "$targetCheck && tar --no-same-owner -xzf '$remoteArchive' -C '$remoteCode' && python3 '$remoteCode/scripts/package_cloud_test.py' --verify '$remoteCode' && rm -f -- $obsoletePaths"
& ssh.exe $HostAlias $deploy
if ($LASTEXITCODE -ne 0) { throw "Deployment or checksum check failed; do not start a run." }
Write-Host "Uploaded and verified. No service restarted and no test launched."
Write-Host "UPDATED_CODE_DIR=$remoteCode"
Write-Host "Run only after the old generation AND grading jobs have finished:"
$commands = @'
bash <<'BASH'
set -e
cd 'REMOTE_CODE'
export FPGA_DEADLINE_S=900 EDA_TMP=/var/tmp/eda AGENT_TMP=/var/tmp SELFTEST_TMP=/var/tmp MAX_MODEL_LEN=24576
source ./env.sh
out="$(python3 -c 'from pathlib import Path; from scripts.bench import allocate_run_directory; print(allocate_run_directory(Path("runs")))')"
nohup python3 -u scripts/bench.py --mode agent TASK_ARGUMENTS --grade --stream --workers 3 --tasks-dir /workspace/FPGA_SocChina_2026/tasks_veval --output-dir "$out" > "$out/pipeline.log" 2>&1 < /dev/null &
echo "Run output: $out"
tail -n 50 -f "$out/pipeline.log"
BASH
'@
Write-Host 'Results stay in this code directory under runs/run1, runs/run2, ...; old runs are never overwritten.'
Write-Host ($commands.Replace('REMOTE_CODE', $remoteCode).Replace('TASK_ARGUMENTS', $taskArguments))
