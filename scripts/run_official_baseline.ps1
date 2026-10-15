param(
    [string]$DatasetDir = "",
    [string]$RunDir = "",
    [string]$VivadoBinDir = "",
    [string]$BaseUrl = "http://127.0.0.1:8000/v1",
    [string]$Model = "gpt-oss-20b",
    [string[]]$TaskIds = @(),
    [switch]$ScoreOnly
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$env:PYTHONPATH = Join-Path $projectRoot "agent"
$env:PYTHONUTF8 = "1"

if (-not $DatasetDir) {
    $archiveRoot = Join-Path $projectRoot "external\archive"
    $DatasetDir = Get-ChildItem -LiteralPath $archiveRoot -Directory |
        ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
}
if (-not $DatasetDir) { throw "Dataset not found: dataset_spec-to-rtl" }
if ($ScoreOnly -and -not $RunDir) { throw "ScoreOnly requires the existing RunDir." }
if (-not $RunDir) {
    $runStamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $modelLabel = $Model -replace '[^a-zA-Z0-9_-]', '_'
    $runCategory = if ($Model -eq "qwen3-14b-awq") { "runs\awq\baseline" } elseif ($Model -eq "gpt-oss-20b") { "runs\gptoss\baseline" } else { "runs\archive\baseline" }
    $RunDir = Join-Path $projectRoot "$runCategory\${modelLabel}_$runStamp"
}

$runnerArgs = @(
    "-3.11", "-m", "fpga_agent.official_baseline",
    "--dataset-dir", $DatasetDir,
    "--out", $RunDir,
    "--vivado-bin-dir", $VivadoBinDir,
    "--base-url", $BaseUrl,
    "--model", $Model
)
foreach ($taskId in $TaskIds) { $runnerArgs += @("--task-id", $taskId) }
if ($ScoreOnly) { $runnerArgs += "--score-only" }

& py @runnerArgs
if ($LASTEXITCODE -ne 0) {
    throw "Run finished with an error. Inspect its score.json, task results, and logs."
}
