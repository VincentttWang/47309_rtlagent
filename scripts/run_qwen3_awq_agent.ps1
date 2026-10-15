param(
    [string[]]$TaskIds = @("Prob127_lemmings1"),
    [string]$BaseUrl = "http://127.0.0.1:8000/v1",
    [string]$VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin",
    [string]$OutputDirectory = "",
    [switch]$CheckOnly
)
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$env:PYTHONPATH = Join-Path $projectRoot "agent"
$env:PYTHONUTF8 = "1"
$runtimeProfile = Get-Content -LiteralPath (Join-Path $projectRoot "model\runtime_profiles.json") -Raw | ConvertFrom-Json
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$dataset = Get-ChildItem -LiteralPath (Join-Path $projectRoot "external\archive") -Directory |
    ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Container } |
    Select-Object -First 1
if (-not $dataset) { throw "Dataset not found." }
foreach ($taskId in $TaskIds) {
    if (-not (Test-Path -LiteralPath (Join-Path $dataset "$($taskId)_prompt.txt") -PathType Leaf)) {
        throw "Public prompt not found: $taskId"
    }
}
$models = Invoke-RestMethod -Uri ($BaseUrl.TrimEnd('/') + "/models") -TimeoutSec 15
if ("qwen3-14b-awq" -notin @($models.data.id)) { throw "qwen3-14b-awq is not reachable through the local tunnel." }
Write-Host "Agent: qwen3-14b-awq; Vivado 2026.1; tasks: $($TaskIds -join ', ')"
Write-Host "Hybrid public reading and adaptive planning; public checks and repair; private grading only after Agent completion."
if ($CheckOnly) { return }
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $projectRoot ("runs\awq\agent\qwen3_14b_awq_agent_" + (Get-Date -Format "yyyyMMdd_HHmmss_fff"))
}
$benchmarkArgs = @(
    "-3.11", "-m", "fpga_agent.cli", "benchmark",
    "--dataset-dir", $dataset, "--out", $OutputDirectory,
    "--model", $runtimeProfile.alternatives.awq.model.served_name, "--mode", "agent",
    "--base-url", $BaseUrl, "--vivado-bin-dir", $VivadoBinDir
)
$benchmarkArgs += @($runtimeProfile.development_awq.cli_args)
foreach ($taskId in $TaskIds) { $benchmarkArgs += @("--task-id", $taskId) }
Write-Host "Output: $OutputDirectory"
& py @benchmarkArgs
if ($LASTEXITCODE -ne 0) { throw "Agent run returned an error; inspect the output directory." }
