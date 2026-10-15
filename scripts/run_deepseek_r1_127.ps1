param(
    [string]$BaseUrl = "http://127.0.0.1:8000/v1",
    [string]$Model = "deepseek-r1-0528-qwen3-8b",
    [string]$VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin",
    [string]$OutputDirectory = "",
    [switch]$ListOnly,
    [switch]$RerunFailed
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $ProjectRoot "agent"
$TaskId = "Prob127_lemmings1"
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $ProjectRoot "runs\archive\agent\ds_r1_0528_qwen3_8b_prob127_vivado2026_1"
}
if (-not [System.IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $ProjectRoot $OutputDirectory
}
$DatasetDirectory = Get-ChildItem (Join-Path $ProjectRoot "external\archive") -Directory |
    ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
    Where-Object { Test-Path -LiteralPath (Join-Path $_ "$($TaskId)_prompt.txt") } |
    Select-Object -First 1
if (-not $DatasetDirectory) { throw "Public prompt for $TaskId not found under external\archive." }

Write-Host "Agent only: $TaskId; model: $Model; endpoint: $BaseUrl"
Write-Host "Vivado: $VivadoBinDir"
Write-Host "Output: $OutputDirectory"
Write-Host "R1 uses native reasoning, not GPT low/medium/high effort controls."
if ($ListOnly) {
    Write-Host "List only: no files written, model calls or Vivado jobs started."
    exit 0
}
if ($Model -notmatch '(?i)(deepseek-r1|^ds-r1-)') {
    throw "Use a DeepSeek-R1 served name so the native reasoning adapter can recognize it."
}
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$Models = Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/models" -TimeoutSec 15
if ($Model -notin @($Models.data.id)) { throw "Expected model '$Model' not found at $BaseUrl." }

$BenchmarkArgs = @(
    "-3.11", "-m", "fpga_agent.cli", "benchmark",
    "--dataset-dir", $DatasetDirectory, "--out", $OutputDirectory,
    "--model", $Model, "--mode", "agent", "--task-id", $TaskId,
    "--base-url", $BaseUrl, "--vivado-bin-dir", $VivadoBinDir,
    "--max-rounds", "4", "--total-timeout", "3600",
    "--compile-timeout", "180", "--simulation-timeout", "180", "--synthesis-timeout", "600",
    "--model-timeout", "1800", "--max-tokens", "8192",
    "--temperature", "0.6", "--top-p", "0.95", "--seed", "0",
    "--reasoning-mode", "adaptive", "--planning-effort", "high",
    "--planning-max-tokens", "8192", "--planning-timeout", "600",
    "--self-test-max-tokens", "8192", "--self-test-timeout", "600"
)
if ($RerunFailed) { $BenchmarkArgs += "--rerun-failed" }
Write-Host "Keep the DS SSH tunnel open. Private grading runs only after Agent completion."
Push-Location $ProjectRoot
try { & py @BenchmarkArgs; $RunExitCode = $LASTEXITCODE } finally { Pop-Location }
exit $RunExitCode
