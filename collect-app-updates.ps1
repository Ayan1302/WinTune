# WinTune app updates audit -- READ-ONLY winget list (v1.19.0).
#
# HOW TO USE
#   Double-click WinTune.bat (it runs this for you), or in PowerShell
#   inside the WinTune folder:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-app-updates.ps1
#
# What it does: asks winget (the Windows Package Manager, part of
# App Installer) which installed apps have a newer version, and
# writes data\app-updates.json for the dashboard's App updates tab.
# `winget upgrade` with no package named only LISTS updates -- it
# installs nothing, accepts no agreements for you, and needs no
# admin rights. Unknown-version and pinned apps are listed and
# explained, never one-click updated.
#
# Updating is a separate, explicit step in the dashboard (Preview
# list -> tick apps -> confirm -> winget upgrades each named app,
# installer/UAC prompts shown, never silent). Honest warning:
# app updates are NOT undoable by WinTune -- there is no Undo
# button for them. See docs\app-updates.md.
#
# PRIVACY: data\app-updates.json lists your installed app names and
# versions. Review it before sharing, like the other results files.

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

Write-Host 'WinTune app updates check (read-only: lists, installs nothing)'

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
$jsonPath = Join-Path $dataDir 'app-updates.json'

# Rename any stale audit aside first so a failed run cannot leave
# last run's data looking fresh.
if (Test-Path -LiteralPath $jsonPath) {
    Move-Item -LiteralPath $jsonPath `
        -Destination "$jsonPath.stale" -Force `
        -ErrorAction SilentlyContinue
}

if (-not $pyExe) {
    Write-Host 'Python not found, so WinTune cannot parse the winget list.'
    Write-Host 'Install Python from python.org (tick "Add python.exe to'
    Write-Host 'PATH"), or just run this yourself to see the raw list:'
    Write-Host '  winget upgrade'
    Write-Host 'Nothing was changed.'
    # Still write an honest audit file so the dashboard tab explains
    # itself instead of looking broken.
    $audit = [ordered]@{
        schema = 1; kind = 'app-updates'; winget_available = $false
        status = 'python-missing'
        message = 'Python was not found, so WinTune could not read the winget list. Run WinTune.exe instead, or install Python from python.org and run WinTune again. Nothing was changed.'
        counts = [ordered]@{ total = 0; ready = 0; explicit = 0
                             unknown = 0; pinned = 0; excluded = 0 }
        updates = @()
    }
    $audit | ConvertTo-Json -Depth 6 |
        Set-Content -Path $jsonPath -Encoding UTF8
    $global:LASTEXITCODE = 1
    return
}

$started = Get-Date
& $pyExe @($pyArgs + @('-u', '-m', 'wintune_next', 'app-updates',
                       '--out', $jsonPath))
$collectorExit = $LASTEXITCODE
if ($collectorExit -ne 0 -or
        -not (Test-Path -LiteralPath $jsonPath -PathType Leaf) -or
        ((Get-Item -LiteralPath $jsonPath).LastWriteTime -lt
            $started.AddSeconds(-5))) {
    Write-Host "App updates check did not produce fresh results (exit $collectorExit)."
    Write-Host 'Nothing was changed -- this check only measures/lists.'
    $global:LASTEXITCODE = if ($collectorExit) { $collectorExit } else { 1 }
    return
}
Write-Host "Wrote $jsonPath"
Write-Host 'Open the dashboard App updates tab to review. Updating is'
Write-Host 'preview + confirm there, and is NOT undoable by WinTune.'
$global:LASTEXITCODE = 0
