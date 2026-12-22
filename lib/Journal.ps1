# WinTune: journal-first apply primitives (Phase 1 safety).
# Windows mirror of wintune_next/journal.py -- same journal schema v1,
# same lifecycle, same guarantees. PS 5.1 + PS 7 compatible.
#
# The contract every mutating path goes through (IDEAS.md critique
# #1/#3: backup was written AFTER changes; undo never verified):
#   1. measure first  -- prior state read before anything changes
#   2. journal first  -- intent + prior state + undo action written to
#                        disk (temp file + move) BEFORE first mutation,
#                        re-persisted after every entry lands
#   3. verified apply -- post-state read back per entry; mismatch
#                        rolls landed entries back in reverse
#   4. verified undo  -- before-state restored and proven, or it throws
#   5. crash recovery -- a journal left 'applying'/'undoing' is found by
#                        Find-WTIncompleteJournal and rolled back by
#                        Invoke-WTJournalRecovery; corrupt journals are
#                        reported, never guessed at
#   6. dry-run default -- nothing mutates without explicit -Apply
#   7. protected paths (Defender/firewall/Update/services/placebos)
#      are refused before state is even read
#
# Caller supplies the Windows mapping:
#   -Getter { param($Path) ... }  returns @{ Exists = $true; Value = $v }
#                                 (a bare value means Exists; $null
#                                 means missing -- use the hashtable
#                                 form if a real value can be $null)
#                                 (return arrays via the hashtable
#                                 form or `return ,@(...)`: bare array
#                                 output unrolls in PowerShell)
#   -Setter { param($Path, $Value, $Exists) ... }
#                                 must throw on failure; $Exists=$false
#                                 means delete/remove the value.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTPath -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'ApplyGate.ps1')
}

$script:WTJournalProtectedPatterns = @(
    '*defender*', '*firewall*', '*windowsupdate*', '*windows update*',
    '*wuauserv*', '*services.*.startmode*', '*services.*.disabled*',
    '*telemetry.disable*', '*nagle*', '*networkthrottlingindex*'
)
$script:WTJournalTerminalStatuses = @('applied', 'rolled-back', 'undone')
$script:WTJournalIncompleteStatuses = @(
    'planned', 'applying', 'undoing', 'undo-failed')
$script:WTJournalEntryTransitions = @{
    'pending'           = @('landed', 'skipped-noop', 'refused-protected', 'failed')
    'landed'            = @('verified', 'failed', 'undone')
    'verified'          = @('undone', 'failed')
    'skipped-noop'      = @()
    'refused-protected' = @()
    'failed'            = @('undone')
    'undone'            = @()
}

function Test-WTJournalProtectedPath {
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Path)
    foreach ($pattern in $script:WTJournalProtectedPatterns) {
        if ($Path.ToLowerInvariant() -like $pattern) { return $true }
    }
    return $false
}

function Get-WTJournalProp {
    # Read a property from a hashtable/ordered dict or PSCustomObject.
    param($Object, [Parameter(Mandatory)][string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    if ($Object -is [System.Collections.IDictionary]) {
        if ($Object.Contains($Name)) { return $Object[$Name] }
        # JSON round-trips and hand-written changes vary in casing.
        foreach ($key in $Object.Keys) {
            if ("$key" -ieq $Name) { return $Object[$key] }
        }
        return $Default
    }
    $prop = $Object.PSObject.Properties[$Name]
    if ($prop) { return $prop.Value }
    return $Default
}

function Set-WTJournalProp {
    param($Object, [Parameter(Mandatory)][string]$Name, $Value)
    if ($Object -is [System.Collections.IDictionary]) {
        $Object[$Name] = $Value
    } elseif ($Object.PSObject.Properties[$Name]) {
        $Object.$Name = $Value
    } else {
        $Object | Add-Member -NotePropertyName $Name -NotePropertyValue $Value
    }
}

function Test-WTJournalValueEqual {
    # Conservative equality for verification: bools only equal bools
    # ('True' -eq $true is $true in PowerShell -- not good enough for
    # proof), numbers compare numerically, complex values by JSON.
    param($A, $B)
    if ($null -eq $A -and $null -eq $B) { return $true }
    if ($null -eq $A -or $null -eq $B) { return $false }
    $aBool = $A -is [bool]; $bBool = $B -is [bool]
    if ($aBool -xor $bBool) { return $false }
    if ($aBool) { return ($A -eq $B) }
    $numeric = @([byte], [int16], [int], [int64], [uint16], [uint32],
                 [uint64], [single], [double], [decimal])
    if (($numeric -contains $A.GetType()) -and
        ($numeric -contains $B.GetType())) {
        return ([double]$A -eq [double]$B)
    }
    if ($A -is [string] -and $B -is [string]) { return ($A -eq $B) }
    $jsonA = $A | ConvertTo-Json -Depth 6 -Compress
    $jsonB = $B | ConvertTo-Json -Depth 6 -Compress
    return ($jsonA -eq $jsonB)
}

function ConvertTo-WTJournalState {
    # Normalise a getter result to @{ Exists; Value }.
    param($Result)
    if ($null -eq $Result) {
        return [pscustomobject]@{ Exists = $false; Value = $null }
    }
    $exists = Get-WTJournalProp $Result 'Exists' $null
    if ($null -ne $exists) {
        return [pscustomobject]@{
            Exists = [bool]$exists
            Value  = Get-WTJournalProp $Result 'Value' $null
        }
    }
    [pscustomobject]@{ Exists = $true; Value = $Result }
}

function New-WTJournalEntry {
    # Pure: one entry recording intent + prior state + undo action.
    param(
        [Parameter(Mandatory)][string]$Path,
        $Before = $null,
        $After = $null,
        [bool]$BeforeExists = $true,
        [bool]$AfterExists = $true,
        [string]$Kind = ''
    )
    if (-not $Kind) {
        if (-not $BeforeExists) { $Kind = 'create' }
        elseif (-not $AfterExists) { $Kind = 'delete' }
        else { $Kind = 'update' }
    }
    [ordered]@{
        path          = $Path
        kind          = $Kind
        before        = $(if ($BeforeExists) { $Before } else { $null })
        before_exists = $BeforeExists
        after         = $(if ($AfterExists) { $After } else { $null })
        after_exists  = $AfterExists
        undo          = [ordered]@{
            path   = $Path
            value  = $(if ($BeforeExists) { $Before } else { $null })
            exists = $BeforeExists
        }
        state         = 'pending'
        landed        = $false
        verified      = $false
        error         = $null
    }
}

function Get-WTJournalChangeProblem {
    # Pure validation of a change list; returns problem strings.
    # Changes: objects/hashtables with Path + After (+ AfterExists).
    param([Parameter(Mandatory)][AllowEmptyCollection()]$Changes)
    $problems = New-Object System.Collections.ArrayList
    $seen = @{}
    $index = 0
    foreach ($change in @($Changes)) {
        $path = Get-WTJournalProp $change 'Path' $null
        if (-not $path) {
            [void]$problems.Add("change[$index]: missing 'Path'")
        } else {
            if (Test-WTJournalProtectedPath "$path") {
                [void]$problems.Add(
                    "$path`: protected by WinTune safety rules; refused")
            }
            if ($seen.ContainsKey("$path")) {
                [void]$problems.Add(
                    "$path`: duplicate change path; undo order ambiguous")
            }
            $seen["$path"] = $true
        }
        $index++
    }
    @($problems)
}

function New-WTJournal {
    # Pure: build a journal from intended changes. Throws on protected
    # or duplicate paths -- an invalid journal must never reach disk
    # looking authoritative. Prior state is refreshed from the live
    # getter by Invoke-WTJournalApply before writing.
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()]$Changes,
        [string]$Kind = 'apply'
    )
    $problems = @(Get-WTJournalChangeProblem $Changes)
    if ($problems.Count) { throw ($problems -join '; ') }
    $entries = @()
    foreach ($change in @($Changes)) {
        $afterExists = Get-WTJournalProp $change 'AfterExists' $true
        $beforeExists = Get-WTJournalProp $change 'BeforeExists' $true
        $entries += New-WTJournalEntry `
            -Path "$(Get-WTJournalProp $change 'Path')" `
            -Before (Get-WTJournalProp $change 'Before' $null) `
            -After (Get-WTJournalProp $change 'After' $null) `
            -BeforeExists ([bool]$beforeExists) `
            -AfterExists ([bool]$afterExists) `
            -Kind "$(Get-WTJournalProp $change 'Kind' '')"
    }
    $now = (Get-Date).ToString('o')
    [ordered]@{
        schema  = 1
        id      = [guid]::NewGuid().ToString('N').Substring(0, 12)
        kind    = $Kind
        status  = 'planned'
        created = $now
        updated = $now
        entries = $entries
    }
}

function Set-WTJournalEntryState {
    param(
        [Parameter(Mandatory)]$Journal,
        [Parameter(Mandatory)][int]$Index,
        [Parameter(Mandatory)][string]$State,
        [string]$ErrorMessage = ''
    )
    $entries = @(Get-WTJournalProp $Journal 'entries' @())
    $entry = $entries[$Index]
    $current = "$(Get-WTJournalProp $entry 'state' 'pending')"
    $allowed = @($script:WTJournalEntryTransitions[$current])
    if ($State -ne $current -and $allowed -notcontains $State) {
        throw ("entry '{0}': illegal transition {1} -> {2}" -f `
            (Get-WTJournalProp $entry 'path'), $current, $State)
    }
    Set-WTJournalProp $entry 'state' $State
    Set-WTJournalProp $entry 'landed' ($State -in @('landed', 'verified'))
    Set-WTJournalProp $entry 'verified' ($State -eq 'verified')
    if ($ErrorMessage) { Set-WTJournalProp $entry 'error' $ErrorMessage }
    Set-WTJournalProp $Journal 'updated' (Get-Date).ToString('o')
    $entry
}

function Get-WTJournalIncompleteEntry {
    param([Parameter(Mandatory)]$Journal)
    @(@(Get-WTJournalProp $Journal 'entries' @()) | Where-Object {
        $state = "$(Get-WTJournalProp $_ 'state' 'pending')"
        ($state -in @('landed', 'verified')) -or
        ((Get-WTJournalProp $_ 'landed' $false) -and $state -ne 'undone')
    })
}

function Test-WTJournalIncomplete {
    param([Parameter(Mandatory)]$Journal)
    $status = "$(Get-WTJournalProp $Journal 'status' '')"
    if ($script:WTJournalIncompleteStatuses -contains $status) {
        return $true
    }
    if ($status -in @('rolled-back', 'undone')) {
        # Claimed rollback/undo with landed entries means the rollback
        # itself died; that still needs recovery.
        return (@(Get-WTJournalIncompleteEntry $Journal).Count -gt 0)
    }
    return $false
}

function Get-WTJournalSummary {
    param([Parameter(Mandatory)]$Journal)
    $byState = @{}
    foreach ($entry in @(Get-WTJournalProp $Journal 'entries' @())) {
        $state = "$(Get-WTJournalProp $entry 'state' 'pending')"
        if (-not $byState.ContainsKey($state)) { $byState[$state] = 0 }
        $byState[$state]++
    }
    [pscustomobject]@{
        Id         = Get-WTJournalProp $Journal 'id'
        Kind       = Get-WTJournalProp $Journal 'kind'
        Status     = Get-WTJournalProp $Journal 'status'
        Entries    = @(Get-WTJournalProp $Journal 'entries' @()).Count
        ByState    = $byState
        Incomplete = Test-WTJournalIncomplete $Journal
    }
}

function Get-WTJournalDefaultDirectory {
    if (Get-Command Get-WTPath -ErrorAction SilentlyContinue) {
        return (Join-Path (Get-WTPath 'backups') 'journal')
    }
    # Standalone (no WinTune host): <repo>\backups\journal
    $root = Split-Path $PSScriptRoot -Parent
    Join-Path (Join-Path $root 'backups') 'journal'
}

function New-WTJournalFilePath {
    # Millisecond + random suffix: two applies in the same second (or
    # millisecond) must never overwrite each other's undo record.
    param(
        [string]$Directory = '',
        [string]$Kind = 'apply'
    )
    if (-not $Directory) { $Directory = Get-WTJournalDefaultDirectory }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $suffix = [guid]::NewGuid().ToString('N').Substring(0, 8)
    Join-Path $Directory "journal-$Kind-$stamp-$suffix.json"
}

function Write-WTJournal {
    # Atomic persist: write a temp file in the same directory, then
    # move over the journal. A crash must not leave a torn journal.
    param(
        [Parameter(Mandatory)]$Journal,
        [Parameter(Mandatory)][string]$Path
    )
    $directory = Split-Path $Path -Parent
    if ($directory -and -not (Test-Path $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
    Set-WTJournalProp $Journal 'updated' (Get-Date).ToString('o')
    $tmp = "$Path.tmp-$([guid]::NewGuid().ToString('N'))"
    try {
        $Journal | ConvertTo-Json -Depth 8 |
            Set-Content -LiteralPath $tmp -Encoding UTF8 -ErrorAction Stop
        Move-Item -LiteralPath $tmp -Destination $Path -Force `
            -ErrorAction Stop
    } catch {
        if (Test-Path -LiteralPath $tmp) {
            Remove-Item -LiteralPath $tmp -Force `
                -ErrorAction SilentlyContinue
        }
        throw
    }
    $Path
}

function Read-WTJournal {
    # Load + validate + normalise (including legacy Declarative.ps1
    # journals: path/kind/before/after/landed only). Throws on corrupt
    # data -- recovery must never guess.
    param([Parameter(Mandatory)][string]$Path)
    try {
        $journal = Get-Content -LiteralPath $Path -Raw `
            -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    } catch {
        throw "Unreadable journal '$Path': $($_.Exception.Message)"
    }
    if (-not $journal -or $null -eq $journal.PSObject.Properties['entries']) {
        throw "Corrupt journal '$Path': no entries list"
    }
    $known = $script:WTJournalTerminalStatuses +
        $script:WTJournalIncompleteStatuses
    if ($known -notcontains "$($journal.status)") {
        throw "Corrupt journal '$Path': unknown status '$($journal.status)'"
    }
    $entries = @($journal.entries | Where-Object { $null -ne $_ })
    foreach ($entry in $entries) {
        if (-not (Get-WTJournalProp $entry 'path' $null)) {
            throw "Corrupt journal '$Path': an entry has no path"
        }
        if ($null -eq $entry.PSObject.Properties['before_exists']) {
            Set-WTJournalProp $entry 'before_exists' `
                ("$(Get-WTJournalProp $entry 'kind' '')" -ne 'create')
        }
        if ($null -eq $entry.PSObject.Properties['after_exists']) {
            Set-WTJournalProp $entry 'after_exists' $true
        }
        if ($null -eq $entry.PSObject.Properties['undo']) {
            Set-WTJournalProp $entry 'undo' ([pscustomobject]@{
                path   = Get-WTJournalProp $entry 'path'
                value  = Get-WTJournalProp $entry 'before' $null
                exists = [bool](Get-WTJournalProp $entry 'before_exists' $true)
            })
        }
        if ($null -eq $entry.PSObject.Properties['state']) {
            $legacyState = 'pending'
            if (Get-WTJournalProp $entry 'landed' $false) {
                $legacyState = 'landed'
            }
            Set-WTJournalProp $entry 'state' $legacyState
        }
        if ($null -eq $entry.PSObject.Properties['verified']) {
            Set-WTJournalProp $entry 'verified' $false
        }
        if ($null -eq $entry.PSObject.Properties['error']) {
            Set-WTJournalProp $entry 'error' $null
        }
    }
    $journal.entries = $entries
    $journal
}

function Test-WTJournalStateMatch {
    param(
        [Parameter(Mandatory)][scriptblock]$Getter,
        [Parameter(Mandatory)][string]$Path,
        $Value,
        [bool]$Exists
    )
    $live = ConvertTo-WTJournalState (& $Getter $Path)
    if ($live.Exists -ne $Exists) { return $false }
    if (-not $Exists) { return $true }
    Test-WTJournalValueEqual $live.Value $Value
}

function Invoke-WTJournalRollback {
    # Shared by apply-failure, undo and crash recovery. Restores
    # before-state in reverse order; returns verification problems.
    # -IncludePending (recovery): a crash *during* a setter leaves the
    # entry pending although the mutation may have landed, so pending
    # entries whose live state differs from before are restored too.
    param(
        [Parameter(Mandatory)]$Journal,
        [string]$JournalPath = '',
        [Parameter(Mandatory)][scriptblock]$Setter,
        [Parameter(Mandatory)][scriptblock]$Getter,
        [switch]$IncludePending
    )
    $problems = New-Object System.Collections.ArrayList
    $entries = @(Get-WTJournalProp $Journal 'entries' @())
    for ($i = $entries.Count - 1; $i -ge 0; $i--) {
        $entry = $entries[$i]
        $path = "$(Get-WTJournalProp $entry 'path')"
        $state = "$(Get-WTJournalProp $entry 'state' 'pending')"
        $before = Get-WTJournalProp $entry 'before' $null
        $beforeExists = [bool](Get-WTJournalProp $entry 'before_exists' $true)
        if ($state -eq 'pending' -and $IncludePending) {
            if (Test-WTJournalStateMatch $Getter $path $before $beforeExists) {
                continue
            }
        } elseif ($state -notin @('landed', 'verified', 'failed')) {
            continue
        }
        # Already restored (setter raised before landing, or an
        # earlier recovery got this far): do not call the setter again.
        if (-not (Test-WTJournalStateMatch $Getter $path $before $beforeExists)) {
            $undo = Get-WTJournalProp $entry 'undo' $null
            try {
                & $Setter $path (Get-WTJournalProp $undo 'value' $before) `
                    ([bool](Get-WTJournalProp $undo 'exists' $beforeExists))
            } catch {
                # A setter can land the value and then throw; only a
                # state mismatch is a real rollback failure.
                if (-not (Test-WTJournalStateMatch $Getter $path $before `
                        $beforeExists)) {
                    [void]$problems.Add(
                        "$path`: rollback failed ($($_.Exception.Message))")
                    continue
                }
            }
        }
        if (Test-WTJournalStateMatch $Getter $path $before $beforeExists) {
            Set-WTJournalProp $entry 'state' 'undone'
            Set-WTJournalProp $entry 'landed' $false
            Set-WTJournalProp $entry 'verified' $false
        } else {
            [void]$problems.Add(
                "$path`: rollback did not restore before-state")
        }
        if ($JournalPath) { Write-WTJournal $Journal $JournalPath | Out-Null }
    }
    @($problems)
}

function Assert-WTJournalGateIfConfigured {
    param($Config, $Changes)
    if ($null -eq $Config) { return }
    if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
        throw 'Config supplied but lib/ApplyGate.ps1 is not loaded; refusing to apply ungated.'
    }
    Assert-WTApplyGate -Config $Config -Changes $Changes | Out-Null
}

function Invoke-WTJournalApply {
    <#
    .SYNOPSIS Journal-first apply of changes via caller Getter/Setter.
    .DESCRIPTION
      Dry-run by default: returns the exact journal/plan (including
      already-converged noops, which is what makes re-apply
      idempotent) and touches neither state nor disk. With -Apply the
      journal is written BEFORE the first mutation, each landed entry
      is persisted and verified by read-back, and any failure rolls
      landed entries back from the journal before re-throwing.
    .EXAMPLE
      Invoke-WTJournalApply -Changes $changes -Getter $get -Setter $set
      Invoke-WTJournalApply -Changes $changes -Getter $get -Setter $set -Apply
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()]$Changes,
        [Parameter(Mandatory)][scriptblock]$Setter,
        [Parameter(Mandatory)][scriptblock]$Getter,
        [string]$JournalPath = '',
        [string]$Kind = 'apply',
        $Config = $null,
        [switch]$Apply
    )
    Assert-WTJournalGateIfConfigured $Config $Changes
    $journal = New-WTJournal -Changes $Changes -Kind $Kind

    # Measure first: prior state read now, for every entry, before any
    # mutation. Caller-supplied Before values are never trusted.
    $entries = @($journal.entries | Where-Object { $null -ne $_ })
    foreach ($entry in $entries) {
        $live = ConvertTo-WTJournalState (& $Getter $entry.path)
        $entry.before = $(if ($live.Exists) { $live.Value } else { $null })
        $entry.before_exists = $live.Exists
        $entry.undo.value = $entry.before
        $entry.undo.exists = $live.Exists
        if ($entry.kind -ne 'delete') {
            $entry.kind = $(if ($live.Exists) { 'update' } else { 'create' })
        }
        if ($live.Exists -eq $entry.after_exists -and
            (-not $live.Exists -or
             (Test-WTJournalValueEqual $live.Value $entry.after))) {
            $entry.state = 'skipped-noop'
        }
    }
    $journal.entries = $entries

    if (-not $Apply) {
        return [pscustomobject]@{
            DryRun = $true; Journal = $journal; JournalPath = $null
            Summary = Get-WTJournalSummary $journal
        }
    }
    if (-not $JournalPath) { $JournalPath = New-WTJournalFilePath -Kind $Kind }
    $journal.status = 'applying'
    # Journal FIRST. This line is the whole point (IDEAS.md critique #1).
    Write-WTJournal $journal $JournalPath | Out-Null
    try {
        for ($i = 0; $i -lt $entries.Count; $i++) {
            $entry = $entries[$i]
            if ($entry.state -eq 'skipped-noop') { continue }
            try {
                & $Setter $entry.path $entry.after ([bool]$entry.after_exists)
            } catch {
                # May have partially landed: failed puts it in
                # rollback scope.
                Set-WTJournalEntryState $journal $i 'failed' `
                    $_.Exception.Message | Out-Null
                Write-WTJournal $journal $JournalPath | Out-Null
                throw
            }
            Set-WTJournalEntryState $journal $i 'landed' | Out-Null
            Write-WTJournal $journal $JournalPath | Out-Null
            if (-not (Test-WTJournalStateMatch $Getter $entry.path `
                    $entry.after ([bool]$entry.after_exists))) {
                Set-WTJournalEntryState $journal $i 'failed' `
                    'post-apply verification failed' | Out-Null
                Write-WTJournal $journal $JournalPath | Out-Null
                throw "$($entry.path): post-apply state does not match intended value"
            }
            Set-WTJournalEntryState $journal $i 'verified' | Out-Null
            Write-WTJournal $journal $JournalPath | Out-Null
        }
    } catch {
        $problems = @(Invoke-WTJournalRollback -Journal $journal `
            -JournalPath $JournalPath -Setter $Setter -Getter $Getter)
        # Never claim rolled-back unless rollback verified.
        $journal.status = $(if ($problems.Count) { 'undo-failed' }
                            else { 'rolled-back' })
        Write-WTJournal $journal $JournalPath | Out-Null
        if ($problems.Count) {
            throw ("Apply failed and rollback was incomplete: " +
                ($problems -join '; ') +
                " Journal kept at $JournalPath for recovery.")
        }
        throw
    }
    $journal.status = 'applied'
    Write-WTJournal $journal $JournalPath | Out-Null
    [pscustomobject]@{
        DryRun = $false; Journal = $journal; JournalPath = $JournalPath
        Summary = Get-WTJournalSummary $journal
    }
}

function Undo-WTJournal {
    <#
    .SYNOPSIS Restore a journal's before-state, verified.
    .DESCRIPTION
      Dry-run by default (preview only); -Apply executes. Idempotent:
      undoing an already-undone journal verifies and no-ops. Throws if
      the restored state does not match the journal -- undo that
      cannot prove itself has not happened (critique #3).
    #>
    param(
        [Parameter(Mandatory)][string]$JournalPath,
        [Parameter(Mandatory)][scriptblock]$Setter,
        [Parameter(Mandatory)][scriptblock]$Getter,
        [switch]$Apply
    )
    $journal = Read-WTJournal $JournalPath
    $toRestore = @(Get-WTJournalIncompleteEntry $journal)
    if (-not $Apply) {
        return [pscustomobject]@{
            DryRun = $true; Journal = $journal; JournalPath = $JournalPath
            WouldRestore = @($toRestore | ForEach-Object {
                Get-WTJournalProp $_ 'path' })
            Summary = Get-WTJournalSummary $journal
        }
    }
    if ("$($journal.status)" -eq 'undone') {
        foreach ($entry in @($journal.entries)) {
            if ("$(Get-WTJournalProp $entry 'state' '')" -eq 'skipped-noop') {
                continue
            }
            $path = "$(Get-WTJournalProp $entry 'path')"
            if (-not (Test-WTJournalStateMatch $Getter $path `
                    (Get-WTJournalProp $entry 'before' $null) `
                    ([bool](Get-WTJournalProp $entry 'before_exists' $true)))) {
                throw "Journal says undone but live state disagrees at $path"
            }
        }
        return [pscustomobject]@{
            DryRun = $false; Journal = $journal; JournalPath = $JournalPath
            WouldRestore = @(); Summary = Get-WTJournalSummary $journal
        }
    }
    $journal.status = 'undoing'
    Write-WTJournal $journal $JournalPath | Out-Null
    $problems = @(Invoke-WTJournalRollback -Journal $journal `
        -JournalPath $JournalPath -Setter $Setter -Getter $Getter)
    foreach ($entry in @($journal.entries)) {
        $state = "$(Get-WTJournalProp $entry 'state' 'pending')"
        if ($state -in @('skipped-noop', 'refused-protected')) { continue }
        $path = "$(Get-WTJournalProp $entry 'path')"
        if (-not (Test-WTJournalStateMatch $Getter $path `
                (Get-WTJournalProp $entry 'before' $null) `
                ([bool](Get-WTJournalProp $entry 'before_exists' $true)))) {
            $message = "$path`: undo did not restore before-state"
            if ($problems -notcontains $message) { $problems += $message }
        }
    }
    if ($problems.Count) {
        $journal.status = 'undo-failed'
        Write-WTJournal $journal $JournalPath | Out-Null
        throw ("Undo did not restore before-state: " +
            ($problems -join '; ') + " Journal kept at $JournalPath")
    }
    $journal.status = 'undone'
    Write-WTJournal $journal $JournalPath | Out-Null
    [pscustomobject]@{
        DryRun = $false; Journal = $journal; JournalPath = $JournalPath
        WouldRestore = @(); Summary = Get-WTJournalSummary $journal
    }
}

function Invoke-WTJournalRecovery {
    <#
    .SYNOPSIS Crash recovery for one journal file.
    .DESCRIPTION
      Incomplete journals (applying/undoing/undo-failed, or claiming
      rollback with landed entries) are rolled back to before-state
      and verified; terminal journals are left alone. Dry-run by
      default; -Apply executes the rollback.
    #>
    param(
        [Parameter(Mandatory)][string]$JournalPath,
        [Parameter(Mandatory)][scriptblock]$Setter,
        [Parameter(Mandatory)][scriptblock]$Getter,
        [switch]$Apply
    )
    $journal = Read-WTJournal $JournalPath
    if (-not (Test-WTJournalIncomplete $journal)) {
        return [pscustomobject]@{
            Action = 'already-terminal'; Journal = $journal
            JournalPath = $JournalPath; Problems = @()
        }
    }
    if (-not $Apply) {
        return [pscustomobject]@{
            Action = 'would-roll-back'; Journal = $journal
            JournalPath = $JournalPath; Problems = @()
        }
    }
    $problems = @(Invoke-WTJournalRollback -Journal $journal `
        -JournalPath $JournalPath -Setter $Setter -Getter $Getter `
        -IncludePending)
    if ($problems.Count) {
        $journal.status = 'undo-failed'
        Write-WTJournal $journal $JournalPath | Out-Null
        throw ("Recovery of $JournalPath incomplete: " +
            ($problems -join '; '))
    }
    $journal.status = 'rolled-back'
    Write-WTJournal $journal $JournalPath | Out-Null
    [pscustomobject]@{
        Action = 'rolled-back'; Journal = $journal
        JournalPath = $JournalPath; Problems = @()
    }
}

function Find-WTIncompleteJournal {
    # Scan a journal directory at startup / before apply. Corrupt
    # files are reported with their error, never silently skipped.
    param([string]$Directory = '')
    if (-not $Directory) { $Directory = Get-WTJournalDefaultDirectory }
    $found = @()
    if (-not (Test-Path $Directory)) { return $found }
    foreach ($file in (Get-ChildItem $Directory -Filter '*.json' -File |
            Sort-Object Name)) {
        try {
            $journal = Read-WTJournal $file.FullName
            if (Test-WTJournalIncomplete $journal) {
                $found += [pscustomobject]@{
                    Path = $file.FullName; Status = "$($journal.status)"
                    Error = $null; Journal = $journal
                    Summary = Get-WTJournalSummary $journal
                }
            }
        } catch {
            $found += [pscustomobject]@{
                Path = $file.FullName; Status = 'corrupt'
                Error = $_.Exception.Message; Journal = $null
                Summary = $null
            }
        }
    }
    $found
}
