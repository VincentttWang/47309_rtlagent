param(
    [string]$DatasetDir = "",
    [string]$BaseUrl = "http://127.0.0.1:8000/v1",
    [string]$VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin",
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$env:PYTHONPATH = Join-Path $projectRoot "agent"
$env:PYTHONUTF8 = "1"

& py -3.11 -c "from fpga_agent.official_baseline import verify_official_files; verify_official_files(); print('Official baseline files verified.')"
if ($LASTEXITCODE -ne 0) { throw "Official baseline verification failed." }

if (-not $DatasetDir) {
    $DatasetDir = Get-ChildItem -LiteralPath (Join-Path $projectRoot "external\archive") -Directory |
        ForEach-Object { Join-Path $_.FullName "dataset_spec-to-rtl" } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Container } |
        Select-Object -First 1
}
if (-not $DatasetDir) { throw "Dataset not found." }
$taskIds = @(
    Get-ChildItem -LiteralPath $DatasetDir -Filter "*_prompt.txt" -File |
        Where-Object {
            if ($_.Name -match '^Prob(\d{3})_') {
                $number = [int]$Matches[1]
                $number -ge 80 -and $number -le 156
            } else { $false }
        } |
        Sort-Object Name |
        ForEach-Object { $_.Name -replace '_prompt\.txt$', '' }
)
$numbers = @($taskIds | ForEach-Object { [int]($_.Substring(4, 3)) })
if ($taskIds.Count -ne 77 -or @($numbers | Select-Object -Unique).Count -ne 77) {
    throw "Expected exactly 77 distinct tasks numbered 80 through 156."
}
foreach ($taskId in $taskIds) {
    foreach ($suffix in @("_ref.sv", "_test.sv")) {
        if (-not (Test-Path -LiteralPath (Join-Path $DatasetDir "$taskId$suffix") -PathType Leaf)) {
            throw "Missing fixture: $taskId$suffix"
        }
    }
}

$models = Invoke-RestMethod -Uri ($BaseUrl.TrimEnd('/') + "/models") -TimeoutSec 15
if ("qwen3-14b-awq" -notin @($models.data.id)) {
    throw "Expected qwen3-14b-awq. Check the cloud service and local SSH tunnel."
}
Write-Host "Model: qwen3-14b-awq; tasks: $($taskIds.Count); Vivado: $VivadoBinDir"
Write-Host "First: $($taskIds[0]); last: $($taskIds[-1])"
Write-Host "Official defaults: temperature=0, top_p=1, max_tokens=8192, timeout=300s. No thinking override."
if ($CheckOnly) { return }

$runDir = Join-Path $projectRoot ("runs\awq\baseline\qwen3_14b_awq_from80_" + (Get-Date -Format "yyyyMMdd_HHmmss_fff"))
& (Join-Path $PSScriptRoot "run_official_baseline.ps1") `
    -DatasetDir $DatasetDir -TaskIds $taskIds -RunDir $runDir `
    -Model "qwen3-14b-awq" -BaseUrl $BaseUrl -VivadoBinDir $VivadoBinDir
