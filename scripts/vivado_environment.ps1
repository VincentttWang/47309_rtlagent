function Resolve-ProjectVivadoBin {
    param([string]$VivadoBinDir = "")
    if (-not $VivadoBinDir) { $VivadoBinDir = $env:VIVADO_BIN_DIR }
    if (-not $VivadoBinDir -and $env:XILINX_VIVADO) {
        $VivadoBinDir = Join-Path $env:XILINX_VIVADO "bin"
    }
    if (-not $VivadoBinDir) { $VivadoBinDir = "E:\xilinx\2026.1\Vivado\bin" }
    foreach ($tool in @("vivado", "xvlog", "xelab", "xsim")) {
        if (-not (Test-Path -LiteralPath (Join-Path $VivadoBinDir "$tool.bat") -PathType Leaf)) {
            throw "Missing $tool.bat under $VivadoBinDir. Pass -VivadoBinDir for a complete installation."
        }
    }
    return (Resolve-Path -LiteralPath $VivadoBinDir).Path
}
