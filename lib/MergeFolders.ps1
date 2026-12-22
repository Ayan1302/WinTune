# WinTune: merge several folders into one, safely (v1.23.0).
# PS 5.1 + PS 7 compatible.
#
# The use case: Photos 2 ... Photos 13 become one Photos folder.
# Same contract as the rest of WinTune: preview first (dry-run by
# default), journal written BEFORE anything moves, verified after,
# undo restores the original folders (including empty ones).
#
# Rules:
# * Relative paths are preserved (Photos 3\2024\img.jpg ->
#   Photos\2024\img.jpg). The destination may already exist.
# * Same relative path, different content: keep BOTH. The incoming
#   file is renamed 'name (2).ext'. Nothing is ever overwritten.
# * Exact duplicates (same size AND same SHA256; name alone is
#   never proof) are not merged twice. The extra copy moves to
#   WinTune-Quarantine on its own drive -- a move, never a delete,
#   undoable from the journal. Space is reclaimed only when the
#   user later deletes the quarantine folder themselves.
# * Shortcuts, system files, links/junctions and hardening skips
#   (locked / OneDrive placeholder / very long path) stay exactly
#   where they are and are reported in the plan.
# * Empty source folders are removed only after every planned
#   move verifies, are recorded in the journal, and Undo
#   recreates them. Non-empty folders are never removed.
# * Overlapping sources, destination inside a source (or vice
#   versa), drive roots and system/app/game folders are refused.
# * Cross-drive merges copy every byte: refused unless
#   -AllowCrossDrive (dashboard: acknowledgement checkbox), with
#   a destination free-space check before anything starts.
#
# Standalone: auto-load dependencies when they are not already
# loaded. See lib/Storage.ps1, lib/Relocate.ps1, lib/Hardening.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Test-WTPathInSystemOrAppFolder `
        -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Storage.ps1')
}
if (-not (Get-Command Get-WTDriveLetter -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Relocate.ps1')
}
if (-not (Get-Command Get-WTPreflightSkip -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Hardening.ps1')
}

function Get-WTMergeCalmRefusal {
    <# .SYNOPSIS Plain-language refusal: code, raw reason, calm
       headline, what to do instead. Mirror of merge_folders.py. #>
    param([string]$Code, [string]$Raw)
    $copy = switch ($Code) {
        'no_sources' { @('Choose at least one folder to merge from.', 'Add the folders (for example Photos 2, Photos 3) one per line, then preview again.') }
        'too_many_sources' { @('That is more folders than one merge handles.', 'Merge at most 50 folders at a time.') }
        'duplicate_source' { @('The same folder is listed twice.', 'Remove the repeated line, then preview again.') }
        'overlapping_sources' { @('One of those folders is inside another, so merging both would move the same files twice.', 'Keep only the outer folder, then preview again.') }
        'drive_root' { @('That is a whole drive, and WinTune never merges a whole drive.', 'Pick specific personal folders inside it instead.') }
        'source_missing' { @('WinTune could not find one of those folders.', 'Check the path for typos, or pick the folder again. Nothing was moved.') }
        'destination_is_source' { @('The destination is also one of the folders being merged.', 'Choose a separate destination folder (it may already exist), then preview again.') }
        'destination_inside_source' { @('That destination is inside a folder being merged -- a folder cannot merge into itself.', 'Choose a destination outside the source folders.') }
        'source_inside_destination' { @('One source folder is already inside the destination, so merging would nest it inside itself.', 'Choose a destination outside the source folders.') }
        'source_protected' { @('That is a game, app or Windows system folder. Merging it by hand can break the game or app.', 'Pick personal folders instead, like photo or document folders.') }
        'destination_protected' { @('That destination is inside a game, app or Windows system folder, so WinTune will not put files there.', 'Choose a personal destination instead.') }
        'cross_drive' { @('Some folders are on a different drive than the destination, so this copies every byte and can take a long time.', 'Preview the plan and tick the understanding box before Apply unlocks (advanced: -AllowCrossDrive).') }
        'insufficient_space' { @('There is not enough free space on the destination drive, so WinTune will not start a copy it cannot finish.', 'Free up space there yourself, or choose another drive, then preview again.') }
        default { @('WinTune will not merge these folders.', 'Pick personal folders and a destination outside them, then preview again.') }
    }
    return [pscustomobject]@{
        code = $Code; message = $Raw
        calm = $copy[0]; suggestion = $copy[1]
    }
}

function Get-WTMergeRenamedRel {
    <# .SYNOPSIS First free 'name (n).ext' variant of a relative
       path, case-insensitive against the Taken hashtable. #>
    param([Parameter(Mandatory)][string]$Rel,
          [Parameter(Mandatory)][hashtable]$Taken)
    $parent = Split-Path $Rel -Parent
    $name = Split-Path $Rel -Leaf
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($name)
    $ext = [System.IO.Path]::GetExtension($name)
    if (-not $stem) { $stem = $name; $ext = '' }
    for ($n = 2; $n -lt 10000; $n++) {
        $candidate = "$stem ($n)$ext"
        $relCandidate = if ($parent) { "$parent\$candidate" }
                        else { $candidate }
        if (-not $Taken.ContainsKey($relCandidate.ToLowerInvariant())) {
            return $relCandidate
        }
    }
    throw "No free renamed variant for $Rel -- nothing moved."
}

function Get-WTMergeWalk {
    <# .SYNOPSIS Iterative walk: relative dirs + files under Root.
       Links/junctions are reported as files (skipped later) and
       never descended into -- they could loop or escape the
       folder the user picked. #>
    param([Parameter(Mandatory)][string]$Root)
    $dirs = [System.Collections.ArrayList]@()
    $files = [System.Collections.ArrayList]@()
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
        return [pscustomobject]@{ dirs = @(); files = @() }
    }
    $stack = [System.Collections.ArrayList]@()
    [void]$stack.Add($Root)
    while ($stack.Count -gt 0) {
        $current = [string]$stack[$stack.Count - 1]
        $stack.RemoveAt($stack.Count - 1)
        $items = @(Get-ChildItem -LiteralPath $current -Force `
            -ErrorAction SilentlyContinue |
            Sort-Object Name)
        foreach ($item in $items) {
            $rel = $item.FullName.Substring($Root.Length).TrimStart('\')
            $isReparse = [bool]($item.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)
            if ($item.PSIsContainer -and -not $isReparse) {
                [void]$dirs.Add($rel)
                [void]$stack.Add($item.FullName)
            } else {
                [void]$files.Add([pscustomobject]@{
                    rel = $rel; path = $item.FullName
                    length = if ($item.PSIsContainer) { [long]0 }
                             else { [long]$item.Length }
                    is_reparse = $isReparse
                    is_container = [bool]$item.PSIsContainer
                })
            }
        }
    }
    return [pscustomobject]@{
        dirs = @($dirs | Sort-Object)
        files = @($files | Sort-Object rel)
    }
}

function Get-WTMergePlan {
    <# .SYNOPSIS Build the merge plan. Read-only: scans + hashes
       same-size candidates, moves nothing. #>
    param(
        [Parameter(Mandatory)][string[]]$Sources,
        [Parameter(Mandatory)][string]$Destination,
        [switch]$AllowCrossDrive,
        [string]$QuarantineRoot = '',
        [string]$DateStamp = (Get-Date -Format 'yyyy-MM-dd')
    )
    $refusals = [System.Collections.ArrayList]@()
    $refusalDetails = [System.Collections.ArrayList]@()
    $addRefusal = {
        param($Code, $Raw)
        [void]$refusals.Add($Raw)
        [void]$refusalDetails.Add(
            (Get-WTMergeCalmRefusal -Code $Code -Raw $Raw))
    }
    $srcs = @($Sources | Where-Object { $_ -and $_.Trim() } |
        ForEach-Object { ConvertTo-WTStorageNormalPath $_ })
    $dest = ConvertTo-WTStorageNormalPath $Destination
    if ($srcs.Count -eq 0) {
        & $addRefusal 'no_sources' 'No source folders were given.'
    }
    if ($srcs.Count -gt 50) {
        & $addRefusal 'too_many_sources' `
            "$($srcs.Count) source folders given; the limit is 50 per merge."
    }
    $seen = @{}
    foreach ($src in $srcs) {
        $key = $src.ToLowerInvariant()
        if ($seen.ContainsKey($key)) {
            & $addRefusal 'duplicate_source' "Source listed twice: $src"
        }
        $seen[$key] = $true
        $leaf = @($src -split '\\' | Where-Object { $_ })[-1]
        if (-not $leaf -or $leaf -match '^[A-Za-z]:$') {
            & $addRefusal 'drive_root' `
                "Source '$src' is a drive root or empty."
        } elseif ((Test-WTPathInSystemOrAppFolder "$src\wintune-leaf-check") -or
                (Test-WTProtectedUserPath $src)) {
            & $addRefusal 'source_protected' `
                "Source is (or is inside) a system/app/game folder, AppData/.ssh, the profile root, or a known-folder root: $src"
        }
        if (-not (Test-Path -LiteralPath $src -PathType Container)) {
            & $addRefusal 'source_missing' `
                "Source folder does not exist (or is not a folder): $src"
        }
    }
    for ($i = 0; $i -lt $srcs.Count; $i++) {
        for ($j = $i + 1; $j -lt $srcs.Count; $j++) {
            if ((Test-WTPathUnderRoot $srcs[$i] $srcs[$j]) -or
                    (Test-WTPathUnderRoot $srcs[$j] $srcs[$i])) {
                & $addRefusal 'overlapping_sources' `
                    "Source folders overlap: $($srcs[$i]) and $($srcs[$j])."
            }
        }
    }
    $destLeaf = @($dest -split '\\' | Where-Object { $_ })[-1]
    if (-not $destLeaf -or $destLeaf -match '^[A-Za-z]:$') {
        & $addRefusal 'drive_root' `
            "Destination '$Destination' is a drive root or empty."
    } elseif ((Test-WTPathInSystemOrAppFolder "$dest\wintune-leaf-check") -or
            (Test-WTProtectedUserPath $dest)) {
        & $addRefusal 'destination_protected' `
            "Destination is (or is inside) a system/app/game folder, AppData/.ssh, the profile root, or a known-folder root: $dest"
    }
    if ((Test-Path -LiteralPath $dest) -and
            -not (Test-Path -LiteralPath $dest -PathType Container)) {
        & $addRefusal 'destination_protected' `
            "Destination exists and is not a folder: $dest"
    }
    foreach ($src in $srcs) {
        if ($dest.ToLowerInvariant() -eq $src.ToLowerInvariant()) {
            & $addRefusal 'destination_is_source' `
                "Destination is also a source: $dest"
        } elseif (Test-WTPathUnderRoot $dest $src) {
            & $addRefusal 'destination_inside_source' `
                "Destination $dest is inside source $src."
        } elseif (Test-WTPathUnderRoot $src $dest) {
            & $addRefusal 'source_inside_destination' `
                "Source $src is inside destination $dest."
        }
    }
    $destDrive = Get-WTDriveLetter $dest
    $crossSources = @($srcs | Where-Object {
        $destDrive -and (Get-WTDriveLetter $_) -ne $destDrive })
    $crossDrive = $crossSources.Count -gt 0
    $warnings = @(
        'Open files will be skipped and reported; close apps using these folders first for a clean merge.',
        'Exact duplicates are kept aside in WinTune-Quarantine (a move, never a delete); same-name different files are kept both, renamed ''name (2)''.'
    )
    if ($crossDrive -and -not $AllowCrossDrive) {
        & $addRefusal 'cross_drive' ('Cross-drive merge refused ' +
            'by default: ' + ($crossSources -join ', ') +
            " -> $dest copies every byte. Allow it explicitly " +
            'only if intended.')
    }
    if ($crossDrive -and $AllowCrossDrive) {
        $warnings += ('CROSS-DRIVE merge: files from another drive ' +
            'are copied byte for byte, then the originals removed ' +
            'by Windows. Needs free space on the destination ' +
            'drive; interruptions leave partial copies ' +
            '(journalled, never auto-deleted).')
    }

    $emptySummary = [pscustomobject]@{
        count = 0; move_count = 0; move_bytes = [long]0
        total_bytes = [long]0; total_mb = 0; renamed_count = 0
        duplicate_count = 0; duplicate_bytes = [long]0
        skipped_count = 0; source_count = $srcs.Count
        destination = $dest; cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        destination_free_bytes = $null
        preview = @(); more = 0
    }
    if ($refusals.Count -gt 0) {
        return [pscustomobject]@{
            ok = $false; sources = $srcs; destination = $dest
            destination_exists = (Test-Path -LiteralPath $dest `
                -PathType Container)
            cross_drive = $crossDrive
            requires_acknowledgement = $crossDrive
            refusals = @($refusals)
            refusal_details = @($refusalDetails)
            warnings = $warnings; entries = @()
            directories = @(); summary = $emptySummary
        }
    }

    # Destination index + incoming list; hash same-size only.
    $destWalk = Get-WTMergeWalk -Root $dest
    $destIndex = @{}
    $sizeGroups = @{}
    $addToGroup = {
        param($Item)
        $key = [string]$Item.size
        if (-not $sizeGroups.ContainsKey($key)) {
            $sizeGroups[$key] = [System.Collections.ArrayList]@()
        }
        [void]$sizeGroups[$key].Add($Item)
    }
    foreach ($file in @($destWalk.files)) {
        if ($file.is_container) {
            # A junction/link directory at the destination occupies
            # its relative path exactly like a folder does.
            $destIndex[$file.rel.ToLowerInvariant()] = [pscustomobject]@{
                rel = $file.rel; path = $file.path
                size = [long]0; hash = $null
                origin = 'destination-directory'
            }
            continue
        }
        $item = [pscustomobject]@{
            rel = $file.rel; path = $file.path
            size = [long]$file.length; hash = $null
            origin = 'destination'
        }
        $destIndex[$file.rel.ToLowerInvariant()] = $item
        & $addToGroup $item
    }
    $incoming = [System.Collections.ArrayList]@()
    $directories = [System.Collections.ArrayList]@()
    foreach ($src in $srcs) {
        $walk = Get-WTMergeWalk -Root $src
        foreach ($rel in @($walk.dirs)) {
            [void]$directories.Add([pscustomobject]@{
                source = $src; rel = $rel })
        }
        foreach ($file in @($walk.files)) {
            $skip = $null
            $name = (Split-Path $file.rel -Leaf).ToLowerInvariant()
            $ext = [System.IO.Path]::GetExtension($name)
            if ($file.is_reparse) {
                $skip = 'link/junction -- left where it is'
            } elseif ($name -in @('desktop.ini', 'thumbs.db',
                    '.ds_store')) {
                $skip = 'system file -- left where it is'
            } elseif ($ext -in @('.lnk', '.url')) {
                $skip = 'shortcut -- left where it is (moving it can break what it points to)'
            } else {
                $skip = Get-WTPreflightSkip $file.path
            }
            $item = [pscustomobject]@{
                source = $src; from = $file.path; rel = $file.rel
                size = [long]$file.length; hash = $null
                skip = $skip; origin = 'source'
            }
            [void]$incoming.Add($item)
            if (-not $skip) { & $addToGroup $item }
        }
    }
    foreach ($key in @($sizeGroups.Keys)) {
        $group = @($sizeGroups[$key])
        if ($group.Count -lt 2) { continue }
        foreach ($item in $group) {
            $path = if ($item.origin -eq 'destination') {
                $item.path } else { $item.from }
            try {
                $item.hash = (Get-FileHash -LiteralPath $path `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
            } catch { $item.hash = $null }
        }
    }

    $taken = @{}
    foreach ($key in @($destIndex.Keys)) { $taken[$key] = $true }
    # Existing destination DIRECTORIES (and junction dirs, indexed
    # above) occupy their relative paths: an incoming file with
    # that rel must be renamed, never moved onto/into the folder.
    foreach ($dirRel in @($destWalk.dirs)) {
        $taken[$dirRel.ToLowerInvariant()] = $true
    }
    # An incoming directory whose rel is an existing destination
    # FILE cannot be created; refuse the plan rather than failing
    # half-way through the apply.
    foreach ($dir in @($directories)) {
        $dirKey = ([string]$dir.rel).ToLowerInvariant()
        if ($destIndex.ContainsKey($dirKey)) {
            & $addRefusal 'destination_protected' `
                "Destination already has a file or junction where a merged folder must go: $(Join-Path $dest ([string]$dir.rel))"
        }
    }
    $asideTaken = @{}
    $canonical = @{}
    foreach ($item in @($destIndex.Values)) {
        if ($item.hash -and -not $canonical.ContainsKey($item.hash)) {
            $canonical[$item.hash] = $item.path
        }
    }
    $entries = [System.Collections.ArrayList]@()
    foreach ($item in @($incoming)) {
        $makeEntry = {
            param($Action, $To, $ToRel, $Renamed, $Reason,
                  $QuarantineRoot, $Kept)
            [pscustomobject][ordered]@{
                action = $Action
                from = $item.from; to = $To
                source = $item.source; rel = $item.rel
                to_rel = $ToRel; size = [long]$item.size
                sha256 = $item.hash; renamed = [bool]$Renamed
                reason = $Reason; kept = $Kept
                quarantine_root = $QuarantineRoot
                status = 'planned'
            }
        }
        if ($item.skip) {
            [void]$entries.Add((& $makeEntry 'skip' $null $null `
                $false $item.skip $null $null))
            continue
        }
        if ($item.hash -and $canonical.ContainsKey($item.hash)) {
            $qRoot = if ($QuarantineRoot) {
                ConvertTo-WTStorageNormalPath $QuarantineRoot
            } else {
                $letter = Get-WTDriveLetter $item.source
                if ($letter) { "${letter}:\WinTune-Quarantine" }
                else {
                    Join-Path (Split-Path $dest -Parent) `
                        'WinTune-Quarantine'
                }
            }
            $srcLeaf = @($item.source -split '\\' |
                Where-Object { $_ })[-1]
            $asideRel = "merge-$DateStamp\$srcLeaf\$($item.rel)"
            while ($asideTaken.ContainsKey(
                        $asideRel.ToLowerInvariant()) -or
                    (Test-Path -LiteralPath (Join-Path $qRoot $asideRel))) {
                $asideTaken[$asideRel.ToLowerInvariant()] = $true
                $asideRel = Get-WTMergeRenamedRel -Rel $asideRel `
                    -Taken $asideTaken
            }
            $asideTaken[$asideRel.ToLowerInvariant()] = $true
            [void]$entries.Add((& $makeEntry 'duplicate' `
                (Join-Path $qRoot $asideRel) $asideRel $false `
                'exact duplicate (same size + SHA256) of a file already kept; this copy is kept aside in quarantine, never deleted' `
                $qRoot $canonical[$item.hash]))
            continue
        }
        $rel = $item.rel
        $renamed = $false
        if ($taken.ContainsKey($rel.ToLowerInvariant())) {
            $rel = Get-WTMergeRenamedRel -Rel $rel -Taken $taken
            $renamed = $true
        }
        $taken[$rel.ToLowerInvariant()] = $true
        $to = Join-Path $dest $rel
        $moveReason = if ($renamed) {
            'same name, different file -- kept both, renamed'
        } else { $null }
        [void]$entries.Add((& $makeEntry 'move' $to $rel `
            $renamed $moveReason $null $null))
        if ($item.hash -and
                -not $canonical.ContainsKey($item.hash)) {
            $canonical[$item.hash] = $to
        }
    }

    $moves = @($entries | Where-Object { $_.action -eq 'move' })
    $dups = @($entries | Where-Object { $_.action -eq 'duplicate' })
    $skips = @($entries | Where-Object { $_.action -eq 'skip' })
    $moveBytes = [long](($moves | Measure-Object size -Sum).Sum)
    $destFree = if ($crossDrive) {
        Get-WTDestinationFreeBytes $dest } else { $null }
    if ($crossDrive -and $null -ne $destFree -and
            $destFree -lt $moveBytes) {
        & $addRefusal 'insufficient_space' ('Not enough free ' +
            "space on the destination drive: $moveBytes bytes " +
            "to copy, $destFree bytes free.")
    }
    $summary = [pscustomobject]@{
        count = $moves.Count; move_count = $moves.Count
        move_bytes = $moveBytes; total_bytes = $moveBytes
        total_mb = [math]::Round($moveBytes / 1MB, 1)
        renamed_count = @($moves |
            Where-Object { $_.renamed }).Count
        duplicate_count = $dups.Count
        duplicate_bytes = [long](($dups |
            Measure-Object size -Sum).Sum)
        skipped_count = $skips.Count
        source_count = $srcs.Count
        destination = $dest; cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        destination_free_bytes = $destFree
        destination_free_gb = if ($null -ne $destFree) {
            [math]::Round($destFree / 1GB, 2) } else { $null }
        total_gb = [math]::Round($moveBytes / 1GB, 2)
        preview = @($moves | Select-Object -First 10 |
            ForEach-Object {
                @{ from = [string]$_.from; to = [string]$_.to } })
        more = [math]::Max(0, $moves.Count - 10)
    }
    return [pscustomobject]@{
        ok = ($refusals.Count -eq 0)
        sources = $srcs; destination = $dest
        destination_exists = (Test-Path -LiteralPath $dest `
            -PathType Container)
        cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        refusals = @($refusals)
        refusal_details = @($refusalDetails)
        warnings = $warnings
        entries = @($entries)
        directories = @($directories)
        summary = $summary
    }
}

function Write-WTMergeJournal {
    param([Parameter(Mandatory)]$Journal,
          [Parameter(Mandatory)][string]$Path)
    Write-WTAtomicJson -Object $Journal -Path $Path -Depth 8 | Out-Null
}

function Invoke-WTMergePlan {
    <# .SYNOPSIS Apply a merge plan journal-first, or dry-run it.
       Apply re-validates every entry (from under a named source,
       to under the destination or its quarantine root, target
       still free) BEFORE the journal and before any move. #>
    param(
        [Parameter(Mandatory)]$Plan,
        [switch]$Apply,
        [string]$JournalDir = (Join-Path `
            (Split-Path $PSScriptRoot -Parent) 'backups\merge')
    )
    if (-not $Plan.ok) {
        throw ('Merge refused: ' + (@($Plan.refusals) -join ' ') +
            ' Nothing moved.')
    }
    $entries = @($Plan.entries)
    $moves = @($entries | Where-Object { $_.action -eq 'move' })
    $dups = @($entries | Where-Object { $_.action -eq 'duplicate' })
    $skips = @($entries | Where-Object { $_.action -eq 'skip' })
    Write-Host ("Merge: {0} folder(s) -> {1}" -f `
        @($Plan.sources).Count, $Plan.destination)
    Write-Host (("  move {0} file(s); {1} renamed to keep both; " +
        "{2} exact duplicate(s) kept aside in quarantine; " +
        "{3} skipped (stay where they are).") -f `
        $moves.Count, @($moves | Where-Object { $_.renamed }).Count,
        $dups.Count, $skips.Count)
    foreach ($entry in @($entries | Select-Object -First 20)) {
        if ($entry.action -eq 'skip') {
            Write-Host "  skip: $($entry.from) ($($entry.reason))"
        } else {
            Write-Host "  $($entry.action): $($entry.from) -> $($entry.to)"
        }
    }
    if ($entries.Count -gt 20) {
        Write-Host "  ... and $($entries.Count - 20) more"
    }
    if (-not $Apply) {
        Write-Host '[dry-run] Nothing moved. Re-run with -Apply to journal + merge (undoable).'
        return [pscustomobject]@{
            dry_run = $true; plan = $Plan; journal_path = $null
            count = $moves.Count
        }
    }
    # Preflight: nothing moves unless every entry still checks out.
    foreach ($entry in @($entries |
            Where-Object { $_.action -in @('move', 'duplicate') })) {
        $fromOk = $false
        foreach ($src in @($Plan.sources)) {
            if (Test-WTPathUnderRoot ([string]$entry.from) `
                    ([string]$src)) { $fromOk = $true }
        }
        if (-not $fromOk) {
            throw "Merge plan entry is outside the named sources: $($entry.from) -- nothing moved."
        }
        $toOk = (Test-WTPathUnderRoot ([string]$entry.to) `
                ([string]$Plan.destination)) -or
            ($entry.quarantine_root -and
             (Test-WTPathUnderRoot ([string]$entry.to) `
                ([string]$entry.quarantine_root)))
        if (-not $toOk) {
            throw "Merge plan target is outside the destination/quarantine: $($entry.to) -- nothing moved."
        }
        if (-not (Test-Path -LiteralPath $entry.from -PathType Leaf)) {
            throw "Merge source file vanished since preview: $($entry.from) -- nothing moved. Preview again."
        }
        if (Test-Path -LiteralPath $entry.to) {
            throw "Merge target appeared since preview: $($entry.to) -- WinTune never overwrites, nothing moved. Preview again."
        }
        $skip = Get-WTPreflightSkip ([string]$entry.from)
        if ($skip) {
            throw "Merge stopped before moving anything: $($entry.from) -- $skip. Preview again."
        }
    }
    if ($Plan.cross_drive) {
        $free = Get-WTDestinationFreeBytes ([string]$Plan.destination)
        $needed = [long](($moves | Measure-Object size -Sum).Sum)
        if ($null -ne $free -and $free -lt $needed) {
            throw ('Not enough free space on the destination ' +
                "drive: $needed bytes to copy, $free bytes free. " +
                'Nothing was moved.')
        }
    }
    # Destination ancestors that do not exist yet (undo removes
    # them again only if still empty).
    $createdDirs = [System.Collections.ArrayList]@()
    $cursor = [string]$Plan.destination
    while ($cursor -and
            -not (Test-Path -LiteralPath $cursor -PathType Container)) {
        [void]$createdDirs.Add($cursor)
        $parent = Split-Path $cursor -Parent
        if (-not $parent -or $parent -eq $cursor) { break }
        $cursor = $parent
    }
    if (-not (Test-Path -LiteralPath $JournalDir)) {
        New-Item -ItemType Directory -Path $JournalDir -Force |
            Out-Null
    }
    $journalPath = Get-WTUniqueJournalPath -Directory $JournalDir `
        -Prefix 'merge'
    $journalEntries = @($entries | ForEach-Object {
        [pscustomobject][ordered]@{
            action = [string]$_.action
            from = [string]$_.from; to = $_.to
            source = [string]$_.source; rel = [string]$_.rel
            to_rel = $_.to_rel; size = [long]$_.size
            sha256 = $_.sha256; renamed = [bool]$_.renamed
            reason = $_.reason
            quarantine_root = $_.quarantine_root
            status = if ($_.action -eq 'skip') { 'skipped' }
                     else { 'planned' }
        }
    })
    $journal = [pscustomobject][ordered]@{
        kind = 'folder-merge'; status = 'applying'
        time = (Get-Date).ToString('o')
        sources = @($Plan.sources)
        destination = [string]$Plan.destination
        destination_existed = [bool]$Plan.destination_exists
        cross_drive = [bool]$Plan.cross_drive
        same_drive = -not [bool]$Plan.cross_drive
        total_bytes = [long](($moves |
            Measure-Object size -Sum).Sum)
        entries = $journalEntries
        directories = @($Plan.directories)
        created_directories = @($createdDirs)
        removed_directories = @()
    }
    # Record exactly which destination/quarantine directories do
    # not exist yet, so Undo removes ONLY folders this merge
    # created (never a pre-existing destination subfolder that
    # merely happens to be empty after undo).
    $createdDestDirs = [System.Collections.ArrayList]@()
    foreach ($entry in @($journalEntries |
            Where-Object { $_.action -in @('move', 'duplicate') })) {
        $cursor = Split-Path ([string]$entry.to) -Parent
        $stopAt = if ($entry.action -eq 'duplicate' -and
                $entry.quarantine_root) {
            [string]$entry.quarantine_root
        } else { [string]$Plan.destination }
        while ($cursor -and
                ((Test-WTPathUnderRoot $cursor $stopAt) -or
                 $cursor.ToLowerInvariant() -eq
                    $stopAt.ToLowerInvariant())) {
            if (-not (Test-Path -LiteralPath $cursor) -and
                    $createdDestDirs -notcontains $cursor) {
                [void]$createdDestDirs.Add($cursor)
            }
            if ($cursor.ToLowerInvariant() -eq
                    $stopAt.ToLowerInvariant()) { break }
            $cursor = Split-Path $cursor -Parent
        }
    }
    $journal | Add-Member -NotePropertyName `
        created_destination_directories `
        -NotePropertyValue @($createdDestDirs) `
        -Force
    # Journal FIRST, before anything moves.
    Write-WTMergeJournal -Journal $journal -Path $journalPath
    $done = 0
    $progressTotal = @($journal.entries |
        Where-Object { $_.action -in @('move', 'duplicate') }).Count
    Start-WTSleepGuard
    try {
        Write-WTProgress -Done 0 -Total $progressTotal `
            -Stage 'Applying journal-first'
        foreach ($entry in @($journal.entries |
                Where-Object { $_.action -in @('move', 'duplicate') })) {
            Write-WTProgress -Done $done -Total $progressTotal `
                -Current ([string]$entry.from) -Stage 'Moving files'
            $parent = Split-Path ([string]$entry.to) -Parent
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force |
                    Out-Null
            }
            # Pre-move leaf check, immediately before moving: the
            # plan may be stale. Source must still be a plain file
            # (not swapped for a folder/junction), destination must
            # still be absent (Move-Item onto an existing folder
            # would drop the file INSIDE it), and the parent must
            # be a real folder, not a file or junction.
            $srcItem = Get-Item -LiteralPath $entry.from -Force `
                -ErrorAction Stop
            if ($srcItem.PSIsContainer -or
                    ($srcItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Merge source is no longer a plain file: $($entry.from) -- stopped, journal kept."
            }
            if ([long]$srcItem.Length -ne [long]$entry.size) {
                throw "Merge source changed size since preview: $($entry.from) -- stopped, journal kept. Preview again."
            }
            $parentItem = Get-Item -LiteralPath $parent -Force `
                -ErrorAction Stop
            if (-not $parentItem.PSIsContainer -or
                    ($parentItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Merge destination parent is not a plain folder: $parent -- stopped, journal kept."
            }
            if (Test-Path -LiteralPath $entry.to) {
                throw "Merge target appeared since preview: $($entry.to) -- WinTune never overwrites. Stopped, journal kept."
            }
            Move-Item -LiteralPath $entry.from `
                -Destination $entry.to -ErrorAction Stop
            $landed = Get-Item -LiteralPath $entry.to `
                -ErrorAction Stop
            if ([long]$landed.Length -ne [long]$entry.size) {
                throw "Merge verification failed (size): $($entry.to)"
            }
            if ($entry.sha256) {
                $hash = (Get-FileHash -LiteralPath $entry.to `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
                if ($hash -ne $entry.sha256) {
                    throw "Merge verification failed (hash): $($entry.to)"
                }
            }
            $entry.status = 'applied'
            $done++
            Write-WTProgress -Done $done -Total $progressTotal `
                -Current ([string]$entry.from) -Stage 'Moving files'
            if ($done % 25 -eq 0) {
                Write-WTMergeJournal -Journal $journal `
                    -Path $journalPath
            }
        }
    } catch {
        $journal.status = 'partial-failed'
        $journal | Add-Member -NotePropertyName error `
            -NotePropertyValue $_.Exception.Message -Force
        Write-WTMergeJournal -Journal $journal -Path $journalPath
        Write-Host ("FAILED part-way: {0}" -f $_.Exception.Message) `
            -ForegroundColor Red
        Write-Host "Journal: $journalPath"
        Write-Host 'Files that landed are recorded in the journal; Undo puts them back. Nothing was auto-deleted.'
        throw
    } finally { Stop-WTSleepGuard }
    # Remove source folders only when truly empty now (skipped
    # files keep their folder). Deepest first, journalled.
    $removed = [System.Collections.ArrayList]@()
    # Dedupe by path value first, then deepest-first. (Sort-Object
    # { $_.Length } -Unique would dedupe BY LENGTH: 'Photos 2' and
    # 'Photos 3' have equal length, so one empty source folder was
    # dropped from removal -- v1.23.0 Pester failure.)
    $candidateDirs = @(
        @($Plan.directories | ForEach-Object {
            Join-Path ([string]$_.source) ([string]$_.rel) }) +
        @($Plan.sources) | Select-Object -Unique
    ) | Sort-Object { $_.Length } -Descending
    foreach ($dir in $candidateDirs) {
        if ((Test-Path -LiteralPath $dir -PathType Container) -and
                @(Get-ChildItem -LiteralPath $dir -Force `
                    -ErrorAction SilentlyContinue).Count -eq 0) {
            Remove-Item -LiteralPath $dir -Force -ErrorAction Stop
            [void]$removed.Add($dir)
        }
    }
    $journal.removed_directories = @($removed)
    $journal.status = 'applied'
    Write-WTMergeJournal -Journal $journal -Path $journalPath
    Write-Host (("Merged and verified: {0} file(s) moved, {1} " +
        "duplicate(s) kept aside, {2} skipped, {3} empty " +
        "folder(s) removed.") -f $moves.Count, $dups.Count,
        $skips.Count, $removed.Count) -ForegroundColor Green
    Write-Host "Journal: $journalPath"
    Write-Host 'Undo everything with:'
    Write-Host "  Undo-WTMergeFolders -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    return [pscustomobject]@{
        dry_run = $false; plan = $Plan
        journal_path = $journalPath; count = $moves.Count
        duplicate_count = $dups.Count
        skipped_count = $skips.Count
    }
}

function Merge-WTFolders {
    <# .SYNOPSIS Merge several folders into one destination.
       Dry-run by default; -Apply journals first, moves, verifies.
       Undo with Undo-WTMergeFolders -JournalPath '<printed>'. #>
    param(
        [Parameter(Mandatory)][string[]]$Sources,
        [Parameter(Mandatory)][string]$Destination,
        [switch]$Apply,
        [switch]$AllowCrossDrive,
        [string]$QuarantineRoot = '',
        [string]$JournalDir = (Join-Path `
            (Split-Path $PSScriptRoot -Parent) 'backups\merge')
    )
    $plan = Get-WTMergePlan -Sources $Sources `
        -Destination $Destination `
        -AllowCrossDrive:$AllowCrossDrive `
        -QuarantineRoot $QuarantineRoot
    foreach ($warning in @($plan.warnings)) {
        Write-Host "  note: $warning" -ForegroundColor Yellow
    }
    if (-not $plan.ok) {
        foreach ($refusal in @($plan.refusals)) {
            Write-Host "  REFUSED: $refusal" -ForegroundColor Red
        }
        throw ('Merge refused: ' + (@($plan.refusals) -join ' ') +
            ' Nothing moved.')
    }
    return Invoke-WTMergePlan -Plan $plan -Apply:$Apply `
        -JournalDir $JournalDir
}

function Undo-WTMergeFolders {
    <# .SYNOPSIS Restore the original folders from a merge journal.
       Validates first (every moved file present at its merged
       location or already back, original spot free -- undo never
       overwrites), recreates source folders including empty
       ones, moves everything back in reverse, verifies, then
       removes destination/quarantine folders WinTune created
       only if they are empty. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath)) {
        throw (Get-WTUndoRecoveryMessage -JournalPath $JournalPath)
    }
    $journal = Get-Content -LiteralPath $JournalPath -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    if ($journal.kind -ne 'folder-merge') {
        throw "Not a folder-merge journal: $JournalPath"
    }
    if ($journal.status -eq 'undone') {
        throw 'This merge was already undone. Nothing moved.'
    }
    $movable = @($journal.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    # Preflight everything before moving anything back. Entries
    # still 'planned' whose file already landed (crash between
    # journal writes) are treated as applied.
    foreach ($entry in $movable) {
        $atTo = Test-Path -LiteralPath $entry.to -PathType Leaf
        $atFrom = Test-Path -LiteralPath $entry.from -PathType Leaf
        if ($atTo -and $atFrom) {
            throw ("Cannot undo: both '$($entry.from)' and " +
                "'$($entry.to)' exist and undo never overwrites. " +
                'Move one aside yourself, then re-run undo. ' +
                "Journal left as-is at $JournalPath.")
        }
        if (-not $atTo -and -not $atFrom) {
            throw (Get-WTUndoRecoveryMessage `
                -JournalPath $JournalPath -Target $entry.to)
        }
    }
    if ($journal.cross_drive) {
        Write-Host ('Undo is also a cross-drive copy for files ' +
            'that came from another drive: it can take a long time.')
    }
    Start-WTSleepGuard
    $restored = 0
    try {
        foreach ($src in @($journal.sources)) {
            if (-not (Test-Path -LiteralPath $src)) {
                New-Item -ItemType Directory -Path $src -Force |
                    Out-Null
            }
        }
        foreach ($dir in @($journal.directories)) {
            $full = Join-Path ([string]$dir.source) ([string]$dir.rel)
            if (-not (Test-Path -LiteralPath $full)) {
                New-Item -ItemType Directory -Path $full -Force |
                    Out-Null
            }
        }
        $reversed = @($movable)
        [array]::Reverse($reversed)
        Write-WTProgress -Done 0 -Total @($movable).Count `
            -Stage 'Undoing from the journal'
        foreach ($entry in $reversed) {
            Write-WTProgress -Done $restored `
                -Total @($movable).Count `
                -Current ([string]$entry.to) `
                -Stage 'Moving files back'
            if (Test-Path -LiteralPath $entry.from -PathType Leaf) {
                $entry.status = 'undone'
                continue  # already back in place
            }
            $parent = Split-Path ([string]$entry.from) -Parent
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force |
                    Out-Null
            }
            Move-Item -LiteralPath $entry.to `
                -Destination $entry.from -ErrorAction Stop
            $landed = Get-Item -LiteralPath $entry.from `
                -ErrorAction Stop
            if ([long]$landed.Length -ne [long]$entry.size) {
                throw "Undo verification failed (size): $($entry.from)"
            }
            if ($entry.sha256) {
                $hash = (Get-FileHash -LiteralPath $entry.from `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
                if ($hash -ne $entry.sha256) {
                    throw "Undo verification failed (hash): $($entry.from)"
                }
            }
            $entry.status = 'undone'
            $restored++
            Write-WTProgress -Done $restored `
                -Total @($movable).Count `
                -Current ([string]$entry.to) `
                -Stage 'Moving files back'
            if ($restored % 25 -eq 0) {
                Write-WTMergeJournal -Journal $journal `
                    -Path $JournalPath
            }
        }
    } finally { Stop-WTSleepGuard }
    # Clean up ONLY folders this merge created (recorded in the
    # journal before anything moved) and only when still empty and
    # not a junction. Pre-existing destination/quarantine folders
    # are never removed, even if undo left them empty. Journals
    # from older versions lack created_destination_directories:
    # for those, only the recorded destination ancestors are
    # candidates -- when in doubt, leave the folder.
    $cleanup = [System.Collections.ArrayList]@()
    if ($journal.PSObject.Properties[
            'created_destination_directories']) {
        foreach ($dir in @($journal.created_destination_directories)) {
            [void]$cleanup.Add([string]$dir)
        }
    }
    foreach ($dir in @($journal.created_directories)) {
        [void]$cleanup.Add([string]$dir)
    }
    foreach ($dir in @($cleanup | Select-Object -Unique |
            Sort-Object { $_.Length } -Descending)) {
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
            continue
        }
        $dirItem = Get-Item -LiteralPath $dir -Force `
            -ErrorAction SilentlyContinue
        if (-not $dirItem -or ($dirItem.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)) {
            continue
        }
        if (@(Get-ChildItem -LiteralPath $dir -Force `
                -ErrorAction SilentlyContinue).Count -eq 0) {
            Remove-Item -LiteralPath $dir -Force `
                -ErrorAction SilentlyContinue
        }
    }
    $journal.status = 'undone'
    Write-WTMergeJournal -Journal $journal -Path $JournalPath
    Write-Host (("Undone: {0} file(s) back in their original " +
        'folders.') -f $restored) -ForegroundColor Green
    return [pscustomobject]@{
        undone = $true; restored = $restored
        journal_path = $JournalPath
    }
}
