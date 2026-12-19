# WinTune Next: memory audit (read-only). PS 5.1 + PS 7 compatible.
#
# Philosophy, same as the rest of WinTune: measure first, decide from
# evidence, never apply placebo tweaks. There is NO mutation surface in
# this module at all: no RAM "cleaners" / "boosters" (they just force
# Windows to page things out and re-read them -- slower, not faster),
# no pagefile resizing, no service or Defender/firewall/Update changes.
# Free RAM is not wasted RAM: Windows deliberately uses spare memory as
# cache and hands it back the moment an app asks. The honest levers this
# audit can point at are: a genuinely tight commit charge, one process
# family eating gigabytes, heavy startup entries, or simply needing
# more physical RAM for the workload.
#
# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/MemoryStorage.Tests.ps1)
# ---------------------------------------------------------------------------

function ConvertTo-WTMemoryPressure {
    <# .SYNOPSIS Classify memory pressure from available/total MB.
       Returns 'ok', 'tight', 'critical', or 'unknown' (bad input).
       Thresholds are on the available *share* of total: below 15%
       available Windows is working hard to reclaim; below 5% new
       allocations start failing / paging thrashes. A single snapshot
       is a hint, not a verdict -- see Get-WTMemoryGrowthSample. #>
    param([double]$AvailableMB, [double]$TotalMB)
    if ($TotalMB -le 0 -or $AvailableMB -lt 0) { return 'unknown' }
    $ratio = $AvailableMB / $TotalMB
    if ($ratio -lt 0.05) { return 'critical' }
    if ($ratio -lt 0.15) { return 'tight' }
    return 'ok'
}

function Get-WTMemoryVerdict {
    <# .SYNOPSIS One honest sentence (or two) from an audit object.
       Accepts the ordered hashtable from Get-WTMemoryAudit or a parsed
       JSON object with the same fields. Never recommends a cleaner. #>
    param([Parameter(Mandatory)]$Audit)
    $total = Get-WTOpt $Audit 'total_mb' $null
    $available = Get-WTOpt $Audit 'available_mb' $null
    if ($null -eq $total -or $null -eq $available) {
        return 'Memory totals unavailable on this machine; no verdict guessed.'
    }
    $pressure = ConvertTo-WTMemoryPressure ([double]$available) ([double]$total)
    $pct = [math]::Round(100 * [double]$available / [double]$total, 0)
    $text = switch ($pressure) {
        'ok'       { "Memory pressure ok: $pct% available. Cached/standby RAM is Windows working as designed, not waste -- no cleaner needed." }
        'tight'    { "Memory pressure tight: only $pct% available. Check the top process families and startup entries below before buying anything." }
        'critical' { "Memory pressure critical: only $pct% available. Close heavy apps, check for a leaking process (growth sample), and consider more physical RAM if this is routine." }
        default    { 'Memory pressure unknown.' }
    }
    $commitUsed = Get-WTOpt $Audit 'commit_used_mb' $null
    $commitLimit = Get-WTOpt $Audit 'commit_limit_mb' $null
    if ($null -ne $commitUsed -and $null -ne $commitLimit -and
            [double]$commitLimit -gt 0 -and
            ([double]$commitUsed / [double]$commitLimit) -gt 0.9) {
        $text += ' Commit charge is over 90% of the limit: leave the pagefile system-managed so Windows can grow it, rather than fixing a small size.'
    }
    return $text
}

function Get-WTStartupExeName {
    <# .SYNOPSIS Best-effort exe basename (no extension) from a startup
       command line, for matching against running processes. $null when
       the command names no .exe (e.g. a .lnk or a script). #>
    param([string]$Command)
    if (-not $Command) { return $null }
    # Electron updaters: "...\Update.exe" --processStart Discord.exe
    # The running process is the processStart target, not Update.
    $m = [regex]::Match($Command,
        '--processStart\s+"?([^"\s\\/]+)\.exe\b', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value }
    $m = [regex]::Match($Command, '([^"\\/]+)\.exe\b', 'IgnoreCase')
    if (-not $m.Success) { return $null }
    return $m.Groups[1].Value
}

# ---------------------------------------------------------------------------
# Audit (read-only; every optional source guarded)
# ---------------------------------------------------------------------------

function Get-WTMemoryProcessGroups {
    <# .SYNOPSIS Running processes grouped by name: copies + summed
       working set / private MB, largest working set first. Read-only.
       A process that exits mid-scan is skipped, never an error. #>
    param([int]$Top = 25)
    $groups = @{}
    $processes = @(Get-Process -ErrorAction SilentlyContinue)
    foreach ($proc in $processes) {
        try {
            $name = [string]$proc.ProcessName
            if (-not $name) { continue }
            if (-not $groups.ContainsKey($name)) {
                $groups[$name] = [ordered]@{
                    name = $name; copies = 0
                    working_set_mb = 0.0; private_mb = 0.0
                }
            }
            $groups[$name].copies++
            $groups[$name].working_set_mb += $proc.WorkingSet64 / 1MB
            $groups[$name].private_mb += $proc.PrivateMemorySize64 / 1MB
        } catch { continue }
    }
    $sorted = @($groups.Values | Sort-Object {
        $_.working_set_mb } -Descending | Select-Object -First $Top)
    foreach ($group in $sorted) {
        $group.working_set_mb = [math]::Round($group.working_set_mb, 1)
        $group.private_mb = [math]::Round($group.private_mb, 1)
    }
    @($sorted)
}

function Get-WTMemoryAudit {
    <# .SYNOPSIS Read-only memory audit in the shape the Python
       analytics expect. Every optional source (perf counters, pagefile
       CIM classes, memory compression, startup inventory) is guarded:
       a missing counter yields $null fields, never a throw. #>
    param([int]$TopProcesses = 25)

    $totalMB = $null; $availableMB = $null
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue |
              Select-Object -First 1
        if ($os) {
            # CIM reports these in kilobytes.
            $totalMB = [math]::Round($os.TotalVisibleMemorySize / 1024, 0)
            $availableMB = [math]::Round($os.FreePhysicalMemory / 1024, 0)
        }
    } catch { }

    # Commit charge/limit + a better "available" (incl. standby that can
    # be reclaimed instantly) from perf counters, when present.
    $commitUsedMB = $null; $commitLimitMB = $null
    try {
        $counters = Get-Counter -Counter @(
            '\Memory\Committed Bytes', '\Memory\Commit Limit',
            '\Memory\Available MBytes') -ErrorAction SilentlyContinue
        foreach ($sample in @($counters.CounterSamples)) {
            switch -Wildcard ($sample.Path) {
                '*committed bytes' { $commitUsedMB = [math]::Round($sample.CookedValue / 1MB, 0) }
                '*commit limit'    { $commitLimitMB = [math]::Round($sample.CookedValue / 1MB, 0) }
                '*available mbytes' { $availableMB = [math]::Round($sample.CookedValue, 0) }
            }
        }
    } catch { }

    # Pagefile: allocated size from usage; system-managed from
    # Win32_ComputerSystem.AutomaticManagedPagefile, falling back to
    # the setting (absent setting, or 0/0 initial/max, = system-managed).
    $pagefileAllocatedMB = $null; $pagefileSystemManaged = $null
    try {
        $usage = @(Get-CimInstance Win32_PageFileUsage -ErrorAction SilentlyContinue)
        $allocatedSum = ($usage | Measure-Object AllocatedBaseSize -Sum).Sum
        $pagefileAllocatedMB = if ($null -ne $allocatedSum) {
            [math]::Round($allocatedSum, 0) } else { 0 }
    } catch { }
    try {
        $computer = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue |
                    Select-Object -First 1
        if ($computer -and $null -ne $computer.AutomaticManagedPagefile) {
            $pagefileSystemManaged = [bool]$computer.AutomaticManagedPagefile
        }
    } catch { }
    if ($null -eq $pagefileSystemManaged) {
        try {
            $setting = @(Get-CimInstance Win32_PageFileSetting -ErrorAction SilentlyContinue)
            $pagefileSystemManaged = ($setting.Count -eq 0) -or
                -not @($setting | Where-Object {
                    $_.InitialSize -gt 0 -or $_.MaximumSize -gt 0 }).Count
        } catch { }
    }

    # Memory compression: enabled state via Get-MMAgent when available;
    # size from its dedicated process's working set.
    $compressionEnabled = $null; $compressionSizeMB = $null
    try {
        if (Get-Command Get-MMAgent -ErrorAction SilentlyContinue) {
            $agent = Get-MMAgent -ErrorAction SilentlyContinue
            if ($agent -and $null -ne $agent.MemoryCompression) {
                $compressionEnabled = [bool]$agent.MemoryCompression
            }
        }
    } catch { }
    try {
        $compressionProc = Get-Process -Name 'Memory Compression' `
                               -ErrorAction SilentlyContinue |
                           Select-Object -First 1
        if ($compressionProc) {
            $compressionSizeMB = [math]::Round(
                $compressionProc.WorkingSet64 / 1MB, 1)
            if ($null -eq $compressionEnabled) { $compressionEnabled = $true }
        }
    } catch { }

    $processGroups = @(Get-WTMemoryProcessGroups -Top $TopProcesses)
    # Match startup entries against ALL running processes, not just
    # the top-N table, or a small running app reads as "not running".
    $ramByName = @{}
    foreach ($group in @(Get-WTMemoryProcessGroups -Top 100000)) {
        $ramByName[$group.name.ToLowerInvariant()] = $group.working_set_mb
    }

    # Startup entries with the matched running RAM where the exe name
    # lines up with a running process family; ram_mb stays $null when
    # nothing matches (not running, or command names no exe).
    $startup = @()
    try {
        if (Get-Command Get-WTStartupEntries -ErrorAction SilentlyContinue) {
            foreach ($entry in @(Get-WTStartupEntries)) {
                $exeName = Get-WTStartupExeName ([string]$entry.Command)
                $ramMB = $null
                # Try the command's exe, then the entry name itself
                # ("Discord" entry vs Discord process, .exe or not).
                foreach ($candidate in @($exeName, [string]$entry.Name)) {
                    if ($candidate -and $ramByName.ContainsKey(
                            $candidate.ToLowerInvariant())) {
                        $ramMB = $ramByName[$candidate.ToLowerInvariant()]
                        break
                    }
                }
                $startup += [ordered]@{
                    name = [string]$entry.Name
                    command = [string]$entry.Command
                    ram_mb = $ramMB
                }
            }
        }
    } catch { $startup = @() }

    [ordered]@{
        total_mb = $totalMB
        available_mb = $availableMB
        commit_used_mb = $commitUsedMB
        commit_limit_mb = $commitLimitMB
        pagefile = [ordered]@{
            allocated_mb = $pagefileAllocatedMB
            system_managed = $pagefileSystemManaged
        }
        memory_compression = [ordered]@{
            enabled = $compressionEnabled
            size_mb = $compressionSizeMB
        }
        processes = $processGroups
        startup = $startup
    }
}

function Invoke-WTMemory {
    <# .SYNOPSIS `memory` command: friendly audit summary + JSON export.
       Read-only. Exports to data\memory-audit.json by default; pass
       -ExportJson '' to print only. #>
    param([string]$ExportJson = (Join-Path (Get-WTPath 'data') 'memory-audit.json'))
    $audit = Get-WTMemoryAudit
    Write-Host '=== Memory audit (read-only) ==='
    if ($null -ne $audit.total_mb) {
        Write-Host ("RAM: {0} MB total, {1} MB available ({2})" -f `
            $audit.total_mb, $audit.available_mb,
            (ConvertTo-WTMemoryPressure ([double]$audit.available_mb) `
                ([double]$audit.total_mb)))
    } else {
        Write-Host 'RAM totals unavailable (CIM query failed).'
    }
    if ($null -ne $audit.commit_used_mb) {
        Write-Host ("Commit: {0} MB used of {1} MB limit" -f `
            $audit.commit_used_mb, $audit.commit_limit_mb)
    }
    $pagefileText = if ($null -eq $audit.pagefile.system_managed) {
        'unknown'
    } elseif ($audit.pagefile.system_managed) {
        'system-managed (recommended -- leave it alone)'
    } else {
        'custom size (system-managed is the safer default for most PCs)'
    }
    Write-Host ("Pagefile: {0} MB allocated, {1}" -f `
        $audit.pagefile.allocated_mb, $pagefileText)
    Write-Host ("Memory compression: enabled={0}, size={1} MB" -f `
        $audit.memory_compression.enabled, $audit.memory_compression.size_mb)
    Write-Host ''
    Write-Host 'Top process families by working set:'
    foreach ($group in @($audit.processes | Select-Object -First 10)) {
        Write-Host ("  {0,-28} x{1,-3} {2,8} MB working set, {3,8} MB private" -f `
            $group.name, $group.copies, $group.working_set_mb, $group.private_mb)
    }
    $heavyStartup = @($audit.startup | Where-Object {
        $null -ne $_.ram_mb } | Sort-Object { $_.ram_mb } -Descending |
        Select-Object -First 5)
    if ($heavyStartup.Count -gt 0) {
        Write-Host 'Heaviest startup entries currently running:'
        foreach ($entry in $heavyStartup) {
            Write-Host ("  {0,-28} {1,8} MB" -f $entry.name, $entry.ram_mb)
        }
    }
    Write-Host ''
    Write-Host (Get-WTMemoryVerdict $audit)
    Write-Host 'Honest notes: free RAM is not wasted RAM (cache is reclaimed'
    Write-Host 'on demand); "RAM cleaners/boosters" only force paging and'
    Write-Host 'make the next launch slower; keep the pagefile system-managed.'
    Write-Host 'Suspect a leak? Measure growth instead of guessing:'
    Write-Host '  Get-WTMemoryGrowthSample -Seconds 120'
    if ($ExportJson) {
        $parent = Split-Path $ExportJson -Parent
        if ($parent -and -not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        $audit | ConvertTo-Json -Depth 6 |
            Set-Content -Path $ExportJson -Encoding UTF8
        Write-Host "Audit exported to $ExportJson"
    }
    $audit
}

function Get-WTMemoryGrowthSample {
    <# .SYNOPSIS Sample per-process private MB over a window; report only.
       A family whose private memory grows steadily while idle is a leak
       suspect; one that grows while you use it is just working. Nothing
       is closed, trimmed, or "cleaned" -- measurement only. #>
    param(
        [int]$Seconds = 60,
        [int]$IntervalSeconds = 10
    )
    if ($Seconds -le 0) { throw 'Seconds must be positive.' }
    if ($IntervalSeconds -le 0) { $IntervalSeconds = $Seconds }
    $start = @{}
    foreach ($group in @(Get-WTMemoryProcessGroups -Top 1000)) {
        $start[$group.name] = $group.private_mb
    }
    Write-Host ("Sampling private memory for {0}s (report only, nothing changed)..." -f $Seconds)
    $elapsed = 0
    while ($elapsed -lt $Seconds) {
        $step = [math]::Min($IntervalSeconds, $Seconds - $elapsed)
        Start-Sleep -Seconds $step
        $elapsed += $step
        Write-Host ("  {0}/{1}s" -f $elapsed, $Seconds)
    }
    $rows = @()
    foreach ($group in @(Get-WTMemoryProcessGroups -Top 1000)) {
        $before = if ($start.ContainsKey($group.name)) {
            $start[$group.name] } else { 0.0 }
        $rows += [pscustomobject][ordered]@{
            name = $group.name
            private_start_mb = [math]::Round([double]$before, 1)
            private_end_mb = $group.private_mb
            delta_mb = [math]::Round($group.private_mb - [double]$before, 1)
        }
    }
    $rows = @($rows | Sort-Object delta_mb -Descending)
    foreach ($row in @($rows | Select-Object -First 10)) {
        Write-Host ("  {0,-28} {1,8} -> {2,8} MB  (delta {3} MB)" -f `
            $row.name, $row.private_start_mb, $row.private_end_mb, $row.delta_mb)
    }
    Write-Host 'Steady growth while idle = leak suspect; growth while in use is normal.'
    @($rows)
}
