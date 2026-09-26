# ============================================================
#  FPGA_SocChina_2026 - High-Reliability Batch Evaluator
# ============================================================
param (
    [string]$Mode = "baseline",
    [int]$Limit = 0,
    [int]$Workers = 1,
    [switch]$SkipSynth
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AgentDir = Join-Path $ScriptDir "agent"
$PythonExe = "C:\Users\14437\.conda\envs\fpga-agent\python.exe"

Set-Location $AgentDir

$argsList = @("tools\evaluate_batch_resumable.py", "--mode", $Mode)
if ($Limit -gt 0) {
    $argsList += @("--limit", $Limit)
}
if ($Workers -gt 1) {
    $argsList += @("--workers", $Workers)
}
if ($SkipSynth) {
    $argsList += "--skip-synth"
}

Write-Host "[*] Launching Vivado offline batch evaluation..." -ForegroundColor Cyan
Write-Host "    Mode: $Mode | Limit: $(if ($Limit -eq 0) {'ALL'} else {$Limit}) | Workers: $Workers" -ForegroundColor Cyan
& $PythonExe $argsList

