param(
    [string]$VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin",
    [string]$OutputDirectory = "",
    [switch]$InspectOnly
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $projectRoot ("runs\development\vivado_preflight\" + (Get-Date -Format "yyyyMMdd_HHmmss_fff"))
}
$env:PYTHONPATH = Join-Path $projectRoot "agent"
$env:PYTHONUTF8 = "1"
$env:VIVADO_BIN_DIR = $VivadoBinDir
$env:XILINX_VIVADO = Split-Path -Parent $VivadoBinDir
$checkArgs = @("-3.11", "-m", "fpga_agent.vivado_preflight", "--vivado-bin-dir", $VivadoBinDir,
               "--expected-version", "2026.1")
if ($InspectOnly) { $checkArgs += "--inspect-only" }
if ($OutputDirectory) { $checkArgs += @("--out", $OutputDirectory) }
& py @checkArgs
if ($LASTEXITCODE -ne 0) { throw "Vivado 2026.1 preflight failed; inspect the printed evidence path." }
