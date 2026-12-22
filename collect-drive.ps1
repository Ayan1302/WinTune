# WinTune drive organiser -- inventory + plan for review.
#
# HOW TO USE
#   git pull   (or download a fresh ZIP from GitHub)
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-drive.ps1            # defaults to D:\
#        .\collect-drive.ps1 -Root 'E:\'   # another drive/folder
#   This ONLY measures and writes a plan. It moves nothing.
#   Send data\drive-plan.txt back for review BEFORE applying.
#
# SAFETY: loose files in the drive ROOT only. Subfolders -- game
# libraries, installed apps, system folders -- are listed with
# sizes and left completely alone.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The inventory and plan contain your file names and paths.
#   Open them and read before sending to anyone.

param([string]$Root = 'D:\')

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\Storage.ps1'))) {
    Write-Host "I can't find lib\Storage.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-drive.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

# Rename stale outputs from a previous run aside first: if this
# run fails, no old plan may be mistaken for a fresh one.
foreach ($stale in @('data\drive-plan.txt', 'data\drive-plan.csv', 'data\drive-inventory.json')) {
    $stalePath = Join-Path $repoRoot $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $repoRoot 'lib\Storage.ps1')
foreach ($cmd in @('Get-WTDriveInventory', 'Get-WTDrivePlan',
                   'Export-WTDrivePlan', 'Invoke-WTStoragePlan',
                   'Undo-WTStoragePlan',
                   'Get-WTControlledFolderAccessStatus')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

Write-Host "=== Drive inventory (read-only): $Root ==="
Write-Host 'Measuring loose root files and top-level folders.'
Write-Host 'Game/app/system folders are listed, never entered by the plan.'
$inventory = Get-WTDriveInventory -Root $Root
Write-Host ("{0} loose file(s) in the root." -f $inventory.loose_count)
Write-Host ''
Write-Host 'Loose files by category:'
foreach ($cat in $inventory.by_category.Keys) {
    $bucket = $inventory.by_category[$cat]
    Write-Host ("  {0,-16} {1,5} files  {2} MB" -f $cat,
                $bucket.files, $bucket.size_mb)
}
Write-Host ''
Write-Host 'Top-level folders (left alone):'
foreach ($folder in @($inventory.folders)) {
    $note = if ($folder.app_managed) {
        " [skipped: $($folder.skip_reason)]" } else { '' }
    Write-Host ("  {0}: {1} files, {2} MB{3}" -f $folder.name,
                $folder.files, $folder.size_mb, $note)
}

$planResult = Get-WTDrivePlan -Inventory $inventory
$exported = Export-WTDrivePlan -Inventory $inventory `
    -PlanResult $planResult
Write-Host ''
Write-Host ("Plan: {0} loose file(s) would move into {1}\Organised\<Category>\<Year>\" -f `
    $planResult.count, $inventory.root)
Write-Host 'Nothing has been moved. Review files written:'
Write-Host "  $($exported.txt)"
Write-Host "  $($exported.csv)"
Write-Host "  $($exported.json)"
Write-Host ''
Write-Host 'PRIVACY: these contain your file names. Read before sharing.'
Write-Host 'Send drive-plan.txt back for review BEFORE applying.'
Write-Host 'After review, apply + undo are:'
Write-Host '  $inventory = Get-WTDriveInventory -Root ''D:\'''
Write-Host '  $planResult = Get-WTDrivePlan -Inventory $inventory'
Write-Host "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots $(ConvertTo-WTQuotedArgument ([string]$inventory.root)) -AllowedDestinationRoots $(ConvertTo-WTQuotedArgument (([string]$inventory.root) + '\Organised'))          # dry-run"
Write-Host "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots $(ConvertTo-WTQuotedArgument ([string]$inventory.root)) -AllowedDestinationRoots $(ConvertTo-WTQuotedArgument (([string]$inventory.root) + '\Organised')) -Apply   # journal + move"
Write-Host "  Undo-WTStoragePlan -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
