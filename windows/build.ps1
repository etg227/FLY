# Run with PowerShell 7, Windows x64 and the .NET 10 SDK.
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $archive = Join-Path $PSScriptRoot 'core/mihomo-verified.zip'
    $digest = '41c6bb95874d4975a4438e7afbebbb148cfc3167bf81d421a7243ceb9a338962'
    New-Item -ItemType Directory -Force core | Out-Null
    if (!(Test-Path $archive)) {
        Invoke-WebRequest 'https://github.com/MetaCubeX/mihomo/releases/download/v1.19.35/mihomo-windows-amd64-v1-v1.19.35.zip' -OutFile $archive
    }
    if ((Get-FileHash -Algorithm SHA256 $archive).Hash -ne $digest) { throw 'Mihomo archive did not match the expected SHA-256.' }
    $dest = Join-Path $PSScriptRoot 'artifacts/FLY'
    if (Test-Path $dest) { throw 'Move the previous artifacts/FLY directory before building.' }
    $env:FLY_TEST_CORE_ZIP = $archive
    dotnet run --project Fly.Checks -c Release
    $checksExit = $LASTEXITCODE
    dotnet publish Fly.Desktop -c Release -p:Platform=x64 -r win-x64 -o $dest
    if ($LASTEXITCODE) { throw 'Publish failed' }
    Copy-Item ../LICENSE $dest
    Copy-Item README.md $dest
    foreach ($asset in 'FLY.exe', 'Assets/flight-378.png', 'rules/spotify.json', 'core/mihomo-verified.zip', 'Microsoft.UI.Xaml.dll') {
        if (!(Test-Path (Join-Path $dest $asset))) { throw "Missing $asset" }
    }
    $app = Start-Process (Join-Path $dest 'FLY.exe') -ArgumentList '--smoke' -WorkingDirectory $dest -PassThru
    if (!$app.WaitForExit(45000)) { $app.Kill(); throw 'UI smoke timed out' }
    if (Test-Path "$dest/smoke.txt") { Get-Content "$dest/smoke.txt" }
    if ($app.ExitCode -ne 0 -or !(Test-Path "$dest/smoke.txt") -or (Get-Content "$dest/smoke.txt" -Tail 1) -ne 'OK') {
        if ($env:GITHUB_ACTIONS -and $app.ExitCode -eq -1073741189) {
            foreach ($mode in 'plain','body','header','input','tap','text','image','symbol','progress','toggle','pane','raw') {
                Write-Host "Diagnostic render $mode"
                Clear-Content "$dest/smoke.txt"
                $test = Start-Process (Join-Path $dest 'FLY.exe') -ArgumentList @('--smoke', $mode) -WorkingDirectory $dest -PassThru
                if (!$test.WaitForExit(3800)) { $test.Kill() }
                Get-Content "$dest/smoke.txt" -Tail 10
                Write-Host "$mode = $($test.ExitCode)"
            }
        }
        throw "UI smoke failed ($($app.ExitCode))"
    }
    Remove-Item "$dest/smoke.txt"
    Move-Item "$dest/screens" "artifacts/screens"
    foreach ($name in 'private', 'runtime') {
        if (Test-Path (Join-Path $dest $name)) { throw "Unexpected $name directory in preview package" }
    }
    if ($checksExit) { throw 'Core checks failed' }
    Write-Host "Verified $dest"
} finally { Pop-Location }
