# WinTune duplicate finder -- scan + quarantine plan for review.
#
# HOW TO USE
#   git pull   (or download a fresh ZIP from GitHub)
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-duplicates.ps1
#        .\collect-duplicates.ps1 -Roots 'D:\Downloads','D:\Desktop'
#        .\collect-duplicates.ps1 -MinSizeMB 10
#   This ONLY scans and writes a plan. It moves and deletes nothing.
#   Send data\duplicates-plan.txt back for review BEFORE applying.
#
# HOW IT WORKS
#   Files are grouped by size first; only same-size candidates are
#   hashed. Large files get a sample hash (head+middle+tail) and a
#   full SHA256 only when samples match, so a folder with tens of
#   GB of archives usually scans in minutes, not hours -- but a
#   slow HDD with many same-size large files can still take a
#   while. Progress is printed as it hashes. Files under 1 MB are
#   skipped by default; app/game/system folders are never entered.
#
# SAFETY: duplicates are verified by size + SHA256, never by name.
# Extra copies are planned into D:\WinTune-Quarantine (same drive)
# and moved only through the journal-first storage plan after
# review, with verified undo. Nothing is ever auto-deleted.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The scan and plan contain your file names and paths.
#   Open them and read before sending to anyone.

param(
    [string[]]$Roots = @('D:\Downloads\Organised', 'D:\Downloads'),
    [double]$MinSizeMB = 1
)

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\Duplicates.ps1'))) {
    Write-Host "I can't find lib\Duplicates.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-duplicates.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

# Rename stale outputs from a previous run aside first: if this
# run fails, no old plan may be mistaken for a fresh one.
foreach ($stale in @('data\duplicates-plan.txt', 'data\duplicates-plan.csv', 'data\duplicates-plan.json', 'data\duplicates-scan.json')) {
    $stalePath = Join-Path $repoRoot $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $repoRoot 'lib\Duplicates.ps1')
foreach ($cmd in @('Get-WTDuplicateScan', 'Get-WTDuplicatePlan',
                   'Export-WTDuplicatePlan', 'Invoke-WTStoragePlan',
                   'Undo-WTStoragePlan')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

Write-Host '=== Duplicate scan (read-only) ==='
Write-Host "Roots: $($Roots -join ', ')"
Write-Host "Floor: $MinSizeMB MB. Verified by size + SHA256."
Write-Host 'Nothing will be moved or deleted.'
$scan = Get-WTDuplicateScan -Roots $Roots -MinSizeMB $MinSizeMB
$planResult = Get-WTDuplicatePlan -Scan $scan
$exported = Export-WTDuplicatePlan -Scan $scan -PlanResult $planResult

Write-Host ''
Write-Host ("Verified duplicate groups: {0}" -f @($planResult.groups).Count)
Write-Host ("Extra copies to quarantine: {0}" -f $planResult.count)
Write-Host ("Reclaimable: {0} GB" -f $planResult.reclaimable_gb)
foreach ($group in @($planResult.groups | Select-Object -First 10)) {
    Write-Host ("  {0} MB x{1}  keep: {2}" -f $group.size_mb,
                $group.copies, $group.keep)
}
if (@($planResult.groups).Count -gt 10) {
    Write-Host '  ... full list in the plan file.'
}
if (@($scan.errors).Count -gt 0) {
    Write-Host ("Unreadable/locked files skipped: {0} (listed in plan)" -f `
        @($scan.errors).Count)
}
Write-Host ''
Write-Host 'Nothing has been moved. Review files written:'
Write-Host "  $($exported.txt)"
Write-Host "  $($exported.csv)"
Write-Host "  $($exported.json)"
Write-Host ''
Write-Host 'PRIVACY: these contain your file names. Read before sharing.'
Write-Host 'Send duplicates-plan.txt back for review BEFORE applying.'
Write-Host 'After review, apply + undo are:'
Write-Host '  $scan = Get-WTDuplicateScan'
Write-Host '  $planResult = Get-WTDuplicatePlan -Scan $scan'
Write-Host "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots 'D:\Downloads' -AllowedDestinationRoots 'D:\WinTune-Quarantine' -AllowOrganisedSources          # dry-run"
Write-Host "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots 'D:\Downloads' -AllowedDestinationRoots 'D:\WinTune-Quarantine' -AllowOrganisedSources -Apply   # journal + move"
Write-Host "  Undo-WTStoragePlan -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
