param(
    [ValidateSet("baseline", "agent", "both")]
    [string]$Mode = "agent",
    [ValidateRange(0, 156)]
    [int]$Tasks = 10,
    [ValidateSet("off", "adaptive", "always")]
    [string]$ReasoningMode = "adaptive",
    [ValidateSet("none", "low", "medium", "high")]
    [string]$PlanningEffort = "high",
    [ValidateRange(32, 2048)]
    [int]$PlanningMaxTokens = 2048,
    [ValidateRange(10, 1200)]
    [int]$PlanningTimeout = 600,
    [ValidateRange(1, 6)]
    [int]$MaxRounds = 4,
    [ValidateRange(300, 7200)]
    [int]$TotalTimeout = 3600,
    [ValidateRange(120, 1800)]
    [int]$ModelTimeout = 1800,
    [ValidateRange(512, 8192)]
    [int]$MaxTokens = 4096,
    [string]$VivadoBinDir = $env:VIVADO_BIN_DIR,
    [string]$OutputDirectory = "",
    [switch]$RerunFailed
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $ProjectRoot "agent"

$DatasetDirectory = Get-ChildItem (Join-Path $ProjectRoot "external\archive") -Directory |
    ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
    Where-Object { Test-Path -LiteralPath $_ } |
    Select-Object -First 1
if (-not $DatasetDirectory) {
    throw "VerilogEval dataset_spec-to-rtl was not found under external\archive. Run scripts\fetch_verilog_eval.ps1 -Destination external\archive first."
}
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir

if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $ProjectRoot "runs\archive\agent\qwen3_8b_8k_${ReasoningMode}_${PlanningEffort}_${MaxTokens}out_dev"
}

$Arguments = @(
    "-3.11", "-m", "fpga_agent.cli", "benchmark",
    "--dataset-dir", $DatasetDirectory,
    "--out", $OutputDirectory,
    "--model", "qwen3-8b-rtl-8k",
    "--mode", $Mode,
    "--tasks", [string]$Tasks,
    "--base-url", "http://127.0.0.1:11434/v1",
    "--vivado-bin-dir", $VivadoBinDir,
    "--max-rounds", [string]$MaxRounds,
    "--total-timeout", [string]$TotalTimeout,
    "--compile-timeout", "180",
    "--simulation-timeout", "180",
    "--synthesis-timeout", "600",
    "--temperature", "0",
    "--top-p", "0.01",
    "--max-tokens", [string]$MaxTokens,
    "--seed", "0",
    "--reasoning-effort", "none",
    "--reasoning-mode", $ReasoningMode,
    "--planning-effort", $PlanningEffort,
    "--planning-max-tokens", [string]$PlanningMaxTokens,
    "--planning-timeout", [string]$PlanningTimeout,
    "--complexity-threshold", "2",
    "--model-timeout", [string]$ModelTimeout
)
if ($RerunFailed) {
    $Arguments += "--rerun-failed"
}

Write-Host "Benchmark output: $OutputDirectory"
Write-Host "Reasoning: $ReasoningMode (think-plan: $PlanningEffort / $PlanningMaxTokens tokens; cached on duplicate retry)"
Write-Host "Accuracy budget: $MaxRounds rounds / agent ${TotalTimeout}s / model call ${ModelTimeout}s / no-think RTL $MaxTokens tokens"
Write-Host "Press Ctrl+C to stop safely; run this same command again to resume."
try {
    $OllamaTags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
} catch {
    throw "Ollama is not reachable at 127.0.0.1:11434. Start the Ollama app, confirm 'ollama list' works, then rerun this script."
}
$AvailableModels = @($OllamaTags.models | ForEach-Object { $_.name })
if ("qwen3-8b-rtl-8k" -notin $AvailableModels -and "qwen3-8b-rtl-8k:latest" -notin $AvailableModels) {
    throw "Model 'qwen3-8b-rtl-8k' is not available in Ollama. Available models: $($AvailableModels -join ', ')"
}
Write-Host "Ollama preflight: OK (qwen3-8b-rtl-8k)"
& py @Arguments
exit $LASTEXITCODE
