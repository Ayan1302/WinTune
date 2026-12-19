# WinTune Next: duplicate finder + quarantine plan (never delete).
# PS 5.1 + PS 7 compatible.
#
# Philosophy, same as the rest of WinTune: measure first, dry-run by
# default, journal-first, verified undo. A duplicate is only ever a
# VERIFIED duplicate: same size AND same SHA256. The scan hashes
# same-size candidates only; large files get a sample hash (head +
# middle + tail) first and a full hash only when samples collide,
# so multi-GB archives that differ are rejected after reading
# kilobytes, not gigabytes. Name/size alone -- "(1)" copies
# included -- is a hint, never proof.
#
# Nothing here deletes. Extra copies are planned into a dated
# quarantine folder and moved only through Invoke-WTStoragePlan
# (journal-first, verified undo) after human plan review.
# Permanent deletion stays a separate manual decision. App/game/
# system folders are never scanned into a plan, and files under the
# size floor (default 1 MB) are skipped.
#
# Standalone: auto-load dependencies when they are not already
# loaded. See lib/Common.ps1 and lib/Storage.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Invoke-WTStoragePlan -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Storage.ps1')
}

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/Duplicates.Tests.ps1)
# ---------------------------------------------------------------------------

function Get-WTDuplicateCopyRank {
    <# .SYNOPSIS 1 for 'name (1).ext' / 'name - Copy.ext' style
       duplicate-download names, else 0. Pure string work. #>
    param([Parameter(Mandatory)][string]$Path)
    $name = @((ConvertTo-WTStorageNormalPath $Path) -split '\\')[-1]
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($name)
    if ($stem -match '( \(\d+\)| - [Cc]opy( \(\d+\))?| [Cc]opy( \(\d+\))?)$') {
        return 1
    }
    return 0
}

function Test-WTDuplicateManagedPath {
    <# .SYNOPSIS $true inside app/game/system folders, where
       duplicates are never planned. The Organised tree is allowed:
       it is the primary scan target (v1.4.0), unlike the drive
       organiser which must not re-organise its own output.

       With -Root, only segments BELOW the named scan root are
       judged (v1.4.1): the root was explicitly named by the user,
       so ancestor segments (profile container, Downloads, the
       Organised tree itself) must never refuse its contents --
       the first laptop run found almost nothing because the
       whole-path check could refuse the organised tree the scan
       was pointed at. A game/system folder below the root, or a
       root that is itself a game/system folder, still refuses. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [string]$Root
    )
    if ($Root) {
        $normalRoot = (ConvertTo-WTStorageNormalPath $Root).
            TrimEnd('\')
        $normalPath = ConvertTo-WTStorageNormalPath $Path
        if (Test-WTPathUnderRoot $normalPath $normalRoot) {
            $relative = $normalPath.Substring(
                $normalRoot.Length).TrimStart('\')
            # Judge below-root folder segments only; last segment
            # is the file (or placeholder) name.
            $segments = @($relative -split '\\' |
                Where-Object { $_ })
            if ($segments.Count -gt 1) {
                foreach ($segment in
                        $segments[0..($segments.Count - 2)]) {
                    if ($segment.ToLowerInvariant() -in
                            @('organised', 'organized')) { continue }
                    if (Test-WTSystemOrAppFolderName $segment) {
                        return $true
                    }
                }
            }
            return $false
        }
        # Path is the root itself or outside it: fall through to
        # the whole-path check, but a named Organised/Downloads
        # root is a legitimate target, not a managed folder.
        if ($normalPath.ToLowerInvariant() -eq
                $normalRoot.ToLowerInvariant()) {
            $rootName = @($normalRoot -split '\\')[-1]
            if ($rootName.ToLowerInvariant() -in
                    @('organised', 'organized', 'downloads',
                      'documents', 'desktop', 'pictures')) {
                return $false
            }
            return [bool](Test-WTSystemOrAppFolderName $rootName)
        }
    }
    return (Test-WTPathInSystemOrAppFolder $Path -AllowOrganised)
}

function Get-WTDuplicateKeepChoice {
    <# .SYNOPSIS Pick the copy to keep from one verified group, with
       reasoning a human can disagree with before anything moves.
       Preference: no "(1)"/"- Copy" suffix, then shortest path,
       then oldest file. Returns keep / extras / reason. #>
    param([Parameter(Mandatory)][object[]]$Files)
    $ranked = @($Files | Sort-Object `
        @{ Expression = { Get-WTDuplicateCopyRank `
            ([string](Get-WTOpt $_ 'path' '')) } }, `
        @{ Expression = { ([string](Get-WTOpt $_ 'path' '')).Length } }, `
        @{ Expression = {
            $age = Get-WTOpt $_ 'age_days' $null
            if ($null -eq $age) { 0 } else { -[double]$age } } }, `
        @{ Expression = {
            $written = [string](Get-WTOpt $_ 'last_write_time' '')
            if ($written) { $written } else { '9999' } } }, `
        @{ Expression = {
            ([string](Get-WTOpt $_ 'path' '')).ToLowerInvariant() } })
    $keep = $ranked[0]
    $extras = @($ranked | Select-Object -Skip 1)
    $reasons = @()
    $keepRank = Get-WTDuplicateCopyRank ([string](Get-WTOpt $keep 'path' ''))
    $anyCopy = @($extras | Where-Object {
        (Get-WTDuplicateCopyRank ([string](Get-WTOpt $_ 'path' ''))) -gt 0
    }).Count -gt 0
    if ($keepRank -eq 0 -and $anyCopy) {
        $reasons += "no '(1)'/'- Copy' suffix"
    }
    $keepLength = ([string](Get-WTOpt $keep 'path' '')).Length
    if ($ranked.Count -gt 1 -and $keepLength -lt
            ([string](Get-WTOpt $ranked[1] 'path' '')).Length) {
        $reasons += 'shortest path'
    }
    if ($reasons.Count -eq 0) { $reasons += 'oldest copy' }
    return [ordered]@{
        keep = $keep
        extras = $extras
        reason = 'kept: ' + ($reasons -join ', ')
    }
}

function Get-WTSampleHash {
    <# .SYNOPSIS SHA256 over head + middle + tail samples (64 KB
       each) plus the file size. Fast rejection for large files:
       samples that differ cannot be duplicates. Sample collisions
       still need a full hash before anything is called verified.
       Throws on locked/unreadable files; callers report and skip. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][long]$SizeBytes
    )
    $chunk = 65536
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
            $sizeBytesArray = [System.BitConverter]::GetBytes($SizeBytes)
            [void]$sha.TransformBlock($sizeBytesArray, 0,
                $sizeBytesArray.Length, $sizeBytesArray, 0)
            $offsets = @(0,
                [long][math]::Max(0, ($SizeBytes / 2) - ($chunk / 2)),
                [long][math]::Max(0, $SizeBytes - $chunk))
            $buffer = New-Object byte[] $chunk
            foreach ($offset in $offsets) {
                [void]$stream.Seek($offset,
                    [System.IO.SeekOrigin]::Begin)
                $read = $stream.Read($buffer, 0, $chunk)
                if ($read -gt 0) {
                    [void]$sha.TransformBlock($buffer, 0, $read,
                        $buffer, 0)
                }
            }
            [void]$sha.TransformFinalBlock(
                (New-Object byte[] 0), 0, 0)
            return ([System.BitConverter]::ToString($sha.Hash) `
                -replace '-', '').ToLowerInvariant()
        } finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

# ---------------------------------------------------------------------------
# Scan (read-only)
# ---------------------------------------------------------------------------

function Get-WTDuplicateScan {
    <# .SYNOPSIS Recursive duplicate scan of the given roots.
       Read-only: enumerates, groups by size, hashes same-size
       candidates (sample-then-full for large files). Skips files
       under -MinSizeMB (default 1), app/game/system folders
       (never descended into), reparse points, and quarantine
       folders. Locked/unreadable files are reported in errors and
       skipped, never planned. Contains file names -- review
       before sharing. #>
    param(
        [string[]]$Roots = @('D:\Downloads\Organised', 'D:\Downloads'),
        [double]$MinSizeMB = 1,
        [long]$SampleThresholdBytes = 8MB,
        [switch]$Quiet
    )
    $now = Get-Date
    $minBytes = [long]($MinSizeMB * 1MB)
    $candidates = @()
    $skipped = @()
    $errors = @()
    $scannedFiles = 0
    $scannedBytes = 0.0
    $rootStats = @()
    # Canonical-path dedupe ACROSS roots (v1.4.2): the default
    # roots overlap (Organised inside Downloads), so without this
    # every organised file is collected twice and forms a phantom
    # duplicate group with itself -- 74 'groups', 4 real extras,
    # keep-only plan lines on the v1.4.1 laptop run. A file seen
    # via an earlier root is counted as overlap, never re-scanned.
    $seenPaths = @{}

    foreach ($root in $Roots) {
        if (-not $root -or -not (Test-Path -LiteralPath $root `
                -PathType Container)) {
            $errors += [ordered]@{ path = [string]$root
                error = 'root not found; skipped' }
            continue
        }
        if (-not $Quiet) {
            Write-Host "Scanning $root (read-only)..."
        }
        $rootScanned = 0; $rootCandidates = 0; $rootSkipped = 0
        $rootOverlap = 0
        # Iterative walk so managed folders are pruned, not entered.
        $stack = New-Object System.Collections.Stack
        $stack.Push((Get-Item -LiteralPath $root))
        while ($stack.Count -gt 0) {
            $dir = $stack.Pop()
            $children = @(Get-ChildItem -LiteralPath $dir.FullName `
                -Force -ErrorAction SilentlyContinue)
            foreach ($item in $children) {
                try {
                    if ($item.Attributes -band
                            [System.IO.FileAttributes]::ReparsePoint) {
                        continue
                    }
                    if ($item.PSIsContainer) {
                        $lowerName = $item.Name.ToLowerInvariant()
                        if ($lowerName -eq 'wintune-quarantine' -or
                                $lowerName -eq 'quarantine') {
                            $skipped += [ordered]@{
                                path = $item.FullName
                                reason = 'quarantine folder; ' +
                                         'already set aside' }
                            continue
                        }
                        if (Test-WTDuplicateManagedPath `
                                ($item.FullName + '\placeholder') `
                                -Root $root) {
                            $rootSkipped++
                            $skipped += [ordered]@{
                                path = $item.FullName
                                reason = 'app/game/system folder; ' +
                                         'refused, not entered' }
                            continue
                        }
                        $stack.Push($item)
                        continue
                    }
                    $canonical = (ConvertTo-WTStorageNormalPath `
                        $item.FullName).ToLowerInvariant()
                    if ($seenPaths.ContainsKey($canonical)) {
                        $rootOverlap++
                        continue
                    }
                    $seenPaths[$canonical] = $true
                    $scannedFiles++; $rootScanned++
                    $scannedBytes += $item.Length
                    if ($item.Length -lt $minBytes) { continue }
                    if (Test-WTDuplicateManagedPath $item.FullName `
                            -Root $root) {
                        $rootSkipped++
                        $skipped += [ordered]@{
                            path = $item.FullName
                            reason = 'inside app/game/system ' +
                                     'folder; refused' }
                        continue
                    }
                    $candidates += [ordered]@{
                        path = $item.FullName
                        name = $item.Name
                        size_bytes = [long]$item.Length
                        size_mb = [math]::Round(
                            $item.Length / 1MB, 2)
                        last_write_time = $item.LastWriteTime.
                            ToString('yyyy-MM-ddTHH:mm:ss')
                        age_days = [int]($now -
                            $item.LastWriteTime).TotalDays
                    }
                    $rootCandidates++
                } catch {
                    $errors += [ordered]@{
                        path = [string]$item.FullName
                        error = $_.Exception.Message }
                }
            }
        }
        $rootStats += [ordered]@{
            root = [string]$root
            scanned_files = $rootScanned
            candidate_files = $rootCandidates
            skipped_managed = $rootSkipped
            overlap_files = $rootOverlap
        }
        if (-not $Quiet) {
            Write-Host (("  {0}: {1} unique file(s) seen, {2} " +
                "candidate(s) >= {3} MB, {4} managed skip(s), " +
                "{5} overlap file(s) already seen via an earlier " +
                "root.") -f $root, $rootScanned, $rootCandidates,
                $MinSizeMB, $rootSkipped, $rootOverlap)
        }
    }

    # Belt and braces: collection already dedupes by canonical
    # path across roots; enforce it again here so no caller or
    # future refactor can reintroduce phantom self-duplicates.
    $seen = @{}; $unique = @()
    foreach ($candidate in $candidates) {
        $key = (ConvertTo-WTStorageNormalPath `
            ([string]$candidate.path)).ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $unique += $candidate
    }
    $candidates = $unique

    $bySize = @{}
    foreach ($candidate in $candidates) {
        $key = [string]$candidate.size_bytes
        if (-not $bySize.ContainsKey($key)) { $bySize[$key] = @() }
        $bySize[$key] += $candidate
    }
    $toHash = @()
    foreach ($key in $bySize.Keys) {
        if (@($bySize[$key]).Count -gt 1) { $toHash += @($bySize[$key]) }
    }
    $hashBytes = 0.0
    foreach ($file in $toHash) { $hashBytes += $file.size_bytes }
    if (-not $Quiet) {
        Write-Host (("{0} file(s) >= {1} MB; {2} share a size with " +
            "another file ({3} GB) and will be hashed. Large files " +
            "are sample-hashed first, so this is usually much " +
            "faster than reading every byte.") -f $candidates.Count,
            $MinSizeMB, $toHash.Count,
            [math]::Round($hashBytes / 1GB, 2))
    }

    # Pass 1: sample hash for large files, full hash for small.
    $hashed = @()
    $done = 0
    foreach ($file in $toHash) {
        $done++
        if (-not $Quiet -and ($done % 100 -eq 0 -or
                $done -eq $toHash.Count)) {
            Write-Host ("  hashing {0}/{1}..." -f $done, $toHash.Count)
        }
        try {
            if ($file.size_bytes -gt $SampleThresholdBytes) {
                $file['sample_hash'] = Get-WTSampleHash `
                    -Path $file.path -SizeBytes $file.size_bytes
            } else {
                $file['hash'] = (Get-FileHash -LiteralPath $file.path `
                    -Algorithm SHA256 -ErrorAction Stop).Hash.
                    ToLowerInvariant()
            }
            $hashed += $file
        } catch {
            $errors += [ordered]@{ path = $file.path
                error = 'unreadable/locked; skipped: ' +
                        $_.Exception.Message }
        }
    }
    # Pass 2: full hash only where samples collide.
    $bySample = @{}
    foreach ($file in $hashed) {
        if ($file.Contains('sample_hash')) {
            $key = "$($file.size_bytes)|$($file.sample_hash)"
            if (-not $bySample.ContainsKey($key)) {
                $bySample[$key] = @()
            }
            $bySample[$key] += $file
        }
    }
    foreach ($key in $bySample.Keys) {
        $members = @($bySample[$key])
        if ($members.Count -lt 2) { continue }
        if (-not $Quiet) {
            Write-Host (("  sample match: full-hashing {0} file(s) " +
                "of {1} MB...") -f $members.Count,
                $members[0].size_mb)
        }
        foreach ($file in $members) {
            try {
                $file['hash'] = (Get-FileHash -LiteralPath $file.path `
                    -Algorithm SHA256 -ErrorAction Stop).Hash.
                    ToLowerInvariant()
            } catch {
                $errors += [ordered]@{ path = $file.path
                    error = 'unreadable/locked; skipped: ' +
                            $_.Exception.Message }
            }
        }
    }

    $byHash = @{}
    foreach ($file in $hashed) {
        if (-not $file.Contains('hash')) { continue }
        $key = "$($file.size_bytes)|$($file.hash)"
        if (-not $byHash.ContainsKey($key)) { $byHash[$key] = @() }
        $byHash[$key] += $file
    }
    $groups = @()
    foreach ($key in $byHash.Keys) {
        # A group needs >= 2 DISTINCT paths; the same file listed
        # twice is one file, never a duplicate of itself.
        $distinctSeen = @{}; $members = @()
        foreach ($member in @($byHash[$key])) {
            $memberKey = (ConvertTo-WTStorageNormalPath `
                ([string]$member.path)).ToLowerInvariant()
            if ($distinctSeen.ContainsKey($memberKey)) { continue }
            $distinctSeen[$memberKey] = $true
            $members += $member
        }
        if ($members.Count -lt 2) { continue }
        $groups += [ordered]@{
            hash = $members[0].hash
            size_bytes = [long]$members[0].size_bytes
            size_mb = $members[0].size_mb
            files = @($members | ForEach-Object {
                [ordered]@{
                    path = $_.path; name = $_.name
                    size_bytes = $_.size_bytes; size_mb = $_.size_mb
                    last_write_time = $_.last_write_time
                    age_days = $_.age_days
                } })
        }
    }
    $groups = @($groups | Sort-Object `
        @{ Expression = { -$_.size_mb * (@($_.files).Count - 1) } })

    return [ordered]@{
        roots = @($Roots)
        min_size_mb = $MinSizeMB
        scanned_files = $scannedFiles
        scanned_mb = [math]::Round($scannedBytes / 1MB, 1)
        candidate_files = $candidates.Count
        root_stats = $rootStats
        hashed_files = $toHash.Count
        groups = $groups
        skipped = @($skipped | Select-Object -First 200)
        skipped_count = $skipped.Count
        errors = $errors
    }
}

function Get-WTDuplicatePlan {
    <# .SYNOPSIS Quarantine plan for extra copies. Pure: proposes
       moves, touches nothing. Keep-one per group (no "(1)" suffix,
       shortest path, oldest -- reasoning included); extras move
       to <QuarantineRoot>\<yyyy-MM-dd>\<parent folder>\<name>,
       never overwriting. Apply via Invoke-WTStoragePlan with
       -AllowOrganisedSources; undo from its journal. #>
    param(
        [Parameter(Mandatory)]$Scan,
        [string]$QuarantineRoot,
        [string]$DateStamp = (Get-Date -Format 'yyyy-MM-dd')
    )
    $plan = @()
    $used = @{}
    $groupSummaries = @()
    $reclaimableMB = 0.0
    foreach ($group in @(Get-WTOpt $Scan 'groups' @())) {
        # Distinct paths only (v1.4.2): phantom self-duplicates
        # from overlapping roots collapse to one file and the
        # group is dropped, never exported keep-only.
        $distinctSeen = @{}; $files = @()
        foreach ($file in @(Get-WTOpt $group 'files' @())) {
            $fileKey = (ConvertTo-WTStorageNormalPath `
                ([string](Get-WTOpt $file 'path' ''))).
                ToLowerInvariant()
            if (-not $fileKey -or
                    $distinctSeen.ContainsKey($fileKey)) { continue }
            $distinctSeen[$fileKey] = $true
            $files += $file
        }
        if ($files.Count -lt 2) { continue }
        $choice = Get-WTDuplicateKeepChoice -Files $files
        $keepPath = [string](Get-WTOpt $choice.keep 'path' '')
        $sizeMB = [double](Get-WTOpt $group 'size_mb' 0)
        $extraPaths = @()
        foreach ($extra in @($choice.extras)) {
            $from = [string](Get-WTOpt $extra 'path' '')
            if (-not $from) { continue }
            if ((ConvertTo-WTStorageNormalPath $from).
                    ToLowerInvariant() -eq
                    (ConvertTo-WTStorageNormalPath $keepPath).
                    ToLowerInvariant()) { continue }
            if (Test-WTDuplicateManagedPath $from) { continue }
            $extraPaths += $from
            # Default quarantine sits on the SAME drive as the
            # duplicate (instant move; space reclaimable there
            # after manual deletion), not on the repo drive.
            $rootForFile = $QuarantineRoot
            if (-not $rootForFile) {
                $drive = (ConvertTo-WTStorageNormalPath $from).
                    Substring(0, 2)
                $rootForFile = "$drive\WinTune-Quarantine"
            }
            $dest = Get-WTQuarantinePath -FromPath $from `
                -QuarantineRoot $rootForFile -DateStamp $DateStamp
            if ($used.ContainsKey($dest.ToLowerInvariant())) {
                $destDir = Split-Path $dest -Parent
                $base = [System.IO.Path]::GetFileNameWithoutExtension(
                    $dest)
                $extension = [System.IO.Path]::GetExtension($dest)
                for ($i = 1; $i -lt 1000; $i++) {
                    $candidate = Join-Path $destDir `
                        ("{0}-{1}{2}" -f $base, $i, $extension)
                    if (-not $used.ContainsKey(
                            $candidate.ToLowerInvariant())) {
                        $dest = $candidate
                        break
                    }
                }
            }
            $used[$dest.ToLowerInvariant()] = $true
            $reclaimableMB += $sizeMB
            $plan += [pscustomobject][ordered]@{
                action = 'quarantine'
                from = $from
                to = $dest
                size_mb = $sizeMB
                hash = [string](Get-WTOpt $group 'hash' '')
                keep_path = $keepPath
                reason = 'verified duplicate (same size + ' +
                    "SHA256) of kept copy; $($choice.reason); " +
                    'quarantine is a move, restorable via undo'
            }
        }
        # No quarantine line, no group: a summary with zero
        # extras (all filtered as managed) is not exported.
        if ($extraPaths.Count -lt 1) { continue }
        $groupSummaries += [ordered]@{
            hash = [string](Get-WTOpt $group 'hash' '')
            size_mb = $sizeMB
            copies = $files.Count
            keep = $keepPath
            keep_reason = $choice.reason
            extras = $extraPaths
            reclaimable_mb = [math]::Round(
                $sizeMB * $extraPaths.Count, 2)
        }
    }
    return [ordered]@{
        plan = @($plan)
        count = @($plan).Count
        reclaimable_mb = [math]::Round($reclaimableMB, 2)
        reclaimable_gb = [math]::Round($reclaimableMB / 1024, 2)
        quarantine_root = if ($QuarantineRoot) { $QuarantineRoot }
            else { '<drive>:\WinTune-Quarantine (same drive as each duplicate)' }
        groups = $groupSummaries
    }
}

function Export-WTDuplicatePlan {
    <# .SYNOPSIS Write duplicates-plan.txt/.csv/.json (+ scan JSON)
       for human review. Contains file names: review before
       sharing. Moves nothing. #>
    param(
        [Parameter(Mandatory)]$Scan,
        [Parameter(Mandatory)]$PlanResult,
        [string]$OutDir = (Join-Path `
            (Split-Path $PSScriptRoot -Parent) 'data')
    )
    if (-not (Test-Path -LiteralPath $OutDir)) {
        New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    }
    $txtPath = Join-Path $OutDir 'duplicates-plan.txt'
    $csvPath = Join-Path $OutDir 'duplicates-plan.csv'
    $jsonPath = Join-Path $OutDir 'duplicates-plan.json'
    $scanPath = Join-Path $OutDir 'duplicates-scan.json'

    $lines = @(
        'Duplicate finder plan (DRY-RUN -- nothing moved or deleted)',
        "Roots: $(@(Get-WTOpt $Scan 'roots' @()) -join ', ')",
        'Contains file names: review before sharing.',
        (("Scanned {0} file(s); floor {1} MB; verified groups: {2}; " +
            "extra copies: {3}; reclaimable by quarantine: {4} GB") -f `
            (Get-WTOpt $Scan 'scanned_files' 0),
            (Get-WTOpt $Scan 'min_size_mb' 1),
            @($PlanResult.groups).Count, $PlanResult.count,
            $PlanResult.reclaimable_gb),
        'Duplicates are verified by size + SHA256. Keep-one choice',
        'and reasoning are shown per group; disagree before applying.',
        ''
    )
    foreach ($stat in @(Get-WTOpt $Scan 'root_stats' @())) {
        $lines += (("Root {0}: {1} unique file(s) seen, {2} " +
            "candidate(s), {3} managed skip(s), {4} overlap " +
            "file(s) already seen via an earlier root") -f $stat.root,
            $stat.scanned_files, $stat.candidate_files,
            $stat.skipped_managed,
            (Get-WTOpt $stat 'overlap_files' 0))
    }
    $skippedFolders = @(Get-WTOpt $Scan 'skipped' @())
    if ($skippedFolders.Count -gt 0) {
        $lines += "Skipped (managed/quarantine, not scanned): $($skippedFolders.Count)"
        foreach ($skip in @($skippedFolders |
                Select-Object -First 50)) {
            $lines += "  $($skip.path): $($skip.reason)"
        }
    }
    $lines += ''
    foreach ($group in @($PlanResult.groups)) {
        # Defensive: never export a keep-only group.
        if (@($group.extras).Count -lt 1) { continue }
        $lines += ("{0} MB x{1} (reclaim {2} MB)" -f $group.size_mb,
            $group.copies, $group.reclaimable_mb)
        $lines += "  KEEP       $($group.keep) [$($group.keep_reason)]"
        foreach ($extra in @($group.extras)) {
            $lines += "  QUARANTINE $extra"
        }
    }
    $scanErrors = @(Get-WTOpt $Scan 'errors' @())
    if ($scanErrors.Count -gt 0) {
        $lines += ''
        $lines += "Unreadable/locked (skipped, not planned): $($scanErrors.Count)"
        foreach ($err in $scanErrors) {
            $lines += "  $($err.path): $($err.error)"
        }
    }
    $lines += @(
        '',
        'Apply only after review (journal-first, undoable):',
        '  Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots ''D:\Downloads'' -AllowedDestinationRoots ''D:\WinTune-Quarantine'' -AllowOrganisedSources          # dry-run',
        '  Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots ''D:\Downloads'' -AllowedDestinationRoots ''D:\WinTune-Quarantine'' -AllowOrganisedSources -Apply   # journal + move',
        'Undo afterwards with the journal path it prints.',
        'Quarantined copies are moved, not deleted. Delete them',
        'yourself later only when nothing missed them.'
    )
    Set-Content -LiteralPath $txtPath -Value $lines -Encoding UTF8

    $rows = @()
    foreach ($group in @($PlanResult.groups)) {
        if (@($group.extras).Count -lt 1) { continue }
        $rows += [pscustomobject][ordered]@{
            decision = 'keep'; path = $group.keep
            size_mb = $group.size_mb; hash = $group.hash
            reason = $group.keep_reason }
        foreach ($extra in @($group.extras)) {
            $rows += [pscustomobject][ordered]@{
                decision = 'quarantine'; path = $extra
                size_mb = $group.size_mb; hash = $group.hash
                reason = 'verified duplicate of kept copy' }
        }
    }
    if ($rows.Count -gt 0) {
        $rows | Export-Csv -LiteralPath $csvPath `
            -NoTypeInformation -Encoding UTF8
    } else {
        Set-Content -LiteralPath $csvPath `
            -Value 'decision,path,size_mb,hash,reason' -Encoding UTF8
    }
    $PlanResult | ConvertTo-Json -Depth 8 |
        Set-Content -LiteralPath $jsonPath -Encoding UTF8
    $Scan | ConvertTo-Json -Depth 8 |
        Set-Content -LiteralPath $scanPath -Encoding UTF8
    return [ordered]@{
        txt = $txtPath; csv = $csvPath
        json = $jsonPath; scan_json = $scanPath
    }
}
