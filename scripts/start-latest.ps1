# Build the current checkout and run it at https://localhost:3443 (owner's local stack).
#
#   powershell -ExecutionPolicy Bypass -File scripts\start-latest.ps1
#
# - Builds the images from the files in this folder (whatever branch is checked out), so the
#   site always shows the latest code you have locally. Pull first if you want the remote state.
# - Starts the stack with restart "unless-stopped": after this, starting Docker Desktop brings
#   the same version back by itself. Run this script again after the code changes.
# - Never removes volumes; your data stays.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$files = @("-f", "docker-compose.yml", "-f", "infrastructure/local/docker-compose.local-https.yml", "--profile", "biometric")
$commit = (git rev-parse --short HEAD).Trim()
$branch = (git branch --show-current).Trim()
Write-Host "Building $branch @ $commit ..."

docker compose -p secure-ssi-platform @files build
if ($LASTEXITCODE -ne 0) { throw "build failed" }
docker compose -p secure-ssi-platform @files up -d --wait
if ($LASTEXITCODE -ne 0) { throw "start failed; see: docker compose -p secure-ssi-platform logs" }

Write-Host ""
Write-Host "Running $branch @ $commit"
Write-Host "Open https://localhost:3443"
