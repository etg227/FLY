# A full update must contain the matching offline launcher.exe.new.
$ErrorActionPreference = "Stop"
& (Join-Path $PSScriptRoot "BUILD_LAUNCHER.ps1")
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$OutputDir = Split-Path -Parent $ProjectRoot
foreach ($name in @("FLY-update.zip", "FLY-update.zip.sha256")) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "dist\$name") -Destination $OutputDir -Force
}
Write-Host "Full update and checksum copied to $OutputDir"
