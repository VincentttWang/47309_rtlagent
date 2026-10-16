param(
    [string]$HostAlias = "amd-fpga-cloud",
    [string]$ReleaseName = ("gptoss_" + (Get-Date -Format "yyyyMMdd_HHmmss") + "_" + [guid]::NewGuid().ToString('N').Substring(0, 8))
)
$ErrorActionPreference = "Stop"
if ($ReleaseName -notmatch '^[a-zA-Z0-9_-]+$') { throw "Invalid ReleaseName." }
$projectRoot = Split-Path -Parent $PSScriptRoot
$archive = Join-Path $env:TEMP "$ReleaseName.tar.gz"
$remoteArchive = "/tmp/$ReleaseName.tar.gz"
$remoteCode = "/workspace/fpga_agent_releases/$ReleaseName"
& py -3.11 (Join-Path $PSScriptRoot 'package_cloud_test.py') --out $archive
if ($LASTEXITCODE -ne 0) { throw "Packaging failed; no upload attempted." }
& scp.exe $archive "${HostAlias}:$remoteArchive"
if ($LASTEXITCODE -ne 0) { throw "Upload failed; no remote code extraction attempted." }
# mkdir without -p on the release itself refuses any existing destination.
$deploy = "mkdir -p '/workspace/fpga_agent_releases' && mkdir '$remoteCode' && tar --no-same-owner -xzf '$remoteArchive' -C '$remoteCode' && python3 '$remoteCode/scripts/package_cloud_test.py' --verify '$remoteCode'"
& ssh.exe $HostAlias $deploy
if ($LASTEXITCODE -ne 0) { throw "Deployment or checksum check failed; do not start a run." }
Write-Host "Uploaded and verified. No service restarted and no test launched."
Write-Host "NEW_CODE_DIR=$remoteCode"
Write-Host "Run only after the old generation AND grading jobs have finished:"
$outputDir = '/workspace/FPGA_SocChina_2026/runs/WYH_agent'
$launch = "cd '$remoteCode' && source ./env.sh && mkdir '$outputDir' && exec python3 -u scripts/bench.py --mode agent --all --grade --stream --tasks-dir '/workspace/FPGA_SocChina_2026/tasks_veval' --output-dir '$outputDir' --workers 8"
Write-Host "Uses the existing captain pipeline: generation and parallel grading overlap (8 workers)."
Write-Host "If $outputDir already exists, mkdir refuses it and the test does not start."
Write-Host "nohup bash -c `"$launch`" > '$remoteCode/launch.log' 2>&1 < /dev/null &"
Write-Host "tail -f '$remoteCode/launch.log'"
