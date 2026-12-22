# WinTune Documents organiser -- inventory + plan for review.
#
# HOW TO USE
#   git pull   (or download a fresh ZIP from GitHub)
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-documents.ps1
#   This ONLY measures and writes a plan. It moves nothing.
#   Send data\documents-plan.txt (and the .csv if you like) back
#   for review BEFORE applying anything.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The inventory and plan contain your file names and paths.
#   Open them and read before sending to anyone.
#
# READ-ONLY: no file is moved, deleted or changed by this script.
# Applying is a separate, reviewed step:
#   Invoke-WTStoragePlan -Plan $planResult.plan          # dry-run
#   Invoke-WTStoragePlan -Plan $planResult.plan -Apply   # journal+move
#   Undo-WTStoragePlan -JournalPath '<printed path>'     # undo all

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
if (-not (Test-Path (Join-Path $root 'lib\Storage.ps1'))) {
    Write-Host "I can't find lib\Storage.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-documents.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $root

# Rename stale outputs from a previous run aside first: if this
# run fails, no old plan may be mistaken for a fresh one.
foreach ($stale in @('data\documents-plan.txt', 'data\documents-plan.csv', 'data\documents-inventory.json')) {
    $stalePath = Join-Path $root $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $root 'lib\Storage.ps1')
foreach ($cmd in @('Get-WTDocumentsInventory', 'Get-WTDocumentsPlan',
                   'Export-WTDocumentsPlan', 'Invoke-WTStoragePlan',
                   'Undo-WTStoragePlan',
                   'Get-WTControlledFolderAccessStatus')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

$cfa = Get-WTControlledFolderAccessStatus
if ($cfa.enabled -and -not $cfa.current_process_allowed) {
    Write-Host 'NOTE: Controlled Folder Access is ON and PowerShell is'
    Write-Host 'not in its allowed-apps list. This inventory/plan is'
    Write-Host 'read-only and will work, but -Apply would be blocked'
    Write-Host 'until you allow powershell.exe through Controlled'
    Write-Host 'folder access (Windows Security > Virus & threat'
    Write-Host 'protection > Ransomware protection > Allow an app'
    Write-Host 'through Controlled folder access). Do NOT turn CFA'
    Write-Host 'or Defender off.'
    Write-Host ''
}

Write-Host '=== Documents inventory (read-only) ==='
Write-Host 'Scanning Documents... a few thousand files takes a moment.'
$inventory = Get-WTDocumentsInventory
Write-Host ("{0} files, {1} MB total; {2} loose files in the root." -f `
    $inventory.total_files, $inventory.total_mb,
    @($inventory.loose_files).Count)
Write-Host ''
Write-Host 'Loose files by category:'
foreach ($cat in $inventory.by_category.Keys) {
    $bucket = $inventory.by_category[$cat]
    Write-Host ("  {0,-16} {1,5} files  {2} MB" -f $cat,
                $bucket.files, $bucket.size_mb)
}
Write-Host ''
Write-Host 'Largest subfolders (left alone -- only loose root files are planned):'
foreach ($folder in @($inventory.largest_subfolders)) {
    $note = if ($folder.app_managed) {
        " [skipped: $($folder.skip_reason)]" } else { '' }
    Write-Host ("  {0}: {1} files, {2} MB{3}" -f $folder.name,
                $folder.files, $folder.size_mb, $note)
}

$planResult = Get-WTDocumentsPlan -Inventory $inventory
$exported = Export-WTDocumentsPlan -Inventory $inventory `
    -PlanResult $planResult
Write-Host ''
Write-Host ("Plan: {0} loose file(s) would move into Documents\Organised\<Category>\<Year>\." -f $planResult.count)
Write-Host 'Nothing has been moved. Review files written:'
Write-Host "  $($exported.txt)"
Write-Host "  $($exported.csv)"
Write-Host "  $($exported.json)"
Write-Host ''
Write-Host 'PRIVACY: these contain your file names. Read before sharing.'
Write-Host 'Send documents-plan.txt back for review BEFORE applying.'
Write-Host 'After review, apply + undo are:'
Write-Host '  $inventory = Get-WTDocumentsInventory'
Write-Host '  $planResult = Get-WTDocumentsPlan -Inventory $inventory'
Write-Host '  Invoke-WTStoragePlan -Plan $planResult.plan          # dry-run'
Write-Host '  Invoke-WTStoragePlan -Plan $planResult.plan -Apply   # journal + move'
Write-Host "  Undo-WTStoragePlan -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
