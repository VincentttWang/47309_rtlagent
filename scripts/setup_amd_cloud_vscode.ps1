<#
Prepare a newly created AMD Radeon Cloud notebook for VS Code Remote-SSH.
Run on Windows after updating the amd-fpga-cloud entry in ~/.ssh/config.
The cloud model and Vivado benchmark are not started by this script.
#>
param(
    [string]$HostAlias = "amd-fpga-cloud"
)

$ErrorActionPreference = "Stop"

foreach ($name in @("ssh", "scp", "code", "curl.exe")) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "Required local command is unavailable: $name"
    }
}

Write-Host "Checking SSH login to $HostAlias ..."
& ssh -o BatchMode=yes -o ConnectTimeout=15 $HostAlias "true"
if ($LASTEXITCODE -ne 0) {
    throw "SSH login failed. Update HostName and Port for $HostAlias in your local SSH config first."
}

# Use the platform-managed SSH daemon only when it has exactly the configuration
# observed on our notebook instances. Never guess how to edit a different setup.
$forwardingSetup = @'
set -eu
config=/tmp/amd-oneclick-sshd_config
backup=/tmp/amd-oneclick-sshd_config.bak
if [ ! -f "$config" ] || [ ! -x /usr/sbin/sshd ]; then
    echo "Unknown SSH server configuration; nothing was changed." >&2
    exit 2
fi
if grep -Eq '^[[:space:]]*(Match|Include)[[:space:]]' "$config"; then
    echo "SSH config has Match/Include rules; inspect it manually before changing forwarding." >&2
    exit 2
fi
effective=$(/usr/sbin/sshd -T -f "$config" | awk '$1 == "allowtcpforwarding" { print $2; exit }')
if [ "$effective" = yes ]; then
    echo "TCP forwarding is configured; reloading the live SSH listener."
elif [ "$effective" != no ] || ! grep -qx 'AllowTcpForwarding no' "$config"; then
    echo "Unexpected SSH forwarding configuration; nothing was changed." >&2
    exit 2
else
    if [ ! -e "$backup" ]; then
        cp -p "$config" "$backup"
    fi
    sed -i 's/^AllowTcpForwarding no$/AllowTcpForwarding yes/' "$config"
    if ! /usr/sbin/sshd -t -f "$config"; then
        cp -p "$backup" "$config"
        echo "SSH syntax check failed; original configuration restored." >&2
        exit 2
    fi
fi
pid=$(pgrep -fo 'sshd -f /tmp/amd-oneclick-sshd_config' || true)
if [ -z "$pid" ]; then
    echo "SSH listener was not found. Use JupyterLab to inspect the service." >&2
    exit 2
fi
kill -HUP "$pid"
sleep 1
if ! /usr/sbin/sshd -T -f "$config" | grep -qx 'allowtcpforwarding yes'; then
    echo "Forwarding could not be confirmed. Use JupyterLab to inspect the SSH service." >&2
    exit 2
fi
echo "TCP forwarding enabled on this temporary instance."
'@

Write-Host "Checking cloud TCP forwarding ..."
$forwardingSetup | & ssh -T -o BatchMode=yes $HostAlias "bash -s"
if ($LASTEXITCODE -ne 0) {
    throw "Cloud SSH setup did not complete. Use the JupyterLab terminal for recovery; do not close it."
}

# Reading sshd -T only validates the file. Probe a real forwarded channel to
# catch a listener that has not actually adopted the new configuration.
$forwardingProbe = @("" | & ssh -T -o BatchMode=yes -o ConnectTimeout=10 -W 127.0.0.1:22 $HostAlias)
if (-not ($forwardingProbe | Where-Object { $_ -match '^SSH-2\.0-' })) {
    throw "The live SSH listener still rejected forwarding. Inspect it through JupyterLab before retrying VS Code."
}
Write-Host "Live SSH TCP forwarding is working."

$versionLines = @(& code --version)
if ($LASTEXITCODE -ne 0 -or $versionLines.Count -lt 2) {
    throw "Could not read the local VS Code version."
}
$commit = $versionLines[1].Trim()
if ($commit -notmatch '^[0-9a-f]{40}$') {
    throw "Unexpected VS Code commit: $commit"
}

& ssh -T -o BatchMode=yes $HostAlias "test -x /root/.vscode-server/bin/$commit/bin/code-server"
if ($LASTEXITCODE -eq 0) {
    Write-Host "Matching VS Code Server is already installed. You can reconnect Remote-SSH."
    return
}

$archive = Join-Path (Join-Path $env:USERPROFILE "Downloads") "vscode-server-$commit.tar.gz"
if (-not (Test-Path -LiteralPath $archive)) {
    $partial = "$archive.partial"
    Write-Host "Downloading VS Code Server for commit $commit to $archive ..."
    & curl.exe --fail --location --retry 3 --output $partial "https://update.code.visualstudio.com/commit:${commit}/server-linux-x64/stable"
    if ($LASTEXITCODE -ne 0) {
        throw "VS Code Server download failed. Check the local network; no cloud installation was attempted."
    }
    Move-Item -LiteralPath $partial -Destination $archive
} else {
    Write-Host "Reusing local VS Code Server archive: $archive"
}
if ((Get-Item -LiteralPath $archive).Length -lt 100MB) {
    throw "The VS Code Server archive is unexpectedly small: $archive"
}

$remoteArchive = "/tmp/vscode-server-$commit.tar.gz"
Write-Host "Uploading VS Code Server to $HostAlias ..."
& scp -o BatchMode=yes $archive "${HostAlias}:$remoteArchive"
if ($LASTEXITCODE -ne 0) {
    throw "Upload failed. The local archive is still available for a retry."
}

$installServer = @'
set -eu
commit="$1"
archive="/tmp/vscode-server-$commit.tar.gz"
target="/root/.vscode-server/bin/$commit"
mkdir -p "$target"
tar -xzf "$archive" -C "$target" --strip-components=1
test -x "$target/bin/code-server"
echo "VS Code Server is ready for commit $commit."
'@

Write-Host "Installing VS Code Server on $HostAlias ..."
$installServer | & ssh -T -o BatchMode=yes $HostAlias "bash -s -- $commit"
if ($LASTEXITCODE -ne 0) {
    throw "Cloud extraction failed. Keep the archive and inspect the cloud terminal output."
}

Write-Host "Cloud setup complete. You can now reconnect VS Code Remote-SSH to $HostAlias."
