param(
    [string]$OutputDirectory = "",
    [string]$BaseUrl = "http://127.0.0.1:8000/v1",
    [string]$Model = "gpt-oss-20b",
    [string]$VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin",
    [switch]$ListOnly
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $ProjectRoot "agent"
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $ProjectRoot "runs\archive\agent\gptoss20b_baseline_failures_vivado2026_1"
}
if (-not [System.IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path $ProjectRoot $OutputDirectory
}
$SelectionFile = Join-Path $OutputDirectory "baseline_failure_selection.json"

# Freeze the latest result per task, not the best historical result.
# Read only grades and source paths; private oracle feedback is not supplied to the Agent.
if (Test-Path -LiteralPath $SelectionFile) {
    $Selection = Get-Content -LiteralPath $SelectionFile -Raw | ConvertFrom-Json
    $Selected = @($Selection.tasks)
} else {
    $Latest = @{}
    Get-ChildItem (Join-Path $ProjectRoot "runs\archive\baseline") -Directory |
        Sort-Object Name | ForEach-Object {
            $ResultsDirectory = Join-Path $_.FullName "results"
            if (Test-Path -LiteralPath $ResultsDirectory) {
                Get-ChildItem $ResultsDirectory -Filter "baseline.*.s0.json" | ForEach-Object {
                    $Result = Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json
                    if ($Result.verdict -notin @("L0", "L1", "L2", "L3")) {
                        throw "Unresolved grading error in $($_.FullName); inspect it before selection."
                    }
                    $Latest[$Result.task_id] = [pscustomobject]@{
                        task_id = $Result.task_id
                        baseline_verdict = $Result.verdict
                        baseline_result = $_.FullName
                    }
                }
            }
        }
    if ($Latest.Count -eq 0) { throw "No official baseline results found." }
    $Selected = @($Latest.Values | Where-Object { $_.baseline_verdict -ne "L3" } | Sort-Object task_id)
    $Selection = [ordered]@{
        policy = "latest result per task; all non-L3 tasks; frozen on first run"
        baseline_task_count = $Latest.Count
        tasks = $Selected
    }
}
if ($Selected.Count -eq 0) { throw "No baseline failures to run." }
$DatasetDirectory = Get-ChildItem (Join-Path $ProjectRoot "external\archive") -Directory |
    ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
    Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $DatasetDirectory) { throw "Dataset not found under external\archive." }
foreach ($Task in $Selected) {
    if (-not (Test-Path -LiteralPath (Join-Path $DatasetDirectory "$($Task.task_id)_prompt.txt"))) {
        throw "Missing public prompt for $($Task.task_id)."
    }
}
Write-Host "Agent only: $($Selected.Count) baseline non-L3 tasks."
$Selected | Group-Object baseline_verdict | ForEach-Object { Write-Host "  $($_.Name): $($_.Count)" }
Write-Host "Output: $OutputDirectory"
if ($ListOnly) {
    $Selected | ForEach-Object { Write-Host "$($_.task_id): $($_.baseline_verdict)" }
    Write-Host "List only: no files written, model calls or Vivado jobs started."
    exit 0
}

. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$Models = Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/models" -TimeoutSec 15
if ($Model -notin @($Models.data.id)) { throw "Expected model '$Model' not found at $BaseUrl." }
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
if (-not (Test-Path -LiteralPath $SelectionFile)) {
    $Selection | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $SelectionFile -Encoding UTF8
}
$BenchmarkArgs = @(
    "-3.11", "-m", "fpga_agent.cli", "benchmark",
    "--dataset-dir", $DatasetDirectory, "--out", $OutputDirectory,
    "--model", $Model, "--mode", "agent", "--base-url", $BaseUrl,
    "--vivado-bin-dir", $VivadoBinDir,
    "--max-rounds", "4", "--total-timeout", "3600",
    "--compile-timeout", "180", "--simulation-timeout", "180", "--synthesis-timeout", "600",
    "--model-timeout", "1800", "--max-tokens", "8192",
    "--temperature", "0", "--top-p", "1", "--seed", "0",
    "--reasoning-effort", "low", "--reasoning-mode", "adaptive",
    "--planning-effort", "high", "--planning-max-tokens", "2048", "--planning-timeout", "600",
    "--self-test-max-tokens", "8192", "--self-test-timeout", "600"
)
foreach ($Task in $Selected) { $BenchmarkArgs += @("--task-id", $Task.task_id) }
Write-Host "Keep the SSH tunnel open. Run the same command again to resume interrupted jobs."
Write-Host "Agent has a larger repair/time budget than the official single-call baseline."
Push-Location $ProjectRoot
try { & py @BenchmarkArgs; $RunExitCode = $LASTEXITCODE } finally { Pop-Location }
exit $RunExitCode
