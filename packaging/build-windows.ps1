# Build WinTune.exe on Windows (maintainer / CI use).
#
#   .\packaging\build-windows.ps1
#
# Needs Python 3.12 on PATH (build machine only -- people who download
# WinTune.exe need no Python at all). Produces dist\WinTune.exe plus
# dist\WinTune.exe.sha256, then smoke-tests the exe: --self-test must
# find every bundled file, and the Python shim must answer the same
# calls the collectors make. Nothing is uploaded or published here;
# releases happen through the tag workflow (see packaging/README.md).

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

Write-Host 'Installing pinned build dependency (PyInstaller)...'
python -m pip install --upgrade pip
python -m pip install -r packaging\requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

Write-Host 'Building dist\WinTune.exe (one-file, console, no UPX)...'
python -m PyInstaller packaging\WinTune.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

$exe = Join-Path $root 'dist\WinTune.exe'
if (-not (Test-Path $exe)) { throw "Build finished but $exe is missing" }

Write-Host 'Smoke-testing the exe (no collectors run)...'
& $exe --self-test
if ($LASTEXITCODE -ne 0) { throw 'WinTune.exe --self-test failed' }
& $exe -u -m wintune_next --version
if ($LASTEXITCODE -ne 0) { throw 'WinTune.exe analytics shim failed' }
& $exe -u --version
if ($LASTEXITCODE -ne 0) { throw 'WinTune.exe --version shim failed' }

$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"$hash  WinTune.exe" | Set-Content -Path "$exe.sha256" -Encoding ascii
$sizeMb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host ''
Write-Host "Built $exe ($sizeMb MB)"
Write-Host "SHA256 $hash"
Write-Host 'Unsigned build: SmartScreen will warn on other PCs.'
Write-Host 'See docs\exe-and-smartscreen.md before sharing it.'
