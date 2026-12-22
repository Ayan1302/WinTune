# WinTune dashboard bridge actions -- structured JSON in/out.
#
# Called ONLY by the local bridge server (wintune_next/bridge.py),
# which WinTune.exe / WinTune.bat start on 127.0.0.1 with a one-time
# token. This script is not a user entry point: the request arrives
# as a JSON file (never interpolated into a command line) and the
# result leaves as one WINTUNE-BRIDGE-JSON:{...} line.
#
# Same safety contract as actions.ps1: plan first (read-only),
# apply only with a plan the bridge stored server-side after the
# user saw the summary and clicked Apply, journal-first, verified,
# undo by journal, quarantine never deletes, protected paths /
# shortcuts / game/app/system folders refused by lib/ checks.
# Controlled Folder Access blocks stop before any move with calm
# allow-app guidance -- never turn Defender or CFA off.

param(
    [Parameter(Mandatory)][string]$RequestPath
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

function Send-WTBridgeResult {
    param([hashtable]$Result)
    $json = $Result | ConvertTo-Json -Depth 8 -Compress
    Write-Output "WINTUNE-BRIDGE-JSON:$json"
}

try {
    $req = Get-Content -LiteralPath $RequestPath -Raw `
        -Encoding UTF8 | ConvertFrom-Json
} catch {
    Send-WTBridgeResult @{ ok = $false
        message = 'Invalid bridge request. Nothing was changed.' }
    return
}

foreach ($lib in @('lib\Storage.ps1', 'lib\Duplicates.ps1',
                   'lib\Relocate.ps1', 'lib\MergeFolders.ps1',
                   'lib\PhotoOrganiser.ps1', 'lib\Network.ps1')) {
    if (-not (Test-Path (Join-Path $root $lib))) {
        Send-WTBridgeResult @{ ok = $false
            message = "I can't find $lib next to bridge-actions.ps1. Re-run WinTune.exe / WinTune.bat from the unzipped folder." }
        return
    }
}
# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $root 'lib\Storage.ps1')
. (Join-Path $root 'lib\Duplicates.ps1')
. (Join-Path $root 'lib\Relocate.ps1')
. (Join-Path $root 'lib\MergeFolders.ps1')
. (Join-Path $root 'lib\PhotoOrganiser.ps1')
. (Join-Path $root 'lib\Network.ps1')

function Test-WTBridgePhaseAllowed {
    <# Phase allowlist per action. Handlers treat 'plan' as preview
       and anything else as apply, so an unknown/missing phase must
       be refused HERE -- it must never fall through to apply. #>
    param([string]$Action, [string]$Phase)
    $allowed = @{
        'organise'   = @('plan', 'apply')
        'duplicates' = @('plan', 'apply')
        'relocate'   = @('plan', 'apply')
        'merge'      = @('plan', 'apply')
        'photos'     = @('plan', 'apply')
        'network'    = @('plan', 'apply')
        'undo'       = @('apply')
        'measure'    = @('plan')
        'profile'    = @('state', 'apply-item', 'undo-item')
    }
    if (-not $allowed.ContainsKey($Action)) { return $false }
    return ($Phase -in $allowed[$Action])
}

function Get-WTBridgePlanSummary {
    param([object[]]$Plan, [string]$Destination)
    $totalMB = 0.0
    foreach ($entry in @($Plan)) {
        if ($null -ne $entry.size_mb) {
            $totalMB += [double]$entry.size_mb }
    }
    $preview = @($Plan | Select-Object -First 10 | ForEach-Object {
        @{ from = [string]$_.from; to = [string]$_.to } })
    return @{
        count = @($Plan).Count
        total_mb = [math]::Round($totalMB, 1)
        destination = $Destination
        preview = $preview
        more = [math]::Max(0, @($Plan).Count - 10)
    }
}

function Test-WTBridgeCfa {
    <# Returns calm CFA guidance string, or $null if not blocking. #>
    param([object[]]$Plan)
    try { $pre = Get-WTStoragePlanPreflight -Plan $Plan }
    catch { return $null }
    if (-not $pre.cfa_blocking) { return $null }
    return ('Stopped before moving anything: Windows Controlled ' +
        'Folder Access is protecting this folder, and this app is ' +
        'not in its allowed list yet. That protection is doing its ' +
        'job -- do NOT turn it or Defender off. To allow WinTune ' +
        'through: Windows Security > Virus & threat protection > ' +
        'Ransomware protection > Allow an app through Controlled ' +
        'folder access > add WinTune.exe (or powershell.exe for ' +
        'the .bat path), then preview again. Your plan is unchanged.')
}


function ConvertTo-WTBridgeCalmError {
    <# Map raw Windows/PowerShell errors to mom-calm copy.
       Raw text travels separately as `details` for the dashboard
       Advanced/details toggle; it is never the main message. #>
    param([string]$Raw)
    if ($Raw -match '(?i)controlled folder access|ransomware protection') {
        return @{ error_code = 'controlled_folder_access'
            message = 'Stopped before changing anything: Windows Controlled Folder Access is protecting this folder, and WinTune is not in its allowed list yet. That protection is doing its job -- do not turn it or Defender off. To allow WinTune: Windows Security > Virus & threat protection > Ransomware protection > Allow an app through Controlled folder access, add WinTune.exe (or powershell.exe for the .bat path), then preview again. Nothing was changed.' }
    }
    if ($Raw -match '(?i)cim resource|access to a cim|set-netconnectionprofile|networkcategory|not running powershell elevated|requires elevation|administrator permission|0x80041003|access denied|access is denied|unauthorizedaccess|permission denied') {
        return @{ error_code = 'admin_required'; requires_admin = $true
            message = 'This one needs administrator permission. Nothing was changed. Choose "Reopen WinTune with permission" and Windows will ask you to approve; WinTune then reopens this same results dashboard, and you preview and confirm again before anything changes.' }
    }
    if ($Raw -match '(?i)relocation refused:\s*(.+?)\s*Nothing moved\.?$') {
        return @{ error_code = 'relocate_refused'
            message = "WinTune will not move this folder. $($Matches[1]) Nothing was moved." }
    }
    return @{ error_code = 'action_failed'
        message = 'WinTune stopped before finishing that step, so it did not apply the change. Nothing was changed unless an Undo button or journal is shown. You can preview again, or open the technical details below if you want help diagnosing it.' }
}

function Invoke-WTBridgeOrganise {
    param($Req)
    if ($Req.phase -eq 'plan') {
        $label = ''
        $invokeArgs = @{}
        if ($Req.params.target -eq 'documents') {
            $label = 'Documents'
            $inventory = Get-WTDocumentsInventory
            $planResult = Get-WTDocumentsPlan -Inventory $inventory
        } else {
            $folder = if ($Req.params.target -eq 'downloads') {
                Join-Path $env:USERPROFILE 'Downloads'
            } else { [string]$Req.params.path }
            if (-not (Test-Path -LiteralPath $folder `
                    -PathType Container)) {
                return @{ ok = $false
                    message = "Folder not found: $folder -- nothing done." }
            }
            $label = $folder
            $inventory = Get-WTDriveInventory -Root $folder
            $planResult = Get-WTDrivePlan -Inventory $inventory
            $invokeArgs = @{
                allowed_source_roots = @($inventory.root)
                allowed_destination_roots = @(
                    (Join-Path $inventory.root 'Organised'))
            }
        }
        $plan = @($planResult.plan)
        $summary = Get-WTBridgePlanSummary $plan `
            "Organised\<Category>\<Year> under $label"
        $summary.label = $label
        $cfa = Test-WTBridgeCfa $plan
        return @{ ok = $true; summary = $summary
                  plan = @{ entries = $plan; invoke = $invokeArgs }
                  message = if ($plan.Count -eq 0) {
                      "Good news: no loose files to organise in $label. This folder is already tidy."
                  } elseif ($cfa) { $cfa } else {
                      "Preview only -- nothing has moved. Apply will file $($plan.Count) file(s) as shown, journal-first, with an Undo button afterwards."
                  } }
    }
    $plan = @($Req.plan.entries)
    $cfa = Test-WTBridgeCfa $plan
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $invokeArgs = @{}
    if ($Req.plan.invoke.allowed_source_roots) {
        $invokeArgs.AllowedSourceRoots =
            @($Req.plan.invoke.allowed_source_roots)
        $invokeArgs.AllowedDestinationRoots =
            @($Req.plan.invoke.allowed_destination_roots)
    }
    $result = Invoke-WTStoragePlan -Plan $plan -Apply @invokeArgs
    return @{ ok = $true; count = $result.count
              journal_path = $result.journal_path
              undo_kind = 'storage'
              message = "Done: $($result.count) file(s) organised. Nothing was deleted; Undo puts everything back." }
}

function Invoke-WTBridgeDuplicates {
    param($Req)
    if ($Req.phase -eq 'plan') {
        $folder = if ($Req.params.path) {
            [string]$Req.params.path
        } else { Join-Path $env:USERPROFILE 'Downloads' }
        if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
            return @{ ok = $false
                message = "Folder not found: $folder -- nothing done." }
        }
        $scan = Get-WTDuplicateScan -Roots @($folder)
        $planResult = Get-WTDuplicatePlan -Scan $scan
        $plan = @($planResult.plan)
        $summary = Get-WTBridgePlanSummary $plan `
            'WinTune-Quarantine on the same drive (a move, never a delete)'
        $summary.groups = @($planResult.groups).Count
        $summary.reclaimable_gb = $planResult.reclaimable_gb
        $summary.label = $folder
        $cfa = Test-WTBridgeCfa $plan
        return @{ ok = $true; summary = $summary
                  plan = @{ entries = $plan; folder = $folder }
                  message = if ($plan.Count -eq 0) {
                      'Good news: no verified duplicates found here. Nothing to quarantine.'
                  } elseif ($cfa) { $cfa } else {
                      "Preview only -- nothing has moved. One copy of each file always stays in place; Apply quarantines $($plan.Count) extra cop(ies). Space is reclaimed only when YOU later delete the quarantine folder."
                  } }
    }
    $plan = @($Req.plan.entries)
    $cfa = Test-WTBridgeCfa $plan
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $quarantineRoots = @($plan | ForEach-Object {
        ([string]$_.to).Substring(0, 2) + '\WinTune-Quarantine'
    } | Select-Object -Unique)
    $result = Invoke-WTStoragePlan -Plan $plan -Apply `
        -AllowedSourceRoots @([string]$Req.plan.folder) `
        -AllowedDestinationRoots $quarantineRoots `
        -AllowOrganisedSources
    return @{ ok = $true; count = $result.count
              journal_path = $result.journal_path
              undo_kind = 'storage'
              message = "Done: $($result.count) extra cop(ies) quarantined -- nothing deleted. Undo restores every copy." }
}

function Invoke-WTBridgeRelocate {
    param($Req)
    $source = [string]$Req.params.source
    $destParent = [string]$Req.params.destination_parent
    if ($Req.phase -eq 'plan') {
        # Cross-drive is previewable from the dashboard (v1.15.0):
        # validate WITH -AllowCrossDrive so the user sees the real
        # plan (size/count/free space) plus strong warnings, and
        # Apply stays locked behind the acknowledgement checkbox.
        # Every other refusal still surfaces specific + calm.
        $check = Get-WTRelocatePlan -Source $source `
            -DestinationParent $destParent -LeaveShortcut `
            -AllowCrossDrive
        if (-not $check.ok) {
            return Send-WTBridgeRelocateRefusal $check
        }
        try {
            # Dry-run: validates + measures + free-space check,
            # moves nothing.
            $dry = Move-WTFolder -Source $source `
                -DestinationParent $destParent -LeaveShortcut `
                -AllowCrossDrive
        } catch {
            return ConvertTo-WTBridgeRelocateFailure `
                ([string]$_.Exception.Message) $null
        }
        $cross = [bool]$dry.plan.cross_drive
        $totalBytes = [long]$dry.stats.total_bytes
        $freeBytes = $dry.destination_free_bytes
        $sizeGb = [math]::Round($totalBytes / 1GB, 2)
        $freeGb = if ($null -ne $freeBytes) {
            [math]::Round([long]$freeBytes / 1GB, 2) } else { $null }
        $message = if ($cross) {
            ("Preview only -- nothing has moved. This move copies " +
             "every byte: $($dry.stats.file_count) file(s), " +
             "$sizeGb GB, from $source to " +
             "$($dry.plan.destination)" +
             $(if ($null -ne $freeGb) {
                 " (destination drive has $freeGb GB free)" }
               else { '' }) +
             ". It can take a long time for a big folder. Close " +
             "the game/app and launcher using it first; a launcher " +
             "may need relinking afterwards. A shortcut is left " +
             "where the folder was, the copy is verified, and Undo " +
             "copies it back (also a long copy). Tick the " +
             "understanding box below to unlock Apply.")
        } else {
            'Preview only -- nothing has moved. Apply moves the whole folder, leaves a shortcut where it was, verifies, and offers Undo. Close apps using files inside it first; project files with absolute paths may need relinking.'
        }
        return @{ ok = $true
                  summary = @{
                      count = $dry.stats.file_count
                      total_mb = [math]::Round(
                          [double]$totalBytes / 1MB, 1)
                      total_bytes = $totalBytes
                      total_gb = $sizeGb
                      destination = [string]$dry.plan.destination
                      destination_free_bytes = $freeBytes
                      destination_free_gb = $freeGb
                      source = $source
                      cross_drive = $cross
                      requires_acknowledgement = $cross
                      warnings = @($dry.plan.warnings)
                      label = $source
                      preview = @(@{ from = $source
                                     to = [string]$dry.plan.destination })
                      more = 0 }
                  plan = @{ source = $source
                            destination_parent = $destParent
                            allow_cross_drive = $cross
                            total_bytes = $totalBytes
                            file_count = $dry.stats.file_count }
                  message = $message }
    }
    # Apply: only the server-side stored plan decides whether
    # cross-drive was previewed/acknowledged; re-validate paths,
    # protected folders and free space before anything moves.
    $allowCross = [bool]$Req.plan.allow_cross_drive
    $check = Get-WTRelocatePlan -Source $source `
        -DestinationParent $destParent -LeaveShortcut `
        -AllowCrossDrive:$allowCross
    if (-not $check.ok) {
        return Send-WTBridgeRelocateRefusal $check
    }
    $journalDir = Join-Path $root 'backups\relocate'
    $started = Get-Date
    try {
        $result = Move-WTFolder -Source $source `
            -DestinationParent $destParent -LeaveShortcut `
            -AllowCrossDrive:$allowCross -Apply
    } catch {
        $journalPath = $null
        if (Test-Path -LiteralPath $journalDir) {
            $newest = Get-ChildItem -LiteralPath $journalDir `
                -Filter 'relocate-*.json' -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTime -ge $started.AddSeconds(-2) } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($newest) { $journalPath = $newest.FullName }
        }
        return ConvertTo-WTBridgeRelocateFailure `
            ([string]$_.Exception.Message) $journalPath
    }
    $cross = [bool]$result.plan.cross_drive
    return @{ ok = $true; journal_path = $result.journal_path
              undo_kind = 'relocate'
              cross_drive = $cross
              total_bytes = [long]$result.stats.total_bytes
              source = $source
              destination = [string]$result.plan.destination
              message = if ($cross) {
                  'Done: folder copied to the other drive and verified, shortcut left behind. Undo copies every byte back, so it can also take a long time.'
              } else {
                  'Done: folder moved and verified, shortcut left behind. Undo moves it back.' } }
}

function Send-WTBridgeRelocateRefusal {
    param($Check)
    $details = @($Check.refusal_details | ForEach-Object {
        @{ code = [string]$_.code; message = [string]$_.message
           calm = [string]$_.calm
           suggestion = [string]$_.suggestion } })
    $why = ($details | ForEach-Object {
        "$($_.calm) $($_.suggestion)" }) -join ' '
    $code = if (@($details | Where-Object {
            $_.code -eq 'insufficient_space' }).Count) {
        'insufficient_space' } else { 'relocate_refused' }
    return @{ ok = $false; error_code = $code
              refusals = $details
              message = "WinTune will not move this folder. $why Nothing was moved."
              details = (@($Check.refusals) -join ' ') }
}

function ConvertTo-WTBridgeRelocateFailure {
    <# Calm failure/partial state: never auto-delete, journal named. #>
    param([string]$Raw, [string]$JournalPath)
    if ($Raw -match '(?i)not enough free space') {
        return @{ ok = $false; error_code = 'insufficient_space'
                  journal_path = $JournalPath
                  message = 'Not enough free space on the destination drive for this folder, so WinTune did not start (or finish) the copy. Nothing was auto-deleted. Free up space on that drive yourself, or choose a destination drive with more room, then preview again.'
                  details = $Raw }
    }
    $journalNote = if ($JournalPath) {
        " The journal records the exact state: $JournalPath."
    } else { '' }
    return @{ ok = $false; error_code = 'relocate_failed'
              journal_path = $JournalPath
              message = ("The move did not finish cleanly, so treat " +
                  "both locations with care: the original may still " +
                  "be intact and a partial copy may exist at the " +
                  "destination. Nothing was auto-deleted.$journalNote " +
                  "Check both folders before retrying or deleting " +
                  "anything yourself; close apps using the folder " +
                  "first.")
              details = $Raw }
}

function Invoke-WTBridgeMerge {
    param($Req)
    $sources = @($Req.params.sources | ForEach-Object { [string]$_ })
    $destination = [string]$Req.params.destination
    if ($Req.phase -eq 'plan') {
        # Cross-drive is previewable (like relocate v1.15.0): the
        # plan shows counts/size/free space, Apply stays locked
        # behind the acknowledgement checkbox in the dashboard
        # and the bridge server-side plan flag.
        $plan = Get-WTMergePlan -Sources $sources `
            -Destination $destination -AllowCrossDrive
        if (-not $plan.ok) {
            $details = @($plan.refusal_details | ForEach-Object {
                @{ code = [string]$_.code
                   message = [string]$_.message
                   calm = [string]$_.calm
                   suggestion = [string]$_.suggestion } })
            $why = ($details | ForEach-Object {
                "$($_.calm) $($_.suggestion)" }) -join ' '
            $code = if (@($details | Where-Object {
                    $_.code -eq 'insufficient_space' }).Count) {
                'insufficient_space' } else { 'merge_refused' }
            return @{ ok = $false; error_code = $code
                      refusals = $details
                      message = "WinTune will not merge these folders. $why Nothing was moved."
                      details = (@($plan.refusals) -join ' ') }
        }
        $s = $plan.summary
        $summary = @{
            count = $s.count; total_mb = $s.total_mb
            total_bytes = $s.total_bytes; total_gb = $s.total_gb
            destination = $destination
            destination_free_bytes = $s.destination_free_bytes
            destination_free_gb = $s.destination_free_gb
            source_count = $s.source_count
            renamed_count = $s.renamed_count
            duplicate_count = $s.duplicate_count
            duplicate_bytes = $s.duplicate_bytes
            skipped_count = $s.skipped_count
            cross_drive = [bool]$plan.cross_drive
            requires_acknowledgement = [bool]$plan.cross_drive
            warnings = @($plan.warnings)
            label = ($sources -join ', ')
            preview = @($s.preview); more = $s.more
        }
        $moveEntries = @($plan.entries |
            Where-Object { $_.action -in @('move', 'duplicate') })
        $cfa = Test-WTBridgeCfa $moveEntries
        $message = if ($cfa) { $cfa }
            elseif ($s.count -eq 0 -and $s.duplicate_count -eq 0) {
                'Preview only -- nothing has moved. No files need merging here (anything skipped stays where it is, as listed).'
            } else {
                ("Preview only -- nothing has moved. Apply merges " +
                 "$($s.count) file(s) into $destination" +
                 $(if ($s.renamed_count) {
                     "; $($s.renamed_count) same-name file(s) kept both, renamed 'name (2)'" } else { '' }) +
                 $(if ($s.duplicate_count) {
                     "; $($s.duplicate_count) exact duplicate(s) kept aside in WinTune-Quarantine, never deleted" } else { '' }) +
                 $(if ($s.skipped_count) {
                     "; $($s.skipped_count) skipped file(s) stay where they are" } else { '' }) +
                 $(if ($plan.cross_drive) {
                     '. This copies every byte from the other drive and can take a long time -- tick the understanding box to unlock Apply' } else { '' }) +
                 '. Journal first, verified after, Undo restores the original folders.')
            }
        return @{ ok = $true; summary = $summary
                  plan = $plan; message = $message }
    }
    # Apply: only the server-side stored plan runs, and only for
    # the exact sources/destination that were previewed.
    $plan = $Req.plan
    $planSources = @($plan.sources | ForEach-Object { [string]$_ })
    if (($planSources -join "`n") -ne ($sources -join "`n") -or
            [string]$plan.destination -ne $destination) {
        return @{ ok = $false; error_code = 'merge_refused'
                  message = 'That preview does not match these folders. Preview the plan again -- nothing was moved.' }
    }
    $moveEntries = @($plan.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    $cfa = Test-WTBridgeCfa $moveEntries
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $journalDir = Join-Path $root 'backups\merge'
    $started = Get-Date
    try {
        $result = Invoke-WTMergePlan -Plan $plan -Apply
    } catch {
        $journalPath = $null
        if (Test-Path -LiteralPath $journalDir) {
            $newest = Get-ChildItem -LiteralPath $journalDir `
                -Filter 'merge-*.json' -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTime -ge $started.AddSeconds(-2) } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($newest) { $journalPath = $newest.FullName }
        }
        $raw = [string]$_.Exception.Message
        if ($raw -match '(?i)not enough free space') {
            return @{ ok = $false
                      error_code = 'insufficient_space'
                      journal_path = $journalPath
                      message = 'Not enough free space on the destination drive, so WinTune did not start (or finish) the merge. Nothing was auto-deleted. Free up space there yourself, or choose another drive, then preview again.'
                      details = $raw }
        }
        $journalNote = if ($journalPath) {
            " The journal records the exact state: $journalPath, and Undo puts back anything that landed."
        } else { '' }
        return @{ ok = $false; error_code = 'merge_failed'
                  journal_path = $journalPath
                  undo_kind = if ($journalPath) { 'merge' } else { $null }
                  message = ("The merge did not finish cleanly, so treat both locations with care. Nothing was auto-deleted.$journalNote Check the folders before retrying; close apps using them first.")
                  details = $raw }
    }
    return @{ ok = $true; journal_path = $result.journal_path
              undo_kind = 'merge'
              cross_drive = [bool]$plan.cross_drive
              total_bytes = [long]$plan.summary.total_bytes
              destination = $destination
              message = ("Done: $($result.count) file(s) merged into $destination and verified" +
                  $(if ($result.duplicate_count) {
                      "; $($result.duplicate_count) exact duplicate(s) kept aside in WinTune-Quarantine, never deleted" } else { '' }) +
                  $(if ($result.skipped_count) {
                      "; $($result.skipped_count) skipped file(s) stayed where they were" } else { '' }) +
                  '. Undo restores the original folders.') }
}

function Invoke-WTBridgePhotos {
    param($Req)
    $source = [string]$Req.params.source
    $destination = [string]$Req.params.destination
    $fallback = [bool]$Req.params.fallback_modified
    if ($Req.phase -eq 'plan') {
        $plan = Get-WTPhotoPlan -Source $source `
            -Destination $destination -AllowCrossDrive `
            -FallbackModified:$fallback
        if (-not $plan.ok) {
            $details = @($plan.refusal_details | ForEach-Object {
                @{ code = [string]$_.code
                   message = [string]$_.message
                   calm = [string]$_.calm
                   suggestion = [string]$_.suggestion } })
            $why = ($details | ForEach-Object {
                "$($_.calm) $($_.suggestion)" }) -join ' '
            $code = if (@($details | Where-Object {
                    $_.code -eq 'insufficient_space' }).Count) {
                'insufficient_space' } else { 'photos_refused' }
            return @{ ok = $false; error_code = $code
                      refusals = $details
                      message = "WinTune will not organise these photos. $why Nothing was moved."
                      details = (@($plan.refusals) -join ' ') }
        }
        $s = $plan.summary
        $summary = @{
            count = $s.count; total_mb = $s.total_mb
            total_bytes = $s.total_bytes; total_gb = $s.total_gb
            destination = $destination
            destination_free_bytes = $s.destination_free_bytes
            destination_free_gb = $s.destination_free_gb
            renamed_count = $s.renamed_count
            duplicate_count = $s.duplicate_count
            duplicate_bytes = $s.duplicate_bytes
            skipped_count = $s.skipped_count
            missing_date_count = $s.missing_date_count
            fallback_count = $s.fallback_count
            already_count = $s.already_count
            years = @($s.years)
            cross_drive = [bool]$plan.cross_drive
            requires_acknowledgement = [bool]$plan.cross_drive
            warnings = @($plan.warnings)
            label = $source
            preview = @($s.preview); more = $s.more
        }
        $moveEntries = @($plan.entries |
            Where-Object { $_.action -in @('move', 'duplicate') })
        $cfa = Test-WTBridgeCfa $moveEntries
        $message = if ($cfa) { $cfa }
            elseif ($s.count -eq 0 -and $s.duplicate_count -eq 0) {
                'Preview only -- nothing has moved. No photos need organising here (already-organised and skipped files stay where they are, as listed).'
            } else {
                ("Preview only -- nothing has moved. Apply renames/files " +
                 "$($s.count) file(s) by date taken into $destination\YYYY\MM" +
                 $(if ($s.missing_date_count) {
                     "; $($s.missing_date_count) file(s) have no date inside and stay put, labelled -- never guessed" } else { '' }) +
                 $(if ($s.fallback_count) {
                     "; $($s.fallback_count) file(s) use the labelled modified-date fallback you ticked" } else { '' }) +
                 $(if ($s.duplicate_count) {
                     "; $($s.duplicate_count) exact duplicate(s) kept aside in WinTune-Quarantine, never deleted" } else { '' }) +
                 $(if ($plan.cross_drive) {
                     '. This copies every byte from the other drive and can take a long time -- tick the understanding box to unlock Apply' } else { '' }) +
                 '. Journal first, verified after, Undo restores original names and locations.')
            }
        return @{ ok = $true; summary = $summary
                  plan = $plan; message = $message }
    }
    $plan = $Req.plan
    if ([string]$plan.source -ne $source -or
            [string]$plan.destination -ne $destination -or
            [bool]$plan.fallback_modified -ne $fallback) {
        return @{ ok = $false; error_code = 'photos_refused'
                  message = 'That preview does not match these folders. Preview the plan again -- nothing was moved.' }
    }
    $moveEntries = @($plan.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    $cfa = Test-WTBridgeCfa $moveEntries
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $journalDir = Join-Path $root 'backups\photos'
    $started = Get-Date
    try {
        $result = Invoke-WTPhotoPlan -Plan $plan -Apply
    } catch {
        $journalPath = $null
        if (Test-Path -LiteralPath $journalDir) {
            $newest = Get-ChildItem -LiteralPath $journalDir `
                -Filter 'photos-*.json' -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTime -ge $started.AddSeconds(-2) } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($newest) { $journalPath = $newest.FullName }
        }
        $raw = [string]$_.Exception.Message
        if ($raw -match '(?i)not enough free space') {
            return @{ ok = $false
                      error_code = 'insufficient_space'
                      journal_path = $journalPath
                      message = 'Not enough free space on the destination drive, so WinTune did not start (or finish) organising. Nothing was auto-deleted. Free up space there yourself, or choose another drive, then preview again.'
                      details = $raw }
        }
        $journalNote = if ($journalPath) {
            " The journal records the exact state: $journalPath, and Undo puts back anything that landed."
        } else { '' }
        return @{ ok = $false; error_code = 'photos_failed'
                  journal_path = $journalPath
                  undo_kind = if ($journalPath) { 'photos' } else { $null }
                  message = ("Organising did not finish cleanly, so treat both locations with care. Nothing was auto-deleted.$journalNote Check the folders before retrying; close apps using them first.")
                  details = $raw }
    }
    return @{ ok = $true; journal_path = $result.journal_path
              undo_kind = 'photos'
              cross_drive = [bool]$plan.cross_drive
              total_bytes = [long]$plan.summary.total_bytes
              destination = $destination
              message = ("Done: $($result.count) file(s) renamed/filed by date taken into $destination and verified" +
                  $(if ($result.duplicate_count) {
                      "; $($result.duplicate_count) exact duplicate(s) kept aside in WinTune-Quarantine, never deleted" } else { '' }) +
                  $(if ($result.skipped_count) {
                      "; $($result.skipped_count) skipped file(s) stayed where they were" } else { '' }) +
                  '. Undo restores original names and locations.') }
}

function Invoke-WTBridgeNetwork {
    param($Req)
    $change = [string]$Req.params.change
    $dns = @('1.1.1.1', '9.9.9.9')
    if ($Req.params.dns_servers) {
        $dns = @($Req.params.dns_servers | ForEach-Object {
            [string]$_ })
    }
    if ($change -notin @('DnsServers', 'NetworkProfilePrivate',
            'NicPowerSavingOff')) {
        return @{ ok = $false
            message = "Unknown network change '$change'. Nothing was changed." }
    }
    if ($change -eq 'DnsServers') {
        if (@($dns).Count -lt 1 -or @($dns).Count -gt 4 -or
                @($dns | Where-Object {
                    -not (Test-WTIPAddressText ([string]$_)) }).Count) {
            return @{ ok = $false
                message = 'DNS servers must be 1-4 valid IP addresses. Nothing was changed.' }
        }
    }
    $what = switch ($change) {
        'DnsServers' { "Set DNS to $($dns -join ', '). Menus/logins/browsing may feel faster; in-game ping does not change." }
        'NetworkProfilePrivate' { 'Set your home network profile Public -> Private. Home network only -- keep Public on cafe/airport Wi-Fi.' }
        'NicPowerSavingOff' { 'Stop Windows powering down the network adapter. WARNING: Wi-Fi may briefly disconnect/reconnect as the adapter resets.' }
    }
    if ($Req.phase -eq 'plan') {
        # Dry-run prints the exact plan and changes nothing.
        Invoke-WTNetworkApply -Change $change -DnsServers $dns | Out-Null
        return @{ ok = $true
                  summary = @{ count = 1; total_mb = 0
                               destination = $what; label = $change
                               preview = @(); more = 0 }
                  plan = @{ change = $change; dns_servers = $dns }
                  message = "Preview only -- nothing has changed. $what Journal written first on Apply; Undo restores the exact previous setting. Network fixes need administrator permission to apply; if this WinTune session does not have it, the dashboard will offer to reopen WinTune with permission -- nothing changes until you preview and confirm again." }
    }
    $journalDir = Join-Path $root 'backups\network'
    $before = @()
    if (Test-Path $journalDir) {
        $before = @(Get-ChildItem $journalDir -Filter 'network-*.json' |
            ForEach-Object { $_.FullName })
    }
    Invoke-WTNetworkApply -Change $change -DnsServers $dns -Apply |
        Out-Null
    $journalPath = $null
    if (Test-Path $journalDir) {
        $new = Get-ChildItem $journalDir -Filter 'network-*.json' |
            Where-Object { $before -notcontains $_.FullName } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($new) { $journalPath = $new.FullName }
    }
    return @{ ok = $true; journal_path = $journalPath
              undo_kind = 'network'
              message = "Done: $what Re-run the network check to prove it helped; Undo restores the previous setting." }
}


function Invoke-WTBridgeMeasure {
    <# Read-only before/after proof metrics (v1.13.0). Only the
       requested checks run; failures yield $null, never a guess.
       No paths, usernames or IP addresses leave this function. #>
    param($Req)
    $checks = @($Req.params.checks | ForEach-Object { [string]$_ })
    $metrics = @{}
    if ($checks -contains 'dns') {
        $times = @()
        foreach ($i in 1..5) {
            try {
                $sw = [System.Diagnostics.Stopwatch]::StartNew()
                Resolve-DnsName -Name 'one.one.one.one' -Type A `
                    -DnsOnly -ErrorAction Stop | Out-Null
                $sw.Stop(); $times += $sw.Elapsed.TotalMilliseconds
            } catch { }
        }
        $metrics.dns_ms = if ($times.Count) {
            [math]::Round((Get-WTMedian ([double[]]$times)), 1)
        } else { $null }
    }
    if ($checks -contains 'profile') {
        try {
            $metrics.profile = [string](
                Get-NetConnectionProfile -ErrorAction Stop |
                Select-Object -First 1).NetworkCategory
        } catch { $metrics.profile = $null }
    }
    if ($checks -contains 'nic') {
        try {
            $active = Get-NetAdapter -ErrorAction Stop |
                Where-Object Status -eq 'Up' | Select-Object -First 1
            $pm = Get-NetAdapterPowerManagement -Name $active.Name `
                -ErrorAction SilentlyContinue
            $metrics.nic_allow_turn_off = if ($pm) {
                ConvertTo-WTNicAllowTurnOff `
                    $pm.AllowComputerToTurnOffDevice
            } else { $null }
        } catch { $metrics.nic_allow_turn_off = $null }
    }
    if ($checks -contains 'gateway') {
        $metrics.gateway_jitter_ms = $null
        $metrics.gateway_loss_pct = $null
        try {
            $cfg = Get-NetIPConfiguration -ErrorAction Stop |
                Where-Object { $_.IPv4DefaultGateway } |
                Select-Object -First 1
            $gateway = [string]$cfg.IPv4DefaultGateway.NextHop
            $times = @(); $sent = 10
            foreach ($i in 1..$sent) {
                $reply = Test-Connection -ComputerName $gateway `
                    -Count 1 -ErrorAction SilentlyContinue
                if ($reply) {
                    $times += [double]$reply.ResponseTime
                }
            }
            if ($times.Count -ge 2) {
                $diffs = @()
                for ($i = 1; $i -lt $times.Count; $i++) {
                    $diffs += [math]::Abs($times[$i] - $times[$i-1])
                }
                $metrics.gateway_jitter_ms = [math]::Round(
                    ($diffs | Measure-Object -Average).Average, 1)
                $metrics.gateway_loss_pct = [math]::Round(
                    100.0 * ($sent - $times.Count) / $sent, 1)
            }
        } catch { }
    }
    return @{ ok = $true; metrics = $metrics
              message = 'Measured read-only for before/after proof.' }
}

function Invoke-WTBridgeUndo {
    param($Req)
    $kind = [string]$Req.params.kind
    $journal = [string]$Req.params.journal_path
    switch ($kind) {
        'storage' { Undo-WTStoragePlan -JournalPath $journal | Out-Null }
        'relocate' { Undo-WTFolderMove -JournalPath $journal | Out-Null }
        'merge' { Undo-WTMergeFolders -JournalPath $journal | Out-Null }
        'photos' { Undo-WTPhotoOrganise -JournalPath $journal | Out-Null }
        'network' { Undo-WTNetworkApply -JournalPath $journal | Out-Null }
        default {
            return @{ ok = $false
                message = "Unknown undo type '$kind'. Nothing was changed." }
        }
    }
    $cross = $false
    if ($kind -in @('relocate', 'merge', 'photos')) {
        try {
            $j = Get-Content -LiteralPath $journal -Raw `
                -Encoding UTF8 | ConvertFrom-Json
            $cross = [bool](($j.PSObject.Properties['same_drive'] -and
                -not $j.same_drive) -or
                ($j.PSObject.Properties['cross_drive'] -and
                 $j.cross_drive))
        } catch { }
    }
    return @{ ok = $true; cross_drive = $cross
              message = if ($cross) {
                  'Undone: folder copied back to its original drive and the shortcut removed.'
              } else {
                  'Undone: everything is back where it started.' } }
}


# --- Declarative profile (v1.21.0) ---------------------------------
# State is read-only and redacted by construction: settings values
# only -- no SSID, gateway, interface name, username or path ever
# leaves Get-WTBridgeProfileState. Apply-item/undo-item handle ONE
# allowlisted system setting each, journal-first under
# backups\profile-system, verified by read-back. The Python layer
# (wintune_next/declarative_profile.py) owns schema validation,
# preview diff, grouping, preferences, apps and the import journal;
# this script re-validates ids/values anyway (defence in depth).

$script:WTBridgePowerPlans = @{
    'balanced'         = '381b4222-f694-41f0-9685-ff5bb260df2e'
    'high-performance' = '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c'
    'power-saver'      = 'a1841308-3541-4fab-bc81-f71556f20b4a'
}

function Get-WTBridgeRegistryValue {
    param([string]$Path, [string]$Name)
    try {
        $props = Get-ItemProperty -Path $Path -Name $Name `
            -ErrorAction Stop
        return $props.$Name
    } catch { return $null }
}

function Set-WTBridgeRegistryValue {
    param([string]$Path, [string]$Name, $Value)
    if ($null -eq $Value) {
        Remove-ItemProperty -Path $Path -Name $Name `
            -ErrorAction SilentlyContinue
        return
    }
    if (-not (Test-Path $Path)) {
        New-Item -Path $Path -Force | Out-Null }
    New-ItemProperty -Path $Path -Name $Name -Value $Value `
        -PropertyType DWord -Force -ErrorAction Stop | Out-Null
    $now = Get-WTBridgeRegistryValue $Path $Name
    if ([int]$now -ne [int]$Value) {
        throw "Registry value $Name did not verify (wanted $Value, re-read $now)."
    }
}

function Get-WTBridgeActiveAdapter {
    $active = Get-NetAdapter -ErrorAction Stop |
        Where-Object Status -eq 'Up' | Select-Object -First 1
    if (-not $active) {
        throw 'No active network adapter found; nothing changed.' }
    return $active
}

function Get-WTBridgeProfileState {
    $settings = @{}
    try {
        $audit = Get-WTNetworkAudit
        $net = @{}
        $servers = @($audit.dns.servers |
            Where-Object { $_ } | ForEach-Object { [string]$_ })
        if ($servers.Count) { $net.dns_servers = $servers }
        if ($audit.network_profile -in @('Private', 'Public')) {
            $net.network_profile = [string]$audit.network_profile }
        if ($null -ne $audit.nic.allow_turn_off) {
            $net.nic_allow_turn_off = [bool]$audit.nic.allow_turn_off }
        if ($net.Count) { $settings.network = $net }
        if ($null -ne $audit.game_mode) {
            $settings.gaming = @{ game_mode = [bool]$audit.game_mode } }
    } catch { }
    try {
        $out = & powercfg.exe /getactivescheme 2>$null
        if ($LASTEXITCODE -eq 0 -and
            ($out -join "`n") -match '[0-9a-fA-F-]{36}') {
            $guid = $Matches[0].ToLowerInvariant()
            foreach ($name in $script:WTBridgePowerPlans.Keys) {
                if ($script:WTBridgePowerPlans[$name] -eq $guid) {
                    if (-not $settings.power) { $settings.power = @{} }
                    $settings.power.plan = $name
                }
            }
        }
    } catch { }
    $fast = Get-WTBridgeRegistryValue `
        'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' `
        'HiberbootEnabled'
    if ($null -ne $fast) {
        if (-not $settings.power) { $settings.power = @{} }
        $settings.power.fast_startup = ([int]$fast -eq 1)
    }
    $dvr = Get-WTBridgeRegistryValue `
        'HKCU:\System\GameConfigStore' 'GameDVR_Enabled'
    if ($null -ne $dvr) {
        if (-not $settings.gaming) { $settings.gaming = @{} }
        $settings.gaming.disable_game_bar_capture = ([int]$dvr -eq 0)
    }
    $disabled = @()
    try {
        $disabled = @(Get-WTStartupEntries |
            Where-Object { -not $_.Enabled } |
            ForEach-Object { [string]$_.Name } |
            Where-Object { $_ -and $_ -notmatch '[\\/:"]' })
    } catch { }
    return @{ ok = $true
              state = @{ settings = $settings
                         disabled_startup_names = $disabled
                         sources = @('live settings (bridge)') }
              message = 'Live settings read (read-only, redacted).' }
}

function Invoke-WTBridgeProfileApplyItem {
    param($Req)
    $id = [string]$Req.params.id
    $after = $Req.params.after
    $allowed = @('network.dns_servers', 'network.network_profile',
        'network.nic_allow_turn_off', 'power.plan',
        'power.fast_startup', 'gaming.game_mode',
        'gaming.disable_game_bar_capture')
    if ($id -notin $allowed) {
        return @{ ok = $false
            message = "Unknown profile setting '$id'. Nothing was changed." }
    }
    # Re-validate the value here; never trust the browser/Python alone.
    switch ($id) {
        'network.dns_servers' {
            if ($after -ne 'automatic') {
                $list = @($after | ForEach-Object { [string]$_ })
                if ($list.Count -lt 1 -or $list.Count -gt 4 -or
                    @($list | Where-Object {
                        -not (Test-WTIPAddressText ([string]$_)) }).Count) {
                    return @{ ok = $false
                        message = 'DNS servers must be 1-4 IP addresses. Nothing was changed.' }
                }
                $after = $list
            }
        }
        'network.network_profile' {
            if ($after -notin @('Private', 'Public')) {
                return @{ ok = $false
                    message = 'Network profile must be Private or Public. Nothing was changed.' }
            }
        }
        'power.plan' {
            if (-not $script:WTBridgePowerPlans.ContainsKey([string]$after)) {
                return @{ ok = $false
                    message = 'Unknown power plan. Nothing was changed.' }
            }
        }
        default {
            if ($after -isnot [bool]) {
                return @{ ok = $false
                    message = "Profile setting '$id' must be true or false. Nothing was changed." }
            }
        }
    }
    # Capture before-state (journal first, before any mutation).
    $iface = $null; $before = $null
    switch ($id) {
        'network.dns_servers' {
            $iface = (Get-WTBridgeActiveAdapter).Name
            $before = @((Get-DnsClientServerAddress `
                -InterfaceAlias $iface -AddressFamily IPv4 `
                -ErrorAction Stop).ServerAddresses)
        }
        'network.network_profile' {
            $iface = (Get-WTBridgeActiveAdapter).Name
            $before = [string](Get-NetConnectionProfile `
                -InterfaceAlias $iface -ErrorAction Stop |
                Select-Object -First 1).NetworkCategory
        }
        'network.nic_allow_turn_off' {
            $iface = (Get-WTBridgeActiveAdapter).Name
            $pm = Get-NetAdapterPowerManagement -Name $iface `
                -ErrorAction Stop
            $before = ConvertTo-WTNicAllowTurnOff `
                $pm.AllowComputerToTurnOffDevice
            if ($null -eq $before) {
                return @{ ok = $false
                    message = 'This adapter does not report a power-saving setting, so WinTune will not guess. Nothing was changed.' }
            }
        }
        'power.plan' {
            $out = & powercfg.exe /getactivescheme 2>$null
            if (($out -join "`n") -match '[0-9a-fA-F-]{36}') {
                $before = $Matches[0].ToLowerInvariant() }
        }
        'power.fast_startup' {
            $before = Get-WTBridgeRegistryValue `
                'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' `
                'HiberbootEnabled'
        }
        'gaming.game_mode' {
            $before = Get-WTBridgeRegistryValue `
                'HKCU:\Software\Microsoft\GameBar' `
                'AutoGameModeEnabled'
        }
        'gaming.disable_game_bar_capture' {
            $before = @{
                game_dvr = Get-WTBridgeRegistryValue `
                    'HKCU:\System\GameConfigStore' 'GameDVR_Enabled'
                app_capture = Get-WTBridgeRegistryValue `
                    'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR' `
                    'AppCaptureEnabled'
            }
        }
    }
    $journalDir = Join-Path $root 'backups\profile-system'
    if (-not (Test-Path $journalDir)) {
        New-Item -ItemType Directory -Path $journalDir -Force |
            Out-Null }
    $journalPath = Get-WTUniqueJournalPath -Directory $journalDir `
        -Prefix 'profile-system'
    $journal = [ordered]@{
        id = $id; before = $before; after = $after
        interface = $iface; applied = $false
        time = (Get-Date).ToString('o')
    }
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 5 | Out-Null
    switch ($id) {
        'network.dns_servers' {
            if ($after -eq 'automatic') {
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ResetServerAddresses -ErrorAction Stop
            } else {
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ServerAddresses $after -ErrorAction Stop
                $now = @((Get-DnsClientServerAddress `
                    -InterfaceAlias $iface -AddressFamily IPv4 `
                    -ErrorAction Stop).ServerAddresses)
                foreach ($server in $after) {
                    if ($now -notcontains $server) {
                        throw "DNS did not verify: $server not in re-read list." }
                }
            }
            Clear-DnsClientCache -ErrorAction SilentlyContinue
        }
        'network.network_profile' {
            Set-NetConnectionProfile -InterfaceAlias $iface `
                -NetworkCategory $after -ErrorAction Stop
            $now = [string](Get-NetConnectionProfile `
                -InterfaceAlias $iface -ErrorAction Stop |
                Select-Object -First 1).NetworkCategory
            if ($now -ne $after) {
                throw "Network profile did not verify (wanted $after, re-read $now)." }
        }
        'network.nic_allow_turn_off' {
            Set-WTNicAllowTurnOff -Name $iface -Allow ([bool]$after)
        }
        'power.plan' {
            $guid = $script:WTBridgePowerPlans[[string]$after]
            & powercfg.exe /setactive $guid | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "powercfg could not set the $after plan." }
            $out = & powercfg.exe /getactivescheme 2>$null
            if (($out -join "`n") -notmatch [regex]::Escape($guid)) {
                throw 'Power plan did not verify after setting it.' }
        }
        'power.fast_startup' {
            Set-WTBridgeRegistryValue `
                'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' `
                'HiberbootEnabled' $(if ($after) { 1 } else { 0 })
        }
        'gaming.game_mode' {
            Set-WTBridgeRegistryValue `
                'HKCU:\Software\Microsoft\GameBar' `
                'AutoGameModeEnabled' $(if ($after) { 1 } else { 0 })
        }
        'gaming.disable_game_bar_capture' {
            $value = if ($after) { 0 } else { 1 }
            Set-WTBridgeRegistryValue `
                'HKCU:\System\GameConfigStore' 'GameDVR_Enabled' $value
            Set-WTBridgeRegistryValue `
                'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR' `
                'AppCaptureEnabled' $value
        }
    }
    $journal.applied = $true
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 5 | Out-Null
    return @{ ok = $true; journal_path = $journalPath
              undo_kind = 'profile-system'
              message = "Done: $id applied and verified. Undo restores the previous setting from its journal." }
}

function Invoke-WTBridgeProfileUndoItem {
    param($Req)
    $id = [string]$Req.params.id
    $journalPath = [string]$Req.params.journal_path
    $allowedDir = [System.IO.Path]::GetFullPath(
        (Join-Path $root 'backups\profile-system'))
    # Separator boundary: 'backups\profile-system-evil\x.json'
    # starts with the allowed string but is NOT inside it.
    $allowedPrefix = $allowedDir.TrimEnd('\') + '\'
    if (-not $journalPath -or
        -not [System.IO.Path]::GetFullPath($journalPath).StartsWith(
            $allowedPrefix,
            [System.StringComparison]::OrdinalIgnoreCase)) {
        return @{ ok = $false
            message = 'That is not a WinTune profile journal. Nothing was changed.' }
    }
    if (-not (Test-Path -LiteralPath $journalPath -PathType Leaf)) {
        return @{ ok = $false
            message = 'The profile journal for that setting is missing, so WinTune cannot prove the previous value. Nothing was changed; set it manually in Windows Settings if needed.' }
    }
    $journal = Get-Content -LiteralPath $journalPath -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    if ([string]$journal.id -ne $id) {
        return @{ ok = $false
            message = 'That journal belongs to a different setting. Nothing was changed.' }
    }
    if ($journal.applied -eq $false) {
        return @{ ok = $true
            message = 'That setting was never applied, so there is nothing to undo.' }
    }
    $iface = [string]$journal.interface
    switch ($id) {
        'network.dns_servers' {
            $servers = @($journal.before |
                Where-Object { $_ } | ForEach-Object { [string]$_ })
            if (@($servers | Where-Object {
                    -not (Test-WTIPAddressText $_) }).Count) {
                return @{ ok = $false
                    message = 'That journal holds an invalid DNS address. Nothing was changed.' }
            }
            if ($servers.Count) {
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ServerAddresses $servers -ErrorAction Stop
            } else {
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ResetServerAddresses -ErrorAction Stop
            }
            Clear-DnsClientCache -ErrorAction SilentlyContinue
        }
        'network.network_profile' {
            if ([string]$journal.before -notin
                    @('Private', 'Public', 'DomainAuthenticated')) {
                return @{ ok = $false
                    message = 'That journal holds an unknown network profile. Nothing was changed.' }
            }
            Set-NetConnectionProfile -InterfaceAlias $iface `
                -NetworkCategory ([string]$journal.before) `
                -ErrorAction Stop
        }
        'network.nic_allow_turn_off' {
            Set-WTNicAllowTurnOff -Name $iface `
                -Allow ([bool]$journal.before)
        }
        'power.plan' {
            if ($journal.before) {
                if ([string]$journal.before -notmatch '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') {
                    return @{ ok = $false
                        message = 'That journal holds an invalid power plan GUID. Nothing was changed.' }
                }
                & powercfg.exe /setactive ([string]$journal.before) |
                    Out-Null
                if ($LASTEXITCODE -ne 0) {
                    throw 'powercfg could not restore the previous plan.' }
            }
        }
        'power.fast_startup' {
            Set-WTBridgeRegistryValue `
                'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' `
                'HiberbootEnabled' $journal.before
        }
        'gaming.game_mode' {
            Set-WTBridgeRegistryValue `
                'HKCU:\Software\Microsoft\GameBar' `
                'AutoGameModeEnabled' $journal.before
        }
        'gaming.disable_game_bar_capture' {
            Set-WTBridgeRegistryValue `
                'HKCU:\System\GameConfigStore' 'GameDVR_Enabled' `
                $journal.before.game_dvr
            Set-WTBridgeRegistryValue `
                'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR' `
                'AppCaptureEnabled' $journal.before.app_capture
        }
        default {
            return @{ ok = $false
                message = "Unknown profile setting '$id'. Nothing was changed." }
        }
    }
    return @{ ok = $true
              message = "Undone: $id is back to its previous setting." }
}

function Invoke-WTBridgeProfile {
    param($Req)
    switch ([string]$Req.phase) {
        'state' { return Get-WTBridgeProfileState }
        'apply-item' { return Invoke-WTBridgeProfileApplyItem $Req }
        'undo-item' { return Invoke-WTBridgeProfileUndoItem $Req }
        default {
            return @{ ok = $false
                message = "Unknown profile phase '$($Req.phase)'. Nothing was changed." }
        }
    }
}

try {
    if (-not (Test-WTBridgePhaseAllowed ([string]$req.action) `
            ([string]$req.phase))) {
        Send-WTBridgeResult @{ ok = $false
            message = "Unknown action/phase '$($req.action)'/'$($req.phase)'. Nothing was changed." }
        return
    }
    $result = switch ([string]$req.action) {
        'organise' { Invoke-WTBridgeOrganise $req }
        'duplicates' { Invoke-WTBridgeDuplicates $req }
        'relocate' { Invoke-WTBridgeRelocate $req }
        'merge' { Invoke-WTBridgeMerge $req }
        'photos' { Invoke-WTBridgePhotos $req }
        'network' { Invoke-WTBridgeNetwork $req }
        'undo' { Invoke-WTBridgeUndo $req }
        'measure' { Invoke-WTBridgeMeasure $req }
        'profile' { Invoke-WTBridgeProfile $req }
        default {
            @{ ok = $false
               message = "Unknown action '$($req.action)'. Nothing was changed." }
        }
    }
    Send-WTBridgeResult $result
} catch {
    $raw = [string]$_.Exception.Message
    $calm = ConvertTo-WTBridgeCalmError $raw
    $result = @{ ok = $false; message = $calm.message
                 details = $raw; error_code = $calm.error_code }
    if ($calm.requires_admin) { $result.requires_admin = $true }
    Send-WTBridgeResult $result
}
