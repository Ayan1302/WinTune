# WinTune battery health check -- READ-ONLY (v1.20.0).
#
# HOW TO USE
#   Double-click WinTune.bat (it runs this for you), or in PowerShell
#   inside the WinTune folder:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-battery.ps1
#
# What it does: asks Windows about your battery -- design capacity vs
# full-charge capacity (the honest wear measure), cycle count when
# the firmware reports it, current charge and charging status -- and
# writes data\battery.json for the dashboard's Battery tab. It uses
# CIM battery classes, with 'powercfg /batteryreport' as a fallback
# for capacities. No admin rights needed, nothing is changed: no
# power-plan edits, no charge-limit tweaks, no calibration rituals.
#
# Desktops have no battery to check -- that is reported calmly, not
# as an error. Drain estimates, when shown, are rough right-now
# numbers (current drain swings with brightness and workload), and
# the dashboard says so next to the number.
#
# PRIVACY: battery serial numbers are never collected. The audit
# file holds capacities/cycles/charge and the generic device name
# Windows reports; review it before sharing, like the other results.

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

Write-Host 'WinTune battery check (read-only: measures, changes nothing)'

# Python: WINTUNE_PYTHON (WinTune.exe answering for itself), else
# py launcher, else python on PATH -- same contract as the other
# collectors.
$pyExe = $null; $pyArgs = @()
if ($env:WINTUNE_PYTHON -and (Test-Path $env:WINTUNE_PYTHON)) {
    $pyExe = $env:WINTUNE_PYTHON
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $pyExe = 'py'; $pyArgs = @('-3')
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $pyExe = 'python'
}

$dataDir = Join-Path $root 'data'
if (-not (Test-Path $dataDir)) {
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
}
$jsonPath = Join-Path $dataDir 'battery.json'

# Rename any stale audit aside first so a failed run cannot leave
# last run's data looking fresh.
if (Test-Path -LiteralPath $jsonPath) {
    Move-Item -LiteralPath $jsonPath `
        -Destination "$jsonPath.stale" -Force `
        -ErrorAction SilentlyContinue
}

if (-not $pyExe) {
    Write-Host 'Python not found, so WinTune cannot read the battery.'
    Write-Host 'Install Python from python.org (tick "Add python.exe to'
    Write-Host 'PATH"), or just run this yourself for Windows'' own report:'
    Write-Host '  powercfg /batteryreport'
    Write-Host 'Nothing was changed.'
    # Still write an honest audit file so the dashboard tab explains
    # itself instead of looking broken.
    $audit = [ordered]@{
        schema = 1; kind = 'battery'; status = 'unavailable'
        message = 'Python was not found, so WinTune could not check the battery. Run WinTune.exe instead, or install Python from python.org and run WinTune again. Nothing was changed.'
        batteries = @()
    }
    $audit | ConvertTo-Json -Depth 6 |
        Set-Content -Path $jsonPath -Encoding UTF8
    $global:LASTEXITCODE = 1
    return
}

$started = Get-Date
& $pyExe @($pyArgs + @('-u', '-m', 'wintune_next', 'battery',
                       '--out', $jsonPath))
$collectorExit = $LASTEXITCODE
if ($collectorExit -ne 0 -or
        -not (Test-Path -LiteralPath $jsonPath -PathType Leaf) -or
        ((Get-Item -LiteralPath $jsonPath).LastWriteTime -lt
            $started.AddSeconds(-5))) {
    Write-Host "Battery check did not produce fresh results (exit $collectorExit)."
    Write-Host 'Nothing was changed -- this check only measures/lists.'
    $global:LASTEXITCODE = if ($collectorExit) { $collectorExit } else { 1 }
    return
}
Write-Host "Wrote $jsonPath"
Write-Host 'Open the dashboard Battery tab for the plain-English verdict.'
Write-Host 'Desktops have no battery -- that result is normal, not an error.'
$global:LASTEXITCODE = 0
