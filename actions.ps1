# WinTune optional actions -- organise, duplicates, relocate, merge, photos.
#
# Reached from WinTune.exe / WinTune.bat after the read-only audit
# (press Enter there to skip; nothing here runs by itself), or
# directly:  .\actions.ps1
#
# Every action follows the same calm pattern:
#   scan (read-only) -> plan summary (counts, size, destination)
#   -> you type APPLY to confirm -> journal written FIRST -> moves
#   verified -> undo command printed.
# Pressing Enter, typing anything else, or closing the window
# cancels safely: nothing moves. Quarantine is a move, never a
# delete. Shortcuts, game/app/system folders and protected paths
# are refused by the lib/ safety checks. No admin rights needed.
# If Controlled Folder Access would block an apply, WinTune stops
# BEFORE moving anything and explains how to allow the app --
# never turn Defender or Controlled Folder Access off.

param(
    # Run one action directly instead of showing the menu:
    # organise | duplicates | relocate | merge | photos
    [string]$Action = ''
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

foreach ($lib in @('lib\Storage.ps1', 'lib\Duplicates.ps1',
                   'lib\Relocate.ps1', 'lib\MergeFolders.ps1',
                   'lib\PhotoOrganiser.ps1')) {
    if (-not (Test-Path (Join-Path $root $lib))) {
        Write-Host "I can't find $lib next to actions.ps1." -ForegroundColor Red
        Write-Host 'Run this from the unzipped WinTune folder (or via'
        Write-Host 'WinTune.exe / WinTune.bat), not from inside the ZIP.'
        $global:LASTEXITCODE = 1
        return
    }
}
# Dot-source at top level (scope-safe; see collect-results.ps1).
# Duplicates/Relocate build on Storage helpers, so order matters.
. (Join-Path $root 'lib\Storage.ps1')
. (Join-Path $root 'lib\Duplicates.ps1')
. (Join-Path $root 'lib\Relocate.ps1')
. (Join-Path $root 'lib\MergeFolders.ps1')
. (Join-Path $root 'lib\PhotoOrganiser.ps1')

function Read-WTLine {
    param([string]$Prompt)
    try { return (Read-Host $Prompt) } catch { return '' }
}

function Confirm-WTApply {
    <# Explicit confirmation: only the exact word APPLY proceeds.
       Enter / anything else cancels with nothing moved. #>
    param([string]$What)
    Write-Host ''
    Write-Host "Nothing has moved yet. $What" -ForegroundColor Yellow
    $answer = Read-WTLine 'Type APPLY to go ahead, or press Enter to cancel'
    if ($answer -cne 'APPLY') {
        Write-Host 'Cancelled -- nothing was moved or changed.'
        return $false
    }
    return $true
}

function Get-WTPlanTotalMB {
    param([object[]]$Plan)
    $total = 0.0
    foreach ($entry in @($Plan)) {
        if ($null -ne $entry.size_mb) { $total += [double]$entry.size_mb }
    }
    return [math]::Round($total, 1)
}

function Show-WTPlanPreview {
    param([object[]]$Plan, [int]$Max = 10)
    $shown = 0
    foreach ($entry in @($Plan)) {
        if ($shown -ge $Max) {
            Write-Host ("  ... and {0} more (full list in the plan file)" -f `
                (@($Plan).Count - $Max))
            break
        }
        Write-Host ("  {0} -> {1}" -f $entry.from, $entry.to)
        $shown++
    }
}

function Test-WTCfaBlocksPlan {
    <# Calm CFA stop: explain, never suggest disabling protection. #>
    param([object[]]$Plan)
    try {
        $preflight = Get-WTStoragePlanPreflight -Plan $Plan
    } catch { return $false }
    if (-not $preflight.cfa_blocking) { return $false }
    Write-Host ''
    Write-Host 'Stopped before moving anything: Windows Controlled' -ForegroundColor Yellow
    Write-Host 'Folder Access is protecting this folder, and this app'
    Write-Host 'is not in its allowed list yet. That protection is'
    Write-Host 'doing its job -- do NOT turn it or Defender off.'
    Write-Host 'To allow WinTune through: Windows Security > Virus &'
    Write-Host 'threat protection > Ransomware protection > Allow an'
    Write-Host 'app through Controlled folder access > add this app'
    Write-Host '(WinTune.exe, or powershell.exe for the .bat path),'
    Write-Host 'then run the action again. Your plan is unchanged.'
    return $true
}

function Invoke-WTOrganiseAction {
    Write-Host ''
    Write-Host '=== Organise loose files ===' -ForegroundColor Cyan
    Write-Host 'Loose files in the folder root are filed into'
    Write-Host 'Organised\<Category>\<Year>. Subfolders, shortcuts and'
    Write-Host 'app/game/system folders are left completely alone.'
    Write-Host '  1  Documents'
    Write-Host '  2  Downloads'
    Write-Host '  3  A folder path I type'
    Write-Host '  Enter  Back / cancel'
    $choice = Read-WTLine 'Choose 1, 2 or 3'
    $planResult = $null
    $invokeArgs = @{}
    $label = ''
    try {
        if ($choice -eq '1') {
            $label = 'Documents'
            Write-Host 'Scanning Documents (read-only)...'
            $inventory = Get-WTDocumentsInventory
            $planResult = Get-WTDocumentsPlan -Inventory $inventory
            $exported = Export-WTDocumentsPlan -Inventory $inventory `
                -PlanResult $planResult
        } elseif ($choice -eq '2' -or $choice -eq '3') {
            $folder = if ($choice -eq '2') {
                Join-Path $env:USERPROFILE 'Downloads'
            } else {
                (Read-WTLine 'Folder path (e.g. D:\Downloads)').Trim('"')
            }
            if (-not $folder -or
                    -not (Test-Path -LiteralPath $folder -PathType Container)) {
                Write-Host "Folder not found: $folder -- nothing done."
                return
            }
            $label = $folder
            Write-Host "Scanning $folder (read-only)..."
            $inventory = Get-WTDriveInventory -Root $folder
            $planResult = Get-WTDrivePlan -Inventory $inventory
            $exported = Export-WTDrivePlan -Inventory $inventory `
                -PlanResult $planResult
            $invokeArgs = @{
                AllowedSourceRoots = @($inventory.root)
                AllowedDestinationRoots = @(
                    (Join-Path $inventory.root 'Organised'))
            }
        } else {
            Write-Host 'Cancelled -- nothing was moved.'
            return
        }
    } catch {
        Write-Host "Scan stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Nothing was moved.'
        return
    }
    $plan = @($planResult.plan)
    if ($plan.Count -eq 0) {
        Write-Host "Good news: no loose files to organise in $label."
        Write-Host 'Nothing to do -- this folder is already tidy.'
        return
    }
    Write-Host ''
    Write-Host ("Plan: {0} file(s), {1} MB, into Organised\<Category>\<Year> under {2}." -f `
        $plan.Count, (Get-WTPlanTotalMB $plan), $label)
    Show-WTPlanPreview $plan
    Write-Host "Full plan file: $($exported.txt)"
    Write-Host 'Moves are journalled first and fully undoable.'
    if (Test-WTCfaBlocksPlan $plan) { return }
    if (-not (Confirm-WTApply `
            "Applying will move $($plan.Count) file(s) as planned above.")) {
        return
    }
    try {
        $result = Invoke-WTStoragePlan -Plan $plan -Apply @invokeArgs
        Write-Host ''
        Write-Host ("Done: {0} file(s) organised." -f $result.count) `
            -ForegroundColor Green
        Write-Host "Journal: $($result.journal_path)"
        Write-Host 'Undo everything with (PowerShell in this folder):'
        Write-Host "  . .\lib\Storage.ps1"
        Write-Host "  Undo-WTStoragePlan -JournalPath $(ConvertTo-WTQuotedArgument ([string]$result.journal_path))"
    } catch {
        Write-Host "Apply stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Any moves that landed are in the journal printed'
        Write-Host 'above and can be undone. Nothing was deleted.'
    }
}

function Invoke-WTDuplicatesAction {
    Write-Host ''
    Write-Host '=== Find duplicate files ===' -ForegroundColor Cyan
    Write-Host 'Verified by size + SHA256, never by name. Extra copies'
    Write-Host 'move to WinTune-Quarantine on the same drive -- a move,'
    Write-Host 'never a delete -- and stay restorable via undo.'
    $defaultRoot = Join-Path $env:USERPROFILE 'Downloads'
    $folder = (Read-WTLine `
        "Folder to scan [Enter = $defaultRoot]").Trim('"')
    if (-not $folder) { $folder = $defaultRoot }
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
        Write-Host "Folder not found: $folder -- nothing done."
        return
    }
    try {
        Write-Host "Scanning $folder (read-only; hashing can take a while)..."
        $scan = Get-WTDuplicateScan -Roots @($folder)
        $planResult = Get-WTDuplicatePlan -Scan $scan
        $exported = Export-WTDuplicatePlan -Scan $scan `
            -PlanResult $planResult
    } catch {
        Write-Host "Scan stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Nothing was moved.'
        return
    }
    $plan = @($planResult.plan)
    if ($plan.Count -eq 0) {
        Write-Host 'Good news: no verified duplicates found here.'
        Write-Host 'Nothing to quarantine.'
        return
    }
    Write-Host ''
    Write-Host ("Plan: {0} duplicate group(s); {1} extra cop(ies), {2} GB reclaimable after quarantine." -f `
        @($planResult.groups).Count, $plan.Count,
        $planResult.reclaimable_gb)
    Write-Host 'One copy of each file is always kept in place.'
    Show-WTPlanPreview $plan
    Write-Host "Full plan file: $($exported.txt)"
    if (Test-WTCfaBlocksPlan $plan) { return }
    if (-not (Confirm-WTApply `
            "Applying will quarantine $($plan.Count) extra cop(ies); nothing is deleted.")) {
        return
    }
    $quarantineRoots = @($plan | ForEach-Object {
        ([string]$_.to).Substring(0, 2) + '\WinTune-Quarantine'
    } | Select-Object -Unique)
    try {
        $result = Invoke-WTStoragePlan -Plan $plan -Apply `
            -AllowedSourceRoots @($folder) `
            -AllowedDestinationRoots $quarantineRoots `
            -AllowOrganisedSources
        Write-Host ''
        Write-Host ("Done: {0} extra cop(ies) quarantined." -f $result.count) `
            -ForegroundColor Green
        Write-Host 'Space is reclaimed only when YOU later delete the'
        Write-Host 'quarantine folder yourself -- WinTune never does.'
        Write-Host "Journal: $($result.journal_path)"
        Write-Host 'Undo everything with (PowerShell in this folder):'
        Write-Host "  . .\lib\Storage.ps1"
        Write-Host "  Undo-WTStoragePlan -JournalPath $(ConvertTo-WTQuotedArgument ([string]$result.journal_path))"
    } catch {
        Write-Host "Apply stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Any moves that landed are in the journal printed'
        Write-Host 'above and can be undone. Nothing was deleted.'
    }
}

function Invoke-WTRelocateAction {
    Write-Host ''
    Write-Host '=== Relocate a heavy folder ===' -ForegroundColor Cyan
    Write-Host 'Moves a whole folder (same drive = instant), leaves a'
    Write-Host 'shortcut where it was, journals first, verified after.'
    Write-Host 'Close apps using files inside it first. Project files'
    Write-Host 'with absolute paths may need relinking afterwards.'
    $source = (Read-WTLine 'Folder to move (full path)').Trim('"')
    if (-not $source) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    $destParent = (Read-WTLine `
        'Move it INTO which folder? (full path)').Trim('"')
    if (-not $destParent) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    try {
        # Dry-run first: validates + measures, moves nothing.
        $dry = Move-WTFolder -Source $source `
            -DestinationParent $destParent -LeaveShortcut
    } catch {
        Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Nothing was moved.'
        return
    }
    if (-not (Confirm-WTApply `
            "Applying will move '$source' into '$destParent' as planned above.")) {
        return
    }
    try {
        $result = Move-WTFolder -Source $source `
            -DestinationParent $destParent -LeaveShortcut -Apply
        Write-Host ''
        Write-Host 'Done: folder moved and verified.' -ForegroundColor Green
        Write-Host "Journal: $($result.journal_path)"
        Write-Host 'Undo everything with (PowerShell in this folder):'
        Write-Host "  . .\lib\Relocate.ps1"
        Write-Host "  Undo-WTFolderMove -JournalPath $(ConvertTo-WTQuotedArgument ([string]$result.journal_path))"
    } catch {
        Write-Host "Apply stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Check the journal printed above; nothing was'
        Write-Host 'auto-deleted.'
    }
}

function Invoke-WTMergeAction {
    Write-Host ''
    Write-Host '=== Merge folders into one ===' -ForegroundColor Cyan
    Write-Host 'Several folders (e.g. Photos 2, Photos 3) become one.'
    Write-Host 'Same-name different files are kept both, renamed'
    Write-Host "'name (2)'; exact duplicates are kept aside in"
    Write-Host 'WinTune-Quarantine, never deleted; shortcuts and open'
    Write-Host 'files stay where they are and are reported.'
    $sources = [System.Collections.ArrayList]@()
    while ($true) {
        $line = (Read-WTLine `
            'Folder to merge (full path, Enter when done)').Trim('"')
        if (-not $line) { break }
        [void]$sources.Add($line)
    }
    if ($sources.Count -eq 0) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    $destination = (Read-WTLine `
        'Merge INTO which folder? (full path)').Trim('"')
    if (-not $destination) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    try {
        # Dry-run first: validates + scans + hashes, moves nothing.
        $dry = Merge-WTFolders -Sources @($sources) `
            -Destination $destination -AllowCrossDrive
    } catch {
        Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Nothing was moved.'
        return
    }
    $plan = $dry.plan
    if ($plan.cross_drive) {
        Write-Host ''
        Write-Host 'CROSS-DRIVE: this copies every byte from the' -ForegroundColor Yellow
        Write-Host 'other drive and can take a long time. Keep this'
        Write-Host 'window open until it finishes.'
    }
    $moveEntries = @($plan.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    if ($moveEntries.Count -eq 0) {
        Write-Host 'Good news: nothing needs merging here.'
        return
    }
    if (Test-WTCfaBlocksPlan $moveEntries) { return }
    if (-not (Confirm-WTApply `
            "Applying will merge $($sources.Count) folder(s) into '$destination' as planned above.")) {
        return
    }
    try {
        $result = Invoke-WTMergePlan -Plan $plan -Apply
        Write-Host ''
        Write-Host 'Done: folders merged and verified.' -ForegroundColor Green
        Write-Host "Journal: $($result.journal_path)"
        Write-Host 'Undo everything with (PowerShell in this folder):'
        Write-Host "  . .\lib\MergeFolders.ps1"
        Write-Host "  Undo-WTMergeFolders -JournalPath $(ConvertTo-WTQuotedArgument ([string]$result.journal_path))"
    } catch {
        Write-Host "Apply stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Check the journal printed above; nothing was'
        Write-Host 'auto-deleted, and Undo puts back what landed.'
    }
}

function Invoke-WTPhotosAction {
    Write-Host ''
    Write-Host '=== Organise photos by date taken ===' -ForegroundColor Cyan
    Write-Host 'HEIC/JPG/MOV files are renamed YYYY-MM-DD_HHmmss_name'
    Write-Host 'and filed under YYYY\MM using the date inside each'
    Write-Host 'file (EXIF / creation_time), never the modified date.'
    Write-Host 'Files with no date inside are labelled and skipped.'
    Write-Host 'Nothing is converted; duplicates are quarantined,'
    Write-Host 'never deleted.'
    $source = (Read-WTLine 'Photo folder (full path)').Trim('"')
    if (-not $source) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    $destination = (Read-WTLine `
        'Organise INTO which folder? (full path; same folder = in place)').Trim('"')
    if (-not $destination) {
        Write-Host 'Cancelled -- nothing was moved.'
        return
    }
    $fallbackAnswer = Read-WTLine `
        'Files with no date inside: type FALLBACK to use modified date (labelled), Enter to skip them'
    $fallback = ($fallbackAnswer -ceq 'FALLBACK')
    try {
        $dry = Organise-WTPhotos -Source $source `
            -Destination $destination -AllowCrossDrive `
            -FallbackModified:$fallback
    } catch {
        Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Nothing was moved.'
        return
    }
    $plan = $dry.plan
    if ($plan.cross_drive) {
        Write-Host ''
        Write-Host 'CROSS-DRIVE: this copies every byte from the' -ForegroundColor Yellow
        Write-Host 'other drive and can take a long time. Keep this'
        Write-Host 'window open until it finishes.'
    }
    $moveEntries = @($plan.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    if ($moveEntries.Count -eq 0) {
        Write-Host 'Good news: nothing needs organising here.'
        return
    }
    if (Test-WTCfaBlocksPlan $moveEntries) { return }
    if (-not (Confirm-WTApply `
            "Applying will organise $($moveEntries.Count) file(s) into '$destination' as planned above.")) {
        return
    }
    try {
        $result = Invoke-WTPhotoPlan -Plan $plan -Apply
        Write-Host ''
        Write-Host 'Done: photos organised by date taken and verified.' -ForegroundColor Green
        Write-Host "Journal: $($result.journal_path)"
        Write-Host 'Undo everything with (PowerShell in this folder):'
        Write-Host "  . .\lib\PhotoOrganiser.ps1"
        Write-Host "  Undo-WTPhotoOrganise -JournalPath $(ConvertTo-WTQuotedArgument ([string]$result.journal_path))"
    } catch {
        Write-Host "Apply stopped: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host 'Check the journal printed above; nothing was'
        Write-Host 'auto-deleted, and Undo puts back what landed.'
    }
}

function Show-WTActionsMenu {
    while ($true) {
        Write-Host ''
        Write-Host '=== Optional WinTune actions ===' -ForegroundColor Cyan
        Write-Host 'Each one scans first, shows a plan, and only moves'
        Write-Host 'anything after you type APPLY. Undo is always printed.'
        Write-Host '  1  Organise loose files (Documents / Downloads / folder)'
        Write-Host '  2  Find duplicates (quarantine extras, never delete)'
        Write-Host '  3  Relocate a heavy folder (shortcut left behind)'
        Write-Host '  4  Merge folders into one (Photos 2 + Photos 3 -> Photos)'
        Write-Host '  5  Organise photos by date taken (HEIC/JPG/MOV -> YYYY\MM)'
        Write-Host '  Enter  Finish -- change nothing'
        $choice = Read-WTLine 'Choose 1, 2, 3, 4 or 5'
        switch ($choice) {
            '1' { Invoke-WTOrganiseAction }
            '2' { Invoke-WTDuplicatesAction }
            '3' { Invoke-WTRelocateAction }
            '4' { Invoke-WTMergeAction }
            '5' { Invoke-WTPhotosAction }
            default {
                Write-Host 'Finished. Nothing else was changed.'
                return
            }
        }
    }
}

if ($Action) {
    switch ($Action.ToLowerInvariant()) {
        'organise' { Invoke-WTOrganiseAction }
        'duplicates' { Invoke-WTDuplicatesAction }
        'relocate' { Invoke-WTRelocateAction }
        'merge' { Invoke-WTMergeAction }
        'photos' { Invoke-WTPhotosAction }
        default {
            Write-Host "Unknown action '$Action' (organise|duplicates|relocate|merge|photos)."
        }
    }
} else {
    Show-WTActionsMenu
}
