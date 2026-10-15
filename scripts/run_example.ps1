param(
    [ValidateSet("good", "compile_fail", "simulation_fail", "synthesis_fail")]
    [string]$Case = "good",
    [string]$VivadoBinDir = $env:VIVADO_BIN_DIR
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $ProjectRoot "agent"
. (Join-Path $PSScriptRoot "vivado_environment.ps1")
$VivadoBinDir = Resolve-ProjectVivadoBin -VivadoBinDir $VivadoBinDir

py -3.11 -m fpga_agent.cli verify `
    --rtl (Join-Path $ProjectRoot "examples\$Case\design.sv") `
    --tb (Join-Path $ProjectRoot "examples\$Case\tb.sv") `
    --top TopModule `
    --tb-top tb `
    --out (Join-Path $ProjectRoot "runs\development\examples\$Case") `
    --task-id $Case `
    --vivado-bin-dir $VivadoBinDir `
    --pass-marker TEST_PASS
