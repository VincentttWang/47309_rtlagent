param(
    [string]$ModelName = "gpt-oss-20b-rtl-8k"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Modelfile = Join-Path $ProjectRoot "models\gpt-oss-20b-rtl-8k.Modelfile"

if (-not (Test-Path -LiteralPath $Modelfile)) {
    throw "GPT-OSS Modelfile is missing: $Modelfile"
}

& ollama create $ModelName -f $Modelfile
if ($LASTEXITCODE -ne 0) {
    throw "Ollama could not create model '$ModelName'. Confirm that 'gpt-oss:20b' is installed with 'ollama list'."
}

& ollama show $ModelName
if ($LASTEXITCODE -ne 0) {
    throw "Model '$ModelName' was created but could not be inspected."
}

Write-Host "GPT-OSS RTL model is ready: $ModelName"
