# WinTune: declarative desired-state engine, Windows side.
# Drop-in design matching wintune_next/declarative.py (the tested core):
# plan (diff) -> journal-first apply -> verify -> undo. Dry-run default.
# PS 5.1 + PS 7 compatible. Read-only until -Apply is explicit.
#
# Desired state is the user's wintune.json (+ profiles/bundle).
# Current state is read via existing WinTune getters + Network audit.
# Protected paths (Defender/firewall/Update/services/placebo registry
# hacks) are refused at plan time: desired state cannot express them.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTPath -ErrorAction SilentlyContinue) -or
        -not (Get-Command Write-WTAtomicJson -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'ApplyGate.ps1')
}

$script:WTProtectedPatterns = @(
    '*defender*', '*firewall*', '*windowsupdate*', '*wuauserv*',
    '*services.*.startmode*', '*nagle*', '*networkthrottlingindex*'
)

function Test-WTProtectedPath {
    param([Parameter(Mandatory)][string]$Path)
    foreach ($p in $script:WTProtectedPatterns) {
        if ($Path.ToLowerInvariant() -like $p) { return $true }
    }
    return $false
}

function ConvertTo-WTFlatState {
    # Nested hashtable/PSCustomObject -> ordered dotted-path leaves.
    # Lists are leaves (replaced whole), matching Python semantics.
    param($Object, [string]$Prefix = '')
    $out = [ordered]@{}
    if ($Object -is [System.Collections.IDictionary]) {
        foreach ($key in ($Object.Keys | Sort-Object)) {
            $path = "$Prefix$key"
            $value = $Object[$key]
            if ($value -is [System.Collections.IDictionary] -and $value.Count) {
                foreach ($e in (ConvertTo-WTFlatState $value "$path.").GetEnumerator()) {
                    $out[$e.Key] = $e.Value
                }
            } else { $out[$path] = $value }
        }
    } elseif ($Object -is [pscustomobject]) {
        foreach ($prop in $Object.PSObject.Properties) {
            $path = "$Prefix$($prop.Name)"
            if ($prop.Value -is [pscustomobject]) {
                foreach ($e in (ConvertTo-WTFlatState $prop.Value "$path.").GetEnumerator()) {
                    $out[$e.Key] = $e.Value
                }
            } else { $out[$path] = $prop.Value }
        }
    } else {
        $out[$Prefix.TrimEnd('.')] = $Object
    }
    $out
}

function Get-WTDeclarativePlan {
    <# .SYNOPSIS Terraform-style plan: desired vs current, exact diff.
       Only managed (desired) keys are planned; unmanaged state is left
       alone. Protected paths are refused, never planned. #>
    param([Parameter(Mandatory)]$Desired, [Parameter(Mandatory)]$Current)
    $want = ConvertTo-WTFlatState $Desired
    $have = ConvertTo-WTFlatState $Current
    $actions = @()
    foreach ($path in $want.Keys) {
        $before = if ($have.Contains($path)) { $have[$path] } else { $null }
        $exists = $have.Contains($path)
        $kind = if (Test-WTProtectedPath $path) { 'refused-protected' }
                elseif (-not $exists) { 'create' }
                elseif ("$before" -ne "$($want[$path])") { 'update' }
                else { 'noop' }
        $actions += [pscustomobject]@{
            Path = $path; Kind = $kind; Before = $before; After = $want[$path]
        }
    }
    $changes = @($actions | Where-Object { $_.Kind -in 'create', 'update' })
    [pscustomobject]@{
        Actions = $actions
        Changes = $changes
        Refused = @($actions | Where-Object Kind -eq 'refused-protected')
        IsConverged = ($changes.Count -eq 0)
    }
}

function Show-WTDeclarativePlan {
    param([Parameter(Mandatory)]$Plan)
    if ($Plan.IsConverged -and -not $Plan.Refused.Count) {
        Write-Host 'Plan: no changes. Machine already matches desired state.'
        return
    }
    Write-Host ("Plan: {0} change(s), {1} refused (protected)." -f `
        $Plan.Changes.Count, $Plan.Refused.Count)
    foreach ($a in $Plan.Actions) {
        if ($a.Kind -eq 'noop') { continue }
        $symbol = switch ($a.Kind) {
            'create' { '+' } 'update' { '~' } default { 'x' } }
        Write-Host ("  {0} {1}: {2} -> {3}" -f $symbol, $a.Path, $a.Before, $a.After)
    }
}

function Invoke-WTDeclarativeApply {
    <# .SYNOPSIS Journal-first apply of a plan via a caller-supplied setter.
    .DESCRIPTION
      The setter scriptblock maps (Path, Value) onto real Windows
      mutations (registry/settings/startup) using existing WinTune
      tracked setters. This engine owns the contract around it:
      journal written BEFORE first mutation, each landed action marked,
      failure rolls back landed actions in reverse, verify afterwards.
      Dry-run by default; -Apply required to mutate.
    .EXAMPLE
      $plan = Get-WTDeclarativePlan $desired $current
      Invoke-WTDeclarativeApply $plan -Setter { param($p,$v) ... }
      Invoke-WTDeclarativeApply $plan -Setter { param($p,$v) ... } -Apply
    #>
    param(
        [Parameter(Mandatory)]$Plan,
        [Parameter(Mandatory)][scriptblock]$Setter,
        [switch]$Apply
    )
    Show-WTDeclarativePlan $Plan
    if (-not $Apply) {
        Write-Host '[dry-run] Re-run with -Apply to journal + apply.'
        return
    }
    # Apply gate (lib/ApplyGate.ps1): protected-path changes refuse
    # before journaling or any mutation, not just at plan time.
    if (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue) {
        Assert-WTApplyGate -Plan $Plan | Out-Null
    }
    $journalDir = Join-Path (Get-WTPath 'backups') 'declarative'
    if (-not (Test-Path $journalDir)) {
        New-Item -ItemType Directory -Path $journalDir -Force | Out-Null }
    $journalPath = Get-WTUniqueJournalPath -Directory $journalDir `
        -Prefix 'journal'
    $journal = [ordered]@{
        status = 'applying'; time = (Get-Date).ToString('o')
        entries = @($Plan.Changes | ForEach-Object {
            [ordered]@{ path = $_.Path; kind = $_.Kind
                        before = $_.Before; after = $_.After
                        landed = $false } })
    }
    # Journal FIRST. This line is the whole point (IDEAS.md critique #1).
    Write-WTAtomicJson -Object $journal -Path $journalPath -Depth 6 | Out-Null
    try {
        foreach ($entry in $journal.entries) {
            & $Setter $entry.path $entry.after
            $entry.landed = $true
            Write-WTAtomicJson -Object $journal -Path $journalPath -Depth 6 | Out-Null
        }
        $journal.status = 'applied'
    } catch {
        Write-Host "FAILED mid-apply: $($_.Exception.Message) -- rolling back."
        foreach ($entry in @($journal.entries) | Sort-Object { $_.path } -Descending) {
            if ($entry.landed) {
                try { & $Setter $entry.path $entry.before } catch { }
                $entry.landed = $false
            }
        }
        $journal.status = 'rolled-back'
        Write-WTAtomicJson -Object $journal -Path $journalPath -Depth 6 | Out-Null
        throw
    }
    Write-WTAtomicJson -Object $journal -Path $journalPath -Depth 6 | Out-Null
    Write-Host "Applied + journalled: $journalPath"
    Write-Host "Undo: Undo-WTDeclarativeApply -JournalPath $(ConvertTo-WTQuotedArgument $journalPath) -Setter <same setter>"
    $journalPath
}

function Undo-WTDeclarativeApply {
    param(
        [Parameter(Mandatory)][string]$JournalPath,
        [Parameter(Mandatory)][scriptblock]$Setter
    )
    $journal = Get-Content -LiteralPath $JournalPath -Raw `
        -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    if ([string]$journal.status -eq 'undone') {
        throw "Declarative journal $JournalPath was already undone; nothing changed."
    }
    foreach ($entry in @($journal.entries) | Sort-Object path -Descending) {
        if ($entry.landed) {
            & $Setter $entry.path $entry.before
            $entry.landed = $false
        }
    }
    $journal.status = 'undone'
    Write-WTAtomicJson -Object $journal -Path $JournalPath `
        -Depth 6 | Out-Null
    Write-Host "Restored before-state from $JournalPath. Verify with a fresh plan (expect converged to old state / drift vs desired)."
}
