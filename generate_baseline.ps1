# ============================================================
#  FPGA_SocChina_2026 - Fast Batch Generation (Baseline)
# ============================================================
param (
    [int]$Concurrency = 8,
    [int]$Limit = 0
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AgentDir = Join-Path $ScriptDir "agent"
$PythonExe = "C:\Users\14437\.conda\envs\fpga-agent\python.exe"

Set-Location $AgentDir

$argsList = @("-m", "agent.cli", "--all", "--baseline", "--concurrency", $Concurrency)
if ($Limit -gt 0) {
    $argsList += @("--limit", $Limit)
}

Write-Host "[*] 启动云端大模型批量生成 (Baseline 模式, 并发度: $Concurrency)..." -ForegroundColor Cyan
& $PythonExe $argsList
