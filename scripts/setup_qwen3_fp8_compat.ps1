param(
    [string]$HostAlias = "amd-fpga-cloud",
    [switch]$Start
)
$ErrorActionPreference = "Stop"
$Destination = "/workspace/compat/rdna3_fp8"
& ssh -o BatchMode=yes -o ConnectTimeout=10 $HostAlias "mkdir -p $Destination"
if ($LASTEXITCODE -ne 0) { throw "SSH connection failed." }
$Files = @("rdna3_fp8.py", "sitecustomize.py", "probe_fp8.py", "start_qwen3_14b_fp8.sh") |
    ForEach-Object { Join-Path $PSScriptRoot "cloud_compat\$_" }
& scp @Files "${HostAlias}:$Destination/"
if ($LASTEXITCODE -ne 0) { throw "Compatibility script upload failed." }
if ($Start) {
    & ssh -o BatchMode=yes -o ConnectTimeout=10 $HostAlias "bash $Destination/start_qwen3_14b_fp8.sh"
    if ($LASTEXITCODE -ne 0) { throw "Launch request failed; inspect remote output." }
} else {
    Write-Host "Uploaded. Cloud launch: bash $Destination/start_qwen3_14b_fp8.sh"
}
