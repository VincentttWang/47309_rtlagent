# ============================================================
#  FPGA_SocChina_2026 - Local Vivado Runner (PowerShell)
# ============================================================
param (
    [string]$Problem = "Prob001_zero",
    [string]$Arg1 = "",
    [string]$Arg2 = "",
    [string]$Arg3 = ""
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AgentDir = Join-Path $ScriptDir "agent"
$PythonExe = "C:\Users\14437\.conda\envs\fpga-agent\python.exe"

if (-not (Test-Path $PythonExe)) {
    $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($PythonCmd) {
        $PythonExe = $PythonCmd.Source
    } else {
        Write-Error "Python not found in fpga-agent conda env or PATH."
        exit 1
    }
}

Set-Location $AgentDir

if ($Problem -eq "--check") {
    Write-Host "[*] Running local environment check..." -ForegroundColor Cyan
    & $PythonExe tools\check_local_env.py
    exit $LASTEXITCODE
}

if ($Problem -eq "--all") {
    Write-Host "[*] Starting evaluation for ALL problems (Vivado backend, repair 2 rounds)..." -ForegroundColor Cyan
    & $PythonExe -m agent.cli --all --verify --verify-backend vivado --repair 2 $Arg1 $Arg2 $Arg3
    exit $LASTEXITCODE
}

if ($Problem -eq "--limit") {
    Write-Host "[*] Starting evaluation with limit $Arg1 (Vivado backend, repair 2 rounds)..." -ForegroundColor Cyan
    & $PythonExe -m agent.cli --all --limit $Arg1 --verify --verify-backend vivado --repair 2 $Arg2 $Arg3
    exit $LASTEXITCODE
}

Write-Host "[*] Solving problem: $Problem (Vivado backend: compile + sim + synth)..." -ForegroundColor Green
& $PythonExe -m agent.cli --problem $Problem --verify --verify-backend vivado --repair 2 $Arg1 $Arg2 $Arg3
exit $LASTEXITCODE
