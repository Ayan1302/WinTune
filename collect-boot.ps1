# WinTune boot + startup audit -- read-only measurement.
#
# HOW TO USE
#   git pull   (or download a fresh ZIP from GitHub)
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-boot.ps1
#   Optional but better: run it in an ADMINISTRATOR PowerShell --
#   the Diagnostics-Performance event log (real boot durations +
#   named degradation culprits) often needs admin to read. The
#   startup inventory works either way, and the report says
#   honestly which parts it could measure.
#   This ONLY measures. It disables nothing. Send
#   data\boot-results.txt back for assessment BEFORE applying
#   any autostart change.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The results contain your startup app names and paths.
#   Open them and read before sending to anyone.

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\Boot.ps1'))) {
    Write-Host "I can't find lib\Boot.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-boot.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

# Rename stale outputs from a previous run aside first: if this
# run fails, no old plan may be mistaken for a fresh one.
foreach ($stale in @('data\boot-results.txt', 'data\boot-audit.json')) {
    $stalePath = Join-Path $repoRoot $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $repoRoot 'lib\Boot.ps1')
foreach ($cmd in @('Get-WTBootAudit', 'Get-WTBootPlan',
                   'Format-WTBootAudit',
                   'Invoke-WTProcessReductionPlan',
                   'Undo-WTProcessReduction')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host 'Note: not running as administrator. Boot-duration'
    Write-Host 'history may be unreadable; startup inventory is'
    Write-Host 'unaffected. Re-run as admin for the full picture.'
    Write-Host ''
}

$audit = Get-WTBootAudit
$report = Format-WTBootAudit -Audit $audit
Write-Host $report

$dataDir = Join-Path $repoRoot 'data'
if (-not (Test-Path $dataDir)) {
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
}
$txtPath = Join-Path $dataDir 'boot-results.txt'
$jsonPath = Join-Path $dataDir 'boot-audit.json'
$report | Set-Content -Path $txtPath -Encoding UTF8
$audit | ConvertTo-Json -Depth 6 |
    Set-Content -Path $jsonPath -Encoding UTF8

Write-Host ''
Write-Host "Wrote $txtPath"
Write-Host "Wrote $jsonPath"
Write-Host 'Send data\boot-results.txt back for assessment BEFORE'
Write-Host 'disabling anything. Applying (only after review) is:'
Write-Host '  . .\lib\Boot.ps1'
Write-Host '  $audit = Get-WTBootAudit'
Write-Host '  $plan = Get-WTBootPlan -Audit $audit'
Write-Host '  Invoke-WTProcessReductionPlan -Plan $plan          # dry-run'
Write-Host '  Invoke-WTProcessReductionPlan -Plan $plan -Apply   # journal + apply'
Write-Host 'Undo afterwards with the journal path it prints:'
Write-Host "  Undo-WTProcessReduction -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
