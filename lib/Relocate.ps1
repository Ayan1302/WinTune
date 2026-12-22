# WinTune: safe whole-folder relocation (journal-first, undoable).
# PS 5.1 + PS 7 compatible.
#
# Moving a heavy archive folder off the Desktop (or out of any
# synced/backed-up location) should not be a raw Move-Item and a
# prayer. Same-drive moves are instant metadata changes; cross-drive
# moves are real copies of every byte and are refused unless the
# user explicitly opts in with -AllowCrossDrive. Dry-run by default,
# journal written BEFORE anything moves, destination verified after,
# undo moves the folder back and removes any shortcut we created.
# Nothing is ever deleted automatically: on failure the journal
# records exactly what state things are in and the guidance says
# what to check -- partial copies are the user's to inspect, never
# silently cleaned up.
#
# Standalone: auto-load dependencies when they are not already
# loaded. See lib/Common.ps1 and lib/Storage.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Test-WTPathInSystemOrAppFolder `
        -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Storage.ps1')
}

if (-not (Get-Command Get-WTPreflightSkip -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Hardening.ps1')
}

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/Relocate.Tests.ps1)
# ---------------------------------------------------------------------------

function Get-WTDriveLetter {
    <# .SYNOPSIS 'D' for 'D:\...' paths, else $null. Pure string work. #>
    param([string]$Path)
    $normal = ConvertTo-WTStorageNormalPath $Path
    if ($normal -match '^([A-Za-z]):\\') { return $Matches[1].ToUpperInvariant() }
    if ($normal -match '^([A-Za-z]):$') { return $Matches[1].ToUpperInvariant() }
    return $null
}

function Test-WTSameDrive {
    <# .SYNOPSIS $true only when both paths are drive-rooted on the
       same drive letter. Unknown/relative paths are NOT same-drive:
       the safe answer is "treat it as a copy". #>
    param([string]$PathA, [string]$PathB)
    $a = Get-WTDriveLetter $PathA
    $b = Get-WTDriveLetter $PathB
    if (-not $a -or -not $b) { return $false }
    return $a -eq $b
}


function Get-WTRelocateCalmRefusal {
    <# .SYNOPSIS Plain-language refusal (v1.12.2): stable code,
       raw technical reason, calm headline, what to do instead.
       Dashboard shows calm+suggestion; raw stays under Advanced.
       Mirror of CALM_REFUSALS in wintune_next/relocate.py. #>
    param([string]$Code, [string]$Raw)
    $copy = switch ($Code) {
        'drive_root' { @('That is a whole drive, and WinTune never moves a whole drive.', 'Pick one personal folder inside it instead, like a Desktop archive folder.') }
        'source_missing' { @('WinTune could not find that folder, so there is nothing to move.', 'Check the path for typos, or pick the folder again.') }
        'destination_exists' { @('A folder with that name already exists at the destination, and WinTune will not merge or overwrite it.', 'Rename or move the existing folder yourself first, or choose a different destination.') }
        'destination_is_source' { @('That destination is the folder itself, so it is already where you asked.', 'Choose a different destination folder.') }
        'destination_inside_source' { @('That destination is inside the folder being moved -- a folder cannot move into itself.', 'Choose a destination outside the folder.') }
        'source_inside_destination' { @('That folder is already inside the destination, so moving it there would nest it inside itself.', 'Choose a destination outside the folder.') }
        'source_protected' { @('That is a game, app or Windows system folder. Moving it by hand can break the game or app, because launchers remember the old location.', 'For games, move them inside Steam/Epic library settings instead. For personal files, pick a folder like a Desktop archive.') }
        'destination_protected' { @('That destination is inside a game, app or Windows system folder, so WinTune will not put files there.', 'Choose a personal destination instead, like an Archive folder on the same drive.') }
        'cross_drive' { @('Those folders are on different drives, so this would copy every byte rather than being an instant move. It can take a long time and needs enough free space on the destination drive.', 'In the dashboard, preview the plan and tick "I understand this copies every byte and can take a long time" before Apply unlocks. For games managed by Steam/Epic, their library settings may be safer. Advanced alternative: the command with -AllowCrossDrive after previewing.') }
        'insufficient_space' { @('There is not enough free space on the destination drive for this folder, so WinTune will not start a copy it cannot finish.', 'Free up space on that drive yourself, or choose a destination drive with more room, then preview again.') }
        'shortcut_exists' { @('A shortcut with that name already exists where the folder is now, and WinTune will not overwrite it.', 'Rename or remove that shortcut yourself, then preview again.') }
        default { @('WinTune will not move this folder.', 'Pick a personal folder and a destination outside game/app/system folders, then preview again.') }
    }
    return [pscustomobject]@{
        code = $Code; message = $Raw
        calm = $copy[0]; suggestion = $copy[1]
    }
}

function Get-WTDestinationFreeBytes {
    <# .SYNOPSIS Free bytes on the drive a path lives on, or $null
       when it cannot be determined (unknown is never treated as
       "plenty" by callers that need a hard check). #>
    param([string]$Path)
    $letter = Get-WTDriveLetter $Path
    if (-not $letter) { return $null }
    try {
        $drive = [System.IO.DriveInfo]::new("${letter}:\")
        if (-not $drive.IsReady) { return $null }
        return [long]$drive.AvailableFreeSpace
    } catch { return $null }
}

function Test-WTLooksLikeGameFolder {
    <# .SYNOPSIS Game-like but not protected location (C:\games\..).
       Protected launcher folders are refused outright; a plain
       games folder may move with a relink warning (v1.15.0). #>
    param([string]$Source, [string]$DestinationParent)
    foreach ($path in @($Source, $DestinationParent)) {
        foreach ($segment in @($path -split '\\')) {
            if ($segment.ToLowerInvariant() -in @('games', 'game')) {
                return $true
            }
        }
    }
    return $false
}

function Get-WTRelocatePlan {
    <# .SYNOPSIS Validate a whole-folder relocation without touching
       anything. Returns ok/refusals/warnings plus the resolved
       destination. Refusals: source missing or not a folder, source
       is a drive root, source/destination inside system/app/game
       folders, destination already exists, destination inside (or
       equal to) the source, cross-drive without -AllowCrossDrive,
       shortcut path already taken with -LeaveShortcut. #>
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$DestinationParent,
        [switch]$AllowCrossDrive,
        [switch]$LeaveShortcut,
        # Test seams: pretend existence without a real filesystem.
        [Nullable[bool]]$SourceExistsOverride,
        [Nullable[bool]]$DestinationExistsOverride,
        [Nullable[bool]]$ShortcutExistsOverride,
        [Nullable[long]]$SourceBytesOverride,
        [Nullable[long]]$DestinationFreeBytesOverride
    )
    $refusals = [System.Collections.ArrayList]@()
    $refusalDetails = [System.Collections.ArrayList]@()
    $addRefusal = {
        param($Code, $Raw)
        [void]$refusals.Add($Raw)
        [void]$refusalDetails.Add(
            (Get-WTRelocateCalmRefusal -Code $Code -Raw $Raw))
    }
    $warnings = @()
    $src = ConvertTo-WTStorageNormalPath $Source
    $parent = ConvertTo-WTStorageNormalPath $DestinationParent
    $leaf = @($src -split '\\' | Where-Object { $_ })[-1]
    if (-not $leaf -or $leaf -match '^[A-Za-z]:$') {
        & $addRefusal 'drive_root' "Source '$Source' is a drive root or empty -- refusing to relocate a whole drive."
        $leaf = ''
    }
    $destination = if ($leaf) { "$parent\$leaf" } else { $parent }
    $shortcutPath = if ($leaf) {
        $srcParent = $src.Substring(0, $src.Length - $leaf.Length).TrimEnd('\')
        "$srcParent\$leaf.lnk"
    } else { $null }

    $sourceExists = if ($null -ne $SourceExistsOverride) {
        [bool]$SourceExistsOverride
    } else { Test-Path -LiteralPath $src -PathType Container }
    if (-not $sourceExists) {
        & $addRefusal 'source_missing' "Source folder does not exist (or is not a folder): $src"
    }
    $destExists = if ($null -ne $DestinationExistsOverride) {
        [bool]$DestinationExistsOverride
    } else { Test-Path -LiteralPath $destination }
    if ($destExists) {
        & $addRefusal 'destination_exists' ("Destination already exists: $destination -- " +
            'refusing to merge or overwrite. Rename/remove it yourself ' +
            'first if it is stale.')
    }
    if ($destination.ToLowerInvariant() -eq $src.ToLowerInvariant()) {
        & $addRefusal 'destination_is_source' 'Destination is the source itself -- nothing to do.'
    }
    if (Test-WTPathUnderRoot $parent $src) {
        & $addRefusal 'destination_inside_source' ("Destination parent is INSIDE the source folder " +
            "($parent under $src) -- a folder cannot move into itself.")
    }
    if (Test-WTPathUnderRoot $src $destination) {
        & $addRefusal 'source_inside_destination' 'Source is inside the destination -- refusing a nested move.'
    }
    # System/app/game folders are never relocated, and nothing is
    # relocated INTO them. The trailing dummy segment makes the
    # folder-segment check include the leaf itself. A named
    # placeholder segment, not "." -- the path normaliser drops
    # "." segments, which silently un-checked the leaf (v1.24.2:
    # destination parent D:\node_modules was allowed).
    if ($leaf -and ((Test-WTPathInSystemOrAppFolder "$src\wintune-leaf-check") -or
            (Test-WTProtectedUserPath $src))) {
        & $addRefusal 'source_protected' "Source is (or is inside) a system/app/game folder, AppData/.ssh, the profile root, or a known-folder root: $src"
    }
    if ((Test-WTPathInSystemOrAppFolder "$parent\wintune-leaf-check") -or
            (Test-WTProtectedUserPath $destination)) {
        & $addRefusal 'destination_protected' "Destination is (or is inside) a system/app/game folder, AppData/.ssh, the profile root, or a known-folder root: $destination"
    }
    # A junction/symlink source or destination parent would move
    # (or land in) somewhere other than the named folder.
    if ($null -eq $SourceExistsOverride -and
            (Test-Path -LiteralPath $src)) {
        $srcItem = Get-Item -LiteralPath $src -Force `
            -ErrorAction SilentlyContinue
        if ($srcItem -and ($srcItem.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)) {
            & $addRefusal 'source_protected' "Source is a junction/link, not a plain folder: $src"
        }
    }
    if (Test-Path -LiteralPath $parent) {
        $parentItem = Get-Item -LiteralPath $parent -Force `
            -ErrorAction SilentlyContinue
        if ($parentItem -and ((-not $parentItem.PSIsContainer) -or
                ($parentItem.Attributes -band
                    [System.IO.FileAttributes]::ReparsePoint))) {
            & $addRefusal 'destination_protected' "Destination parent is not a plain folder: $parent"
        }
    }
    $sameDrive = Test-WTSameDrive $src $parent
    $crossDrive = -not $sameDrive
    $sourceBytes = if ($null -ne $SourceBytesOverride) {
        [long]$SourceBytesOverride } else { $null }
    $destFreeBytes = if ($null -ne $DestinationFreeBytesOverride) {
        [long]$DestinationFreeBytesOverride
    } elseif ($crossDrive) {
        Get-WTDestinationFreeBytes $parent
    } else { $null }
    if ($crossDrive) {
        if ($AllowCrossDrive) {
            $warnings += ('CROSS-DRIVE move: every byte will be copied, ' +
                'then the original removed by Windows. For a large ' +
                'archive this can take a long time and needs free ' +
                'space on the destination drive. Interruptions leave ' +
                'partial copies -- the journal records the state, ' +
                'nothing is auto-deleted.')
            if ($null -ne $sourceBytes -and
                    $null -ne $destFreeBytes -and
                    $destFreeBytes -lt $sourceBytes) {
                & $addRefusal 'insufficient_space' ('Not enough free ' +
                    "space on the destination drive: folder is " +
                    "$sourceBytes bytes, destination has " +
                    "$destFreeBytes bytes free -- refusing to start " +
                    'a copy that cannot finish.')
            }
        } else {
            & $addRefusal 'cross_drive' ('Cross-drive relocation refused by default: ' +
                "$src -> $parent is a real copy of every byte, not an " +
                'instant same-drive move. Re-run with -AllowCrossDrive ' +
                'only if that is really what you want.')
        }
    }
    if ($LeaveShortcut -and $shortcutPath) {
        $shortcutExists = if ($null -ne $ShortcutExistsOverride) {
            [bool]$ShortcutExistsOverride
        } else { Test-Path -LiteralPath $shortcutPath }
        if ($shortcutExists) {
            & $addRefusal 'shortcut_exists' ("Shortcut path already exists: $shortcutPath -- " +
                'refusing to overwrite it. Remove it yourself or drop ' +
                '-LeaveShortcut.')
        }
    }
    if (Test-WTLooksLikeGameFolder $src $parent) {
        $warnings += ('This looks like a games folder: after the ' +
            'move, the game launcher may still point at the old ' +
            'location and need relinking (or its library settings ' +
            'updated). Close the game and launcher before applying.')
    }
    $warnings += ('Open files: if anything inside the folder is open ' +
        '(editor, media player, project file), Windows will refuse ' +
        'the move. Close apps using it first; a refused move changes ' +
        'nothing and the journal says so.')
    $warnings += ('Absolute-path references (e.g. After Effects ' +
        'footage links) will point at the old location after the ' +
        'move and may need relinking in the app. The shortcut helps ' +
        'humans, not project files.')

    return [pscustomobject]@{
        ok = ($refusals.Count -eq 0)
        source = $src
        destination_parent = $parent
        destination = $destination
        shortcut_path = $shortcutPath
        same_drive = $sameDrive
        cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        source_bytes = $sourceBytes
        destination_free_bytes = $destFreeBytes
        refusals = @($refusals)
        refusal_details = @($refusalDetails)
        warnings = @($warnings)
    }
}

function Get-WTFolderStats {
    <# .SYNOPSIS File count + total bytes under a folder, counting
       capped (default 200k files) with an honest capped flag --
       counting a 100k-file tree exactly is slow and the cap is
       plenty for before/after verification. Unreadable entries are
       skipped and counted as errors, never fatal. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [int]$Cap = 200000
    )
    $count = 0; $bytes = [long]0; $capped = $false
    $items = Get-ChildItem -LiteralPath $Path -Recurse -File -Force `
        -ErrorAction SilentlyContinue
    foreach ($item in $items) {
        $count++; $bytes += [long]$item.Length
        if ($count -ge $Cap) { $capped = $true; break }
    }
    return [pscustomobject]@{
        file_count = $count
        total_bytes = $bytes
        total_gb = [math]::Round($bytes / 1GB, 2)
        capped = $capped
        cap = $Cap
    }
}

function Write-WTRelocateJournal {
    param(
        [Parameter(Mandatory)]$Journal,
        [Parameter(Mandatory)][string]$Path
    )
    Write-WTAtomicJson -Object $Journal -Path $Path -Depth 6 | Out-Null
}

# ---------------------------------------------------------------------------
# Move + undo
# ---------------------------------------------------------------------------

function Move-WTFolder {
    <# .SYNOPSIS Relocate a whole folder, journal-first.
       Dry-run by default: validates, measures, prints the plan,
       moves nothing. With -Apply: writes the journal under
       backups\relocate\ BEFORE moving, creates the destination
       parent, moves the folder whole, verifies destination exists
       and file count/size match the pre-move measurement, and
       optionally leaves a shortcut at the original location.
       Undo with Undo-WTFolderMove -JournalPath '<printed path>'. #>
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$DestinationParent,
        [switch]$Apply,
        [switch]$LeaveShortcut,
        [switch]$AllowCrossDrive,
        [string]$JournalDir = (Join-Path (Split-Path $PSScriptRoot -Parent) `
            'backups\relocate')
    )
    $plan = Get-WTRelocatePlan -Source $Source `
        -DestinationParent $DestinationParent `
        -AllowCrossDrive:$AllowCrossDrive -LeaveShortcut:$LeaveShortcut
    foreach ($warning in $plan.warnings) {
        Write-Host "  note: $warning" -ForegroundColor Yellow
    }
    if (-not $plan.ok) {
        foreach ($refusal in $plan.refusals) {
            Write-Host "  REFUSED: $refusal" -ForegroundColor Red
        }
        throw ('Relocation refused: ' + ($plan.refusals -join ' ') +
            ' Nothing moved.')
    }
    $stats = Get-WTFolderStats -Path $plan.source
    $capNote = if ($stats.capped) {
        " (count capped at $($stats.cap); totals are a floor)"
    } else { '' }
    $driveNote = if ($plan.same_drive) {
        'same drive -- instant metadata move, no bytes copied'
    } else { 'CROSS-DRIVE -- every byte copied' }
    Write-Host ("Relocate: {0} -> {1}" -f $plan.source, $plan.destination)
    Write-Host ("  {0} file(s), {1} GB{2}; {3}." -f `
        $stats.file_count, $stats.total_gb, $capNote, $driveNote)
    if ($LeaveShortcut) {
        Write-Host "  Shortcut left at: $($plan.shortcut_path)"
    }
    # Re-validate free space with the measured size (v1.15.0):
    # never start a cross-drive copy that cannot finish.
    $destFreeBytes = $null
    if ($plan.cross_drive) {
        $destFreeBytes = Get-WTDestinationFreeBytes `
            $plan.destination_parent
        if ($null -ne $destFreeBytes) {
            Write-Host ("  Destination drive free: {0} GB." -f `
                [math]::Round($destFreeBytes / 1GB, 2))
        }
        if ($null -ne $destFreeBytes -and
                $destFreeBytes -lt [long]$stats.total_bytes) {
            throw ('Not enough free space on the destination ' +
                "drive: folder is $($stats.total_bytes) bytes, " +
                "destination has $destFreeBytes bytes free. " +
                'Nothing was moved. Free up space on that drive ' +
                'yourself, or choose a destination drive with ' +
                'more room, then preview again.')
        }
    }
    if (-not $Apply) {
        Write-Host '[dry-run] Nothing moved. Re-run with -Apply to journal + move (undoable).'
        return [pscustomobject]@{
            dry_run = $true; plan = $plan; stats = $stats
            destination_free_bytes = $destFreeBytes
            journal_path = $null
        }
    }

    if (-not (Test-Path -LiteralPath $JournalDir)) {
        New-Item -ItemType Directory -Path $JournalDir -Force | Out-Null
    }
    $journalPath = Get-WTUniqueJournalPath -Directory $JournalDir `
        -Prefix 'relocate'
    $journal = [pscustomobject][ordered]@{
        kind = 'folder-relocate'; status = 'applying'
        time = (Get-Date).ToString('o')
        source = $plan.source
        destination = $plan.destination
        destination_parent = $plan.destination_parent
        same_drive = $plan.same_drive
        cross_drive = $plan.cross_drive
        destination_free_bytes_before = $destFreeBytes
        file_count = $stats.file_count
        total_bytes = $stats.total_bytes
        stats_capped = $stats.capped
        shortcut_path = $null
    }
    # Journal FIRST, before anything moves.
    Write-WTRelocateJournal -Journal $journal -Path $journalPath
    Start-WTSleepGuard
    try {
        if (-not (Test-Path -LiteralPath $plan.destination_parent)) {
            New-Item -ItemType Directory `
                -Path $plan.destination_parent -Force | Out-Null
        }
        # Re-check destination absence immediately before moving,
        # and move TO the destination path itself (not the parent:
        # Move-Item to a parent drops the folder inside whatever
        # folder appeared there in the meantime).
        if (Test-Path -LiteralPath $plan.destination) {
            throw "Destination appeared since preview: $($plan.destination) -- refusing to merge or overwrite. Nothing moved."
        }
        if (-not (Test-Path -LiteralPath $plan.source `
                -PathType Container)) {
            throw "Source folder vanished since preview: $($plan.source) -- nothing moved."
        }
        Write-WTProgress -Done 0 -Total 1 `
            -Current ([string]$plan.source) `
            -Stage 'Moving folder'
        Move-Item -LiteralPath $plan.source `
            -Destination $plan.destination -ErrorAction Stop
        Write-WTProgress -Done 1 -Total 1 `
            -Current ([string]$plan.source) `
            -Stage 'Verifying'
    } catch {
        $journal.status = 'failed'
        $journal | Add-Member -NotePropertyName error `
            -NotePropertyValue $_.Exception.Message -Force
        Write-WTRelocateJournal -Journal $journal -Path $journalPath
        Write-Host ("FAILED: {0}" -f $_.Exception.Message) `
            -ForegroundColor Red
        Write-Host ("Journal: $journalPath")
        Write-WTPartialCopyRecovery -JournalPath $journalPath `
            -Source $plan.source -Destination $plan.destination
        Write-Host 'Close apps using files in the folder and re-run, or inspect both locations before retrying.'
        throw
    } finally { Stop-WTSleepGuard }
    # Verify: destination present, source gone, counts match.
    $destStats = Get-WTFolderStats -Path $plan.destination
    $verified = (Test-Path -LiteralPath $plan.destination `
            -PathType Container) -and
        (-not (Test-Path -LiteralPath $plan.source)) -and
        ($destStats.file_count -eq $stats.file_count) -and
        ($stats.capped -or ($destStats.total_bytes -eq $stats.total_bytes))
    if (-not $verified) {
        $journal.status = 'verify-failed'
        Write-WTRelocateJournal -Journal $journal -Path $journalPath
        Write-Host ('Moved, but verification did not match ' +
            "(before: $($stats.file_count) files / $($stats.total_bytes) B; " +
            "after: $($destStats.file_count) files / $($destStats.total_bytes) B).") `
            -ForegroundColor Red
        Write-Host ("Journal: $journalPath -- inspect both locations; " +
            'nothing was deleted. Undo is available once you confirm ' +
            'where the data is.')
        throw 'Relocation verification failed (see above).'
    }
    if ($LeaveShortcut) {
        try {
            $shell = New-Object -ComObject WScript.Shell
            $shortcut = $shell.CreateShortcut($plan.shortcut_path)
            $shortcut.TargetPath = $plan.destination
            $shortcut.WorkingDirectory = $plan.destination_parent
            $shortcut.Description = 'WinTune relocation shortcut'
            $shortcut.Save()
            $journal.shortcut_path = $plan.shortcut_path
        } catch {
            Write-Host ("Moved OK, but shortcut creation failed: {0}" -f `
                $_.Exception.Message) -ForegroundColor Yellow
        }
    }
    $journal.status = 'applied'
    Write-WTRelocateJournal -Journal $journal -Path $journalPath
    Write-Host ("Moved and verified: {0} file(s), {1} GB." -f `
        $destStats.file_count, $destStats.total_gb) -ForegroundColor Green
    Write-Host "Journal: $journalPath"
    Write-Host 'Undo everything with:'
    Write-Host "  Undo-WTFolderMove -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    return [pscustomobject]@{
        dry_run = $false; plan = $plan; stats = $destStats
        journal_path = $journalPath
    }
}

function Undo-WTFolderMove {
    <# .SYNOPSIS Move a relocated folder back from its journal.
       Validates first (destination present, original location free),
       removes the shortcut only if the journal says we created it
       (the single guarded Remove-Item in this module, .lnk only,
       exact journalled path), moves the folder back, verifies. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath)) {
        throw (Get-WTUndoRecoveryMessage -JournalPath $JournalPath)
    }
    $journal = Get-Content -LiteralPath $JournalPath -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    if ($journal.kind -ne 'folder-relocate') {
        throw "Not a folder-relocate journal: $JournalPath"
    }
    if ($journal.status -eq 'undone') {
        throw 'This relocation was already undone. Nothing moved.'
    }
    if (-not (Test-Path -LiteralPath $journal.destination `
            -PathType Container)) {
        throw (Get-WTUndoRecoveryMessage -JournalPath $JournalPath `
            -Target $journal.destination)
    }
    if (Test-Path -LiteralPath $journal.source) {
        throw ("Original location is occupied again: $($journal.source) " +
            '-- refusing to merge/overwrite. Move that aside yourself ' +
            'first.')
    }
    $undoCrossDrive = ($journal.PSObject.Properties['same_drive'] -and
        -not $journal.same_drive)
    if ($undoCrossDrive) {
        Write-Host ('Undo is also a cross-drive copy: every byte ' +
            'will be copied back, which can take a long time.')
        $backFree = Get-WTDestinationFreeBytes $journal.source
        if ($null -ne $backFree -and $journal.total_bytes -and
                $backFree -lt [long]$journal.total_bytes) {
            throw ('Not enough free space on the original drive ' +
                "to undo: folder is $($journal.total_bytes) bytes, " +
                "that drive has $backFree bytes free. Nothing was " +
                'moved. Free up space there yourself, then undo ' +
                'again.')
        }
    }
    if ($journal.shortcut_path -and
            (Test-Path -LiteralPath $journal.shortcut_path)) {
        if ($journal.shortcut_path -notmatch '\.lnk$') {
            throw ("Journalled shortcut path is not a .lnk file: " +
                "$($journal.shortcut_path) -- refusing to remove it.")
        }
        # The one deletion in this module: the exact shortcut file
        # this relocation created, named in its own journal.
        Remove-Item -LiteralPath $journal.shortcut_path -Force `
            -ErrorAction Stop
        Write-Host "Removed relocation shortcut: $($journal.shortcut_path)"
    }
    $sourceParent = Split-Path $journal.source -Parent
    if (-not (Test-Path -LiteralPath $sourceParent)) {
        New-Item -ItemType Directory -Path $sourceParent -Force | Out-Null
    }
    if (Test-Path -LiteralPath $journal.source) {
        throw ("Original location was occupied during undo: " +
            "$($journal.source) -- refusing to merge/overwrite.")
    }
    Write-WTProgress -Done 0 -Total 1 `
        -Current ([string]$journal.destination) `
        -Stage 'Moving folder back'
    Move-Item -LiteralPath $journal.destination `
        -Destination $journal.source -ErrorAction Stop
    Write-WTProgress -Done 1 -Total 1 `
        -Current ([string]$journal.destination) `
        -Stage 'Verifying'
    if (-not (Test-Path -LiteralPath $journal.source -PathType Container)) {
        throw ("Undo move did not land at $($journal.source) -- " +
            'inspect both locations; journal unchanged.')
    }
    $journal.status = 'undone'
    Write-WTRelocateJournal -Journal $journal -Path $JournalPath
    Write-Host "Undone: folder back at $($journal.source)" `
        -ForegroundColor Green
    return [pscustomobject]@{
        undone = $true; source = $journal.source
        journal_path = $JournalPath
    }
}
