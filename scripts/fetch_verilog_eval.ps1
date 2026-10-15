param(
    [string]$Destination = "$PSScriptRoot\..\external"
)

$ErrorActionPreference = "Stop"
$Revision = "c498220d0a52248f8e3fdffe279075215bde2da6"
$ArchiveUrl = "https://github.com/NVlabs/verilog-eval/archive/$Revision.zip"
$Destination = [System.IO.Path]::GetFullPath($Destination)
$ZipPath = Join-Path $Destination "verilog-eval-$Revision.zip"
$ExtractRoot = Join-Path $Destination "verilog-eval-$Revision"

New-Item -ItemType Directory -Force -Path $Destination | Out-Null
if (-not (Test-Path -LiteralPath $ZipPath)) {
    Invoke-WebRequest -Uri $ArchiveUrl -OutFile $ZipPath
}
if (-not (Test-Path -LiteralPath $ExtractRoot)) {
    Expand-Archive -LiteralPath $ZipPath -DestinationPath $Destination -Force
}

Write-Output (Join-Path $ExtractRoot "dataset_spec-to-rtl")
