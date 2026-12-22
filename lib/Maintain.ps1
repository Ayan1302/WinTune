# WinTune: maintenance with dry-run default (Phase 1 safety).
# PS 5.1 + PS 7 compatible.
#
# IDEAS.md critique #4: `maintain` was the only destructive command
# without a preview -- recursive temp deletion, no size report, no
# record of what was deleted. This version:
#   1. dry-run BY DEFAULT: reports "would delete N files, X GB";
#      deletion requires explicit -Apply;
#   2. allowlist model: only files under explicit temp roots are ever
#      candidates, and protected locations (System32, Program Files,
#      Defender, user known folders, drive/profile roots) are refused
#      even if a target points at them;
#   3. age + size guards (nothing younger than -OlderThanDays, hard
#      caps on file count and total bytes per run);
#   4. journal-first: the deletion list is written to a journal
#      BEFORE the first delete and updated as files land. Temp
#      deletion is honestly irreversible -- the journal is an audit
#      record (what/when/how big), not a fake undo promise;
#   5. locked/in-use files are skipped and reported, never forced.
# Requires lib/Journal.ps1 for -Apply (refuses unjournalled deletion).

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'ApplyGate.ps1')
}
if (-not (Get-Command Write-WTJournal -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Journal.ps1')
}

$script:WTMaintainProtectedRoots = @(
    'c:\windows\system32', 'c:\windows\syswow64', 'c:\windows\winsxs',
    'c:\windows\servicing', 'c:\windows\installer',
    'c:\program files', 'c:\program files (x86)',
    'c:\programdata\microsoft\windows defender',
    'c:\programdata\microsoft\windows\windows update'
)
$script:WTMaintainProtectedSegments = @(
    '\documents\', '\desktop\', '\pictures\', '\music\', '\videos\',
    '\downloads\', '\onedrive\', '\.git\', '\.ssh\'
)
# Drive-agnostic: the same system folders on D:/E:/... are just as
# protected as on C:. (Windows\Temp stays deletable -- it is a
# default maintenance target -- but System32 etc. never are.)
$script:WTMaintainProtectedPattern =
    '^[a-z]:\\(windows\\(system32|syswow64|winsxs|servicing|installer|systemapps)|program files( \(x86\))?|programdata\\microsoft\\(windows defender|windows\\windows update))(\\|$)'

function ConvertTo-WTMaintainNormalPath {
    # Pure string normalisation for comparisons (no filesystem
    # access, so planning is testable anywhere). '.' segments are
    # dropped and '..' resolved lexically (never above the drive
    # root), so 'C:\Temp\..\Windows\System32\x' canonicalises to
    # the protected path it really is instead of sneaking past the
    # prefix checks as an allowed temp file.
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Path)
    $normal = $Path.Trim().Replace('/', '\').ToLowerInvariant()
    $normal = $normal -replace '\\{2,}', '\'
    $prefix = ''
    $rest = $normal
    if ($normal -match '^([a-z]:)(\\.*)?$') {
        $prefix = $Matches[1] + '\'
        $rest = if ($Matches[2]) { $Matches[2].TrimStart('\') } else { '' }
    } elseif ($normal.StartsWith('\')) {
        $prefix = '\'
        $rest = $normal.TrimStart('\')
    }
    $parts = New-Object System.Collections.ArrayList
    foreach ($segment in @($rest -split '\\')) {
        if (-not $segment -or $segment -eq '.') { continue }
        if ($segment -eq '..') {
            if ($parts.Count -gt 0 -and
                    $parts[$parts.Count - 1] -ne '..') {
                $parts.RemoveAt($parts.Count - 1)
            } elseif (-not $prefix) {
                [void]$parts.Add('..')
            }
            continue
        }
        [void]$parts.Add($segment)
    }
    $joined = ($parts -join '\')
    if ($prefix) {
        if ($joined) { return ($prefix + $joined) }
        return $prefix
    }
    return $joined
}

function Test-WTMaintainPathUnder {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Root
    )
    $normalPath = ConvertTo-WTMaintainNormalPath $Path
    $normalRoot = ConvertTo-WTMaintainNormalPath $Root
    if ($normalPath -eq $normalRoot) { return $true }
    return $normalPath.StartsWith($normalRoot + '\')
}

function Test-WTMaintainProtectedPath {
    <#
    .SYNOPSIS Pure: may maintenance ever delete this path?
    .DESCRIPTION
      With -AllowedRoots, anything not under an allowed temp root is
      protected (allowlist). The denylist (system locations, user
      known folders, roots) applies regardless -- a target pointing
      at C:\Windows\System32 does not make it deletable.
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyString()][string]$Path,
        [string[]]$AllowedRoots = @()
    )
    $normal = ConvertTo-WTMaintainNormalPath $Path
    if (-not $normal) { return $true }
    if ($normal -match '^[a-z]:\\?$') { return $true }       # drive root
    if ($normal -match '^[a-z]:\\users\\[^\\]+$') { return $true }
    if ($normal -match '^[a-z]:\\windows$') { return $true }
    foreach ($root in $script:WTMaintainProtectedRoots) {
        if (Test-WTMaintainPathUnder $normal $root) { return $true }
    }
    if ($normal -match $script:WTMaintainProtectedPattern) {
        return $true
    }
    if ($normal -match '^[a-z]:\\windows$') { return $true }
    foreach ($segment in $script:WTMaintainProtectedSegments) {
        if (($normal + '\').Contains($segment)) { return $true }
    }
    if ($AllowedRoots.Count) {
        foreach ($root in $AllowedRoots) {
            if (Test-WTMaintainPathUnder $normal $root) { return $false }
        }
        return $true
    }
    return $false
}

function Format-WTByteSize {
    param([Parameter(Mandatory)][double]$Bytes)
    if ($Bytes -lt 1024) { return ('{0:N0} B' -f $Bytes) }
    if ($Bytes -lt 1048576) { return ('{0:N1} KB' -f ($Bytes / 1024)) }
    if ($Bytes -lt 1073741824) { return ('{0:N1} MB' -f ($Bytes / 1048576)) }
    return ('{0:N2} GB' -f ($Bytes / 1073741824))
}

function Get-WTMaintainDefaultTarget {
    # Known temp roots only, deduped. Candidates are injectable for
    # tests; by default they come from the environment.
    param([string[]]$CandidateRoots = @())
    if (-not $CandidateRoots.Count) {
        $candidates = @($env:TEMP, $env:TMP)
        if ($env:LOCALAPPDATA) {
            $candidates += (Join-Path $env:LOCALAPPDATA 'Temp')
        }
        if ($env:SystemRoot) {
            $candidates += (Join-Path $env:SystemRoot 'Temp')
        }
        $CandidateRoots = @($candidates | Where-Object { $_ })
    }
    $seen = @{}
    $targets = @()
    foreach ($candidate in $CandidateRoots) {
        $normal = ConvertTo-WTMaintainNormalPath $candidate
        if ($seen.ContainsKey($normal)) { continue }
        $seen[$normal] = $true
        if (Test-WTMaintainProtectedPath $candidate) { continue }
        $targets += $candidate
    }
    $targets
}

function Get-WTMaintainFileProp {
    param($Object, [Parameter(Mandatory)][string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    if ($Object -is [System.Collections.IDictionary]) {
        if ($Object.Contains($Name)) { return $Object[$Name] }
        return $Default
    }
    $prop = $Object.PSObject.Properties[$Name]
    if ($prop) { return $prop.Value }
    return $Default
}

function New-WTMaintenancePlan {
    <#
    .SYNOPSIS Pure planning over file-info objects.
    .DESCRIPTION
      -Files: objects with FullName, Length, LastWriteTime (and
      optionally Attributes). Classifies each file delete /
      skip-protected / skip-reparse / skip-young / skip-small and
      totals the deletion set. Guards (-MaxFiles/-MaxDeleteBytes)
      are evaluated here so dry-run and apply see the same verdict.
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()]$Files,
        [Parameter(Mandatory)][string[]]$Targets,
        [int]$OlderThanDays = 7,
        [int64]$MinSizeBytes = 0,
        [int]$MaxFiles = 50000,
        [int64]$MaxDeleteBytes = 21474836480,
        [datetime]$Now = (Get-Date)
    )
    if ($OlderThanDays -lt 1 -or $OlderThanDays -gt 365) {
        throw "OlderThanDays must be 1..365 (got $OlderThanDays); refusing same-day temp deletion"
    }
    if ($MinSizeBytes -lt 0) { throw 'MinSizeBytes must be >= 0' }
    $cutoff = $Now.AddDays(-$OlderThanDays)
    $items = @()
    [int64]$deleteBytes = 0
    $deleteCount = 0
    $seenFiles = @{}
    foreach ($file in @($Files)) {
        $fullName = "$(Get-WTMaintainFileProp $file 'FullName' '')"
        # Overlapping targets can enumerate one file twice; plan it once.
        $fileKey = $fullName.ToLowerInvariant()
        if ($fullName -and $seenFiles.ContainsKey($fileKey)) { continue }
        $seenFiles[$fileKey] = $true
        [int64]$length = 0
        $rawLength = Get-WTMaintainFileProp $file 'Length' 0
        if ($null -ne $rawLength) { $length = [int64]$rawLength }
        $lastWrite = Get-WTMaintainFileProp $file 'LastWriteTime' $null
        $attributes = "$(Get-WTMaintainFileProp $file 'Attributes' '')"
        $action = 'delete'
        if (-not $fullName -or
            (Test-WTMaintainProtectedPath $fullName -AllowedRoots $Targets)) {
            $action = 'skip-protected'
        } elseif ($attributes -match 'ReparsePoint') {
            # Never follow/delete through junctions or symlinks.
            $action = 'skip-reparse'
        } elseif ($null -eq $lastWrite -or $lastWrite -ge $cutoff) {
            $action = 'skip-young'
        } elseif ($length -lt $MinSizeBytes) {
            $action = 'skip-small'
        }
        if ($action -eq 'delete') {
            $deleteBytes += $length
            $deleteCount++
        }
        $items += [pscustomobject]@{
            FullName = $fullName; Length = $length
            LastWriteTime = $lastWrite; Action = $action
        }
    }
    $guardProblems = @()
    if ($deleteCount -gt $MaxFiles) {
        $guardProblems += "plan deletes $deleteCount files, over -MaxFiles $MaxFiles"
    }
    if ($deleteBytes -gt $MaxDeleteBytes) {
        $guardProblems += ("plan deletes $(Format-WTByteSize $deleteBytes), " +
            "over -MaxDeleteBytes $(Format-WTByteSize $MaxDeleteBytes)")
    }
    [pscustomobject]@{
        Targets        = $Targets
        OlderThanDays  = $OlderThanDays
        Cutoff         = $cutoff
        Items          = $items
        DeleteItems    = @($items | Where-Object Action -eq 'delete')
        DeleteCount    = $deleteCount
        DeleteBytes    = $deleteBytes
        DeleteBytesText = Format-WTByteSize $deleteBytes
        Skipped        = @($items | Where-Object Action -ne 'delete')
        GuardProblems  = $guardProblems
        WithinGuards   = ($guardProblems.Count -eq 0)
    }
}

function Get-WTMaintenancePlan {
    # Live enumeration feeding the pure planner.
    param(
        [string[]]$Targets = @(),
        [int]$OlderThanDays = 7,
        [int64]$MinSizeBytes = 0,
        [int]$MaxFiles = 50000,
        [int64]$MaxDeleteBytes = 21474836480
    )
    if (-not $Targets.Count) { $Targets = @(Get-WTMaintainDefaultTarget) }
    $files = @()
    foreach ($target in $Targets) {
        if (-not (Test-Path -LiteralPath $target `
                -PathType Container)) { continue }
        $targetItem = Get-Item -LiteralPath $target -Force `
            -ErrorAction SilentlyContinue
        if (-not $targetItem -or ($targetItem.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)) {
            continue
        }
        # Manual walk: Get-ChildItem -Recurse descends into
        # junctions/symlinked folders, which could escape the temp
        # root into Documents or a system folder. Reparse points
        # are never descended into and never listed for deletion.
        $stack = New-Object System.Collections.ArrayList
        [void]$stack.Add($target)
        while ($stack.Count -gt 0) {
            $current = [string]$stack[$stack.Count - 1]
            $stack.RemoveAt($stack.Count - 1)
            foreach ($item in @(Get-ChildItem -LiteralPath $current `
                    -Force -ErrorAction SilentlyContinue)) {
                if ($item.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint) {
                    continue
                }
                if ($item.PSIsContainer) {
                    [void]$stack.Add($item.FullName)
                } else {
                    $files += [pscustomobject]@{
                        FullName = $item.FullName
                        Length = $item.Length
                        LastWriteTime = $item.LastWriteTime
                        Attributes = "$($item.Attributes)"
                    }
                }
            }
        }
    }
    New-WTMaintenancePlan -Files $files -Targets $Targets `
        -OlderThanDays $OlderThanDays -MinSizeBytes $MinSizeBytes `
        -MaxFiles $MaxFiles -MaxDeleteBytes $MaxDeleteBytes
}

function Invoke-WTMaintenance {
    <#
    .SYNOPSIS Temp cleanup, dry-run by default, journalled on apply.
    .DESCRIPTION
      Without -Apply: prints and returns the plan ("would delete N
      files, X") and deletes nothing. With -Apply: gate-checks config
      (if supplied), refuses plans over the guards, writes the
      deletion journal BEFORE deleting, re-checks protection per file
      immediately before deletion, skips locked files, and reports
      exactly what was freed. -OlderThanDays 0 means "from config
      maintenance.tempOlderThanDays, else 7".
    .EXAMPLE
      Invoke-WTMaintenance
      Invoke-WTMaintenance -OlderThanDays 14 -Apply
    #>
    param(
        [string[]]$Targets = @(),
        [int]$OlderThanDays = 0,
        [int64]$MinSizeBytes = 0,
        [int]$MaxFiles = 50000,
        [int64]$MaxDeleteBytes = 21474836480,
        [string]$JournalPath = '',
        $Config = $null,
        [switch]$Apply
    )
    if ($null -ne $Config) {
        if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
            throw 'Config supplied but lib/ApplyGate.ps1 is not loaded; refusing to run ungated.'
        }
        Assert-WTApplyGate -Config $Config | Out-Null
        if ($OlderThanDays -eq 0) {
            $maintenance = $null
            if ($Config -is [System.Collections.IDictionary]) {
                $maintenance = $Config['maintenance']
            } elseif ($Config.PSObject.Properties['maintenance']) {
                $maintenance = $Config.maintenance
            }
            if ($maintenance) {
                $configured = Get-WTMaintainFileProp $maintenance `
                    'tempOlderThanDays' $null
                if ($null -ne $configured) {
                    $OlderThanDays = [int]$configured
                }
            }
        }
    }
    if ($OlderThanDays -eq 0) { $OlderThanDays = 7 }
    if (-not $Targets.Count) { $Targets = @(Get-WTMaintainDefaultTarget) }

    $plan = Get-WTMaintenancePlan -Targets $Targets `
        -OlderThanDays $OlderThanDays -MinSizeBytes $MinSizeBytes `
        -MaxFiles $MaxFiles -MaxDeleteBytes $MaxDeleteBytes

    if (-not $Apply) {
        Write-Host ("[dry-run] Would delete {0} file(s), {1} (older than {2} day(s), targets: {3}). Re-run with -Apply." -f `
            $plan.DeleteCount, $plan.DeleteBytesText, $OlderThanDays,
            ($Targets -join '; '))
        foreach ($problem in $plan.GuardProblems) {
            Write-Host "[dry-run] GUARD: $problem -- -Apply would refuse."
        }
        return [pscustomobject]@{
            DryRun = $true; Plan = $plan; JournalPath = $null
            Deleted = @(); Failed = @(); BytesFreed = [int64]0
        }
    }
    if (-not $plan.WithinGuards) {
        throw ("Maintenance plan exceeds guards; refusing: " +
            ($plan.GuardProblems -join '; '))
    }
    if (-not (Get-Command Write-WTJournal -ErrorAction SilentlyContinue)) {
        throw 'lib/Journal.ps1 is not loaded; refusing unjournalled deletion.'
    }

    # Journal FIRST: full deletion list on disk before the first
    # delete. Entries are honestly marked irreversible.
    # Built entry-by-entry rather than via New-WTJournal: the journal
    # protected patterns guard *setting* paths, while filesystem paths
    # are guarded by Test-WTMaintainProtectedPath above (a temp file
    # named firewall.log is still just a temp file).
    $now = (Get-Date).ToString('o')
    $journal = [ordered]@{
        schema = 1
        id = [guid]::NewGuid().ToString('N').Substring(0, 12)
        kind = 'maintenance'; status = 'planned'
        created = $now; updated = $now
        entries = @($plan.DeleteItems | ForEach-Object {
            $lastWriteText = "$($_.LastWriteTime)"
            if ($_.LastWriteTime -is [datetime]) {
                $lastWriteText = $_.LastWriteTime.ToString('o')
            }
            $entry = New-WTJournalEntry -Path $_.FullName `
                -Before ([ordered]@{
                    size = $_.Length; lastWriteTime = $lastWriteText }) `
                -After $null -BeforeExists $true -AfterExists $false `
                -Kind 'delete-irreversible'
            $entry.undo.value = $null
            $entry.undo.exists = $false
            $entry['note'] = 'temp file deletion is irreversible; audit record only'
            $entry
        })
    }
    if (-not $JournalPath) {
        $JournalPath = New-WTJournalFilePath -Kind 'maintenance'
    }
    $journal.status = 'applying'
    Write-WTJournal $journal $JournalPath | Out-Null

    $deleted = @(); $failed = @(); [int64]$bytesFreed = 0
    $entries = @($journal.entries)
    for ($i = 0; $i -lt $entries.Count; $i++) {
        $entry = $entries[$i]
        $item = $plan.DeleteItems[$i]
        # Re-check protection immediately before deletion: the plan
        # may be stale, and this is the last line of defence.
        if (Test-WTMaintainProtectedPath $entry.path -AllowedRoots $Targets) {
            Set-WTJournalEntryState $journal $i 'failed' `
                'protected at delete time' | Out-Null
            $failed += $entry.path
            Write-WTJournal $journal $JournalPath | Out-Null
            continue
        }
        try {
            # Identity re-check immediately before deletion: the
            # file must still be the same plain, old-enough file
            # the plan measured -- not swapped for a folder,
            # junction, or a fresh file with the same name.
            $nowItem = Get-Item -LiteralPath $entry.path -Force `
                -ErrorAction Stop
            if ($nowItem.PSIsContainer -or
                    ($nowItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw 'no longer a plain file at delete time'
            }
            if ([long]$nowItem.Length -ne [long]$item.Length -or
                    $nowItem.LastWriteTime -ne $item.LastWriteTime) {
                throw 'changed since the plan was made; skipped'
            }
            if ($nowItem.LastWriteTime -ge $plan.Cutoff) {
                throw 'no longer older than the cutoff; skipped'
            }
            Remove-Item -LiteralPath $entry.path -Force -ErrorAction Stop
            if (Test-Path -LiteralPath $entry.path) {
                throw 'file still present after Remove-Item'
            }
            Set-WTJournalEntryState $journal $i 'landed' | Out-Null
            Set-WTJournalEntryState $journal $i 'verified' | Out-Null
            $deleted += $entry.path
            $bytesFreed += [int64]$item.Length
        } catch {
            # Locked/in-use temp files are normal: skip, report, move on.
            Set-WTJournalEntryState $journal $i 'failed' `
                $_.Exception.Message | Out-Null
            $failed += $entry.path
        }
        Write-WTJournal $journal $JournalPath | Out-Null
    }
    $journal.status = 'applied'
    Write-WTJournal $journal $JournalPath | Out-Null
    Write-Host ("Deleted {0} file(s), freed {1}; {2} skipped/failed. Journal: {3}" -f `
        $deleted.Count, (Format-WTByteSize $bytesFreed), $failed.Count,
        $JournalPath)
    [pscustomobject]@{
        DryRun = $false; Plan = $plan; JournalPath = $JournalPath
        Deleted = $deleted; Failed = $failed; BytesFreed = $bytesFreed
    }
}
