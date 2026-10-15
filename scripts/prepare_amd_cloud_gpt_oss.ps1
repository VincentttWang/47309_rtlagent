<##
Prepare a new AMD Radeon Cloud instance for GPT-OSS 20B inference.

Run this script in a LOCAL Windows PowerShell window after updating the
amd-fpga-cloud SSH alias for the new instance. It does not start vLLM and it
does not run a benchmark.

The model download keeps only the Hugging Face root weights (about 13 GB) and
excludes the original/ and metal/ copies. The two small GPT-OSS Harmony
vocabularies are cached locally and uploaded to the instance, because the
cloud egress proxy may reject the Azure Blob URLs used by openai-harmony.
#>
param(
    [string]$HostAlias = "amd-fpga-cloud",
    [string]$ModelDirectory = "/workspace/models/gpt-oss-20b",
    [string]$TiktokenDirectory = "/workspace/tiktoken_encodings",
    [string]$ModelRevision = "6cee5e81ee83917806bbde320786a8fb61efebee"
)

$ErrorActionPreference = "Stop"
if ($ModelRevision -notmatch '^[a-fA-F0-9]{40}$') { throw "ModelRevision must be a full commit hash." }

foreach ($name in @("ssh.exe", "scp.exe", "curl.exe")) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "Required local command is unavailable: $name"
    }
}

$key = Join-Path $env:USERPROFILE ".ssh\id_ed25519"
if (-not (Test-Path -LiteralPath $key)) {
    throw "SSH private key was not found: $key"
}

$cacheDirectory = Join-Path $env:LOCALAPPDATA "FPGA-Agent\tiktoken-cache"
New-Item -ItemType Directory -Force -Path $cacheDirectory | Out-Null

$vocabFiles = @(
    @{
        Name = "o200k_base.tiktoken"
        Url = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
    },
    @{
        Name = "cl100k_base.tiktoken"
        Url = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
    }
)

Write-Host "Checking SSH login to $HostAlias ..."
& ssh.exe -o BatchMode=yes -o ConnectTimeout=15 $HostAlias "true"
if ($LASTEXITCODE -ne 0) {
    throw "SSH login failed. On a new instance, first run 'ssh $HostAlias' in local PowerShell, verify and accept its host key, then retry. Also check the IP and port in your SSH config."
}

foreach ($vocab in $vocabFiles) {
    $localFile = Join-Path $cacheDirectory $vocab.Name
    $bundledFile = Join-Path $PSScriptRoot "..\serve\tiktoken\$($vocab.Name)"
    $sources = Get-Content -Raw (Join-Path $PSScriptRoot "..\serve\tiktoken\sources.json") | ConvertFrom-Json
    $expectedHash = $sources.files.($vocab.Name).sha256
    if (-not $expectedHash) { throw "Missing vocabulary checksum: $($vocab.Name)" }
    if (Test-Path -LiteralPath $bundledFile) {
        if ((Get-FileHash -LiteralPath $bundledFile -Algorithm SHA256).Hash -ne $expectedHash) {
            throw "Bundled vocabulary checksum mismatch: $bundledFile"
        }
        Copy-Item -LiteralPath $bundledFile -Destination $localFile -Force
    }
    $previousDownload = Join-Path $env:TEMP $vocab.Name
    if (
        -not (Test-Path -LiteralPath $localFile) -and
        (Test-Path -LiteralPath $previousDownload) -and
        (Get-Item -LiteralPath $previousDownload).Length -ge 100KB
    ) {
        Copy-Item -LiteralPath $previousDownload -Destination $localFile
        Write-Host "Reusing earlier local download: $previousDownload"
    }
    if (-not (Test-Path -LiteralPath $localFile) -or (Get-Item -LiteralPath $localFile).Length -eq 0) {
        Write-Host "Downloading local Harmony vocabulary $($vocab.Name) ..."
        $partial = "$localFile.partial"
        & curl.exe --fail --location --retry 3 --output $partial $vocab.Url
        if ($LASTEXITCODE -ne 0) {
            throw "Could not download $($vocab.Name). Keep the partial file for inspection and retry later."
        }
        Move-Item -Force -LiteralPath $partial -Destination $localFile
    } else {
        Write-Host "Reusing cached vocabulary: $localFile"
    }
    if ((Get-Item -LiteralPath $localFile).Length -lt 100KB) {
        throw "Vocabulary file is unexpectedly small: $localFile"
    }
    if ((Get-FileHash -LiteralPath $localFile -Algorithm SHA256).Hash -ne $expectedHash) {
        throw "Vocabulary checksum mismatch: $localFile"
    }
}

$remotePrepare = @'
set -eu
model_dir="$1"
vocab_dir="$2"
revision="$3"
mkdir -p "$model_dir" "$vocab_dir"

# JupyterLab receives the platform proxy environment, while a plain SSH
# login often does not. Copy only proxy variables from PID 1 when available.
if [ -r /proc/1/environ ]; then
    while IFS= read -r -d '' kv; do
        case "$kv" in
            HTTP_PROXY=*|HTTPS_PROXY=*|NO_PROXY=*|http_proxy=*|https_proxy=*|no_proxy=*)
                export "$kv" ;;
        esac
    done < /proc/1/environ || true
fi

model_complete() {
    /opt/venv/bin/python -c 'import json, pathlib, sys; p=pathlib.Path(sys.argv[1]); i=p/"model.safetensors.index.json"; c=p/"config.json"; m=p/".cache/huggingface/download/config.json.metadata"; pinned=m.is_file() and m.read_text().splitlines()[0]==sys.argv[2]; shards=set(json.loads(i.read_text()).get("weight_map", {}).values()) if i.is_file() else set(); sys.exit(0 if pinned and c.is_file() and c.stat().st_size and shards and all((p/s).is_file() and (p/s).stat().st_size for s in shards) else 1)' "$model_dir" "$revision"
}

if ! model_complete; then
    echo "Downloading GPT-OSS 20B root weights (original/ and metal/ excluded) ..."
    model_config_url=/openai/gpt-oss-20b/resolve/$revision/config.json
    if curl -fsSIL --max-time 20 "https://huggingface.co$model_config_url" > /dev/null 2>&1; then
        endpoint=https://huggingface.co
    elif curl -fsSIL --max-time 20 "https://hf-mirror.com$model_config_url" > /dev/null 2>&1; then
        endpoint=https://hf-mirror.com
        echo "Hugging Face is unavailable through this instance's proxy; using hf-mirror.com."
    else
        echo "Neither Hugging Face nor hf-mirror.com is reachable from this instance. Model download was not started." >&2
        exit 3
    fi

    download_root_weights() {
        HF_ENDPOINT="$1" /opt/venv/bin/hf download openai/gpt-oss-20b \
            --revision "$revision" --local-dir "$model_dir" \
            --exclude 'original/*' 'metal/*'
    }

    if ! download_root_weights "$endpoint"; then
        if [ "$endpoint" = https://huggingface.co ] &&
            curl -fsSIL --max-time 20 "https://hf-mirror.com$model_config_url" > /dev/null 2>&1; then
            echo "Official endpoint failed during download; retrying with hf-mirror.com."
            download_root_weights https://hf-mirror.com
        else
            echo "Model download failed from $endpoint. Partial downloads remain available for retry." >&2
            exit 3
        fi
    fi
else
    echo "All GPT-OSS root weight shards are present; skipping model download."
fi

model_complete
echo "Cloud model directory:"
du -sh "$model_dir"
'@

Write-Host "Preparing cloud model directory and downloading only root weights ..."
$normalizedRemotePrepare = $remotePrepare.Replace("`r`n", "`n")
# PowerShell appends CRLF to a piped string on Windows. Put that final CR on
# a shell comment instead of letting it become part of the last command.
($normalizedRemotePrepare + "`n#") | & ssh.exe -T -o BatchMode=yes $HostAlias "bash -s -- '$ModelDirectory' '$TiktokenDirectory' '$ModelRevision'"
if ($LASTEXITCODE -ne 0) {
    throw "Cloud model preparation failed. Check the cloud terminal/network output."
}

Write-Host "Uploading Harmony vocabularies to $HostAlias ..."
foreach ($vocab in $vocabFiles) {
    $localFile = Join-Path $cacheDirectory $vocab.Name
    & scp.exe -o BatchMode=yes $localFile "${HostAlias}:$TiktokenDirectory/$($vocab.Name)"
    if ($LASTEXITCODE -ne 0) {
        throw "Upload failed for $($vocab.Name). The local cache is available for retry."
    }
}

& ssh.exe -T -o BatchMode=yes $HostAlias "ls -lh '$TiktokenDirectory'"
if ($LASTEXITCODE -ne 0) {
    throw "Could not verify uploaded Harmony vocabularies."
}

Write-Host "Preparation complete. GPT-OSS is present on the cloud; vLLM has not been started."
Write-Host "Local vocabulary cache: $cacheDirectory"
