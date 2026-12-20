$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $ProjectRoot
try {
    py -3 -m pip install "pyinstaller>=6.9"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed." }
    py -3 scripts/build_launcher.py
    if ($LASTEXITCODE -ne 0) { throw "FLY build failed." }
    Write-Host "Built standalone launcher and update archives in $ProjectRoot\dist"
} finally {
    Pop-Location
}
