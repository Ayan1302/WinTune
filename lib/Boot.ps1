# WinTune Next: boot + startup measurement. PS 5.1 + PS 7 compatible.
# Standalone: auto-loads lib/Common.ps1 and lib/Processes.ps1.
#
# The last unmeasured pillar, measured honestly:
#  - Boot duration history comes from Windows' own diagnostics
#    (Microsoft-Windows-Diagnostics-Performance/Operational, event
#    100 = boot summary, 101-110 = named degradation culprits).
#    If the log is empty or unreadable without admin, we say so
#    instead of inventing a number.
#  - Startup inventory covers Run keys, Startup folders and logon
#    scheduled tasks, each classified with the shared process
#    categoriser plus a boot verdict: protected / caution /
#    disable-candidate / delay-candidate / leave / investigate.
#  - Recommendations rank by category + resident RAM. Per-app
#    "seconds saved" is an estimate (logon launches overlap; the
#    cost is first-minute contention), and the report says so.
#  - Applying reuses the process module's journal-first Run-value
#    machinery (Invoke-WTProcessReductionPlan): dry-run default,
#    before-state journalled, verified removal, exact undo.
#    Protected and caution entries are never planned. Windows
#    services are never touched -- no service-changing cmdlet
#    exists in this file (a static test asserts that).
#  - Fast Startup is reported with its trade-offs, never flipped.

if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Get-WTProcessCategory -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Processes.ps1')
}

# ---------------------------------------------------------------------------
# Classification (pure, unit-tested; mirrors wintune_next/boot.py)
# ---------------------------------------------------------------------------

$script:WTBootDisableCandidates = @(
    'steam', 'discord', 'spotify', 'riotclient', 'medal',
    'wallpaperengine', 'wallpaper64', 'epicgameslauncher',
    'battle.net', 'origin', 'eadesktop', 'ubisoftconnect',
    'slack', 'telegram', 'whatsapp', 'zoom', 'skype'
)
# Caution: recommend-only, never auto-planned. Sync clients (files
# silently stop syncing), vendor panels tied to hardware features,
# password managers, VPNs, backup agents.
$script:WTBootCautionHints = @(
    'onedrive', 'dropbox', 'googledrive', 'google drive', 'icloud',
    'lenovovantage', 'vantage', 'armoury', 'dragon center',
    '1password', 'bitwarden', 'lastpass', 'keepass',
    'nordvpn', 'expressvpn', 'protonvpn', 'wireguard', 'tailscale',
    'backblaze', 'acronis', 'idrive'
)

function Get-WTBootVerdict {
    <# .SYNOPSIS Boot verdict for one startup entry. Pure.
       Returns @{ verdict; why }. Protected (security/OS) and
       caution (sync/hardware-feature/security-adjacent) entries
       are never planned against, whatever else matches. #>
    param(
        [Parameter(Mandatory)][string]$Name,
        [string]$Target,
        [string]$Command,
        [string]$Category
    )
    if (-not $Target) { $Target = $Name }
    $targetBase = (ConvertTo-WTProcessBaseName $Target).ToLowerInvariant()
    $nameBase = (ConvertTo-WTProcessBaseName $Name).ToLowerInvariant()
    $haystack = ("{0} {1} {2}" -f $Name, $Target, $Command).ToLowerInvariant()
    if (-not $Category) {
        $Category = Get-WTProcessCategory -Name $targetBase
    }
    if ((Test-WTProcessProtected $targetBase) -or
            (Test-WTProcessProtected $nameBase)) {
        return @{ verdict = 'protected'
                  why = 'security/OS component -- never recommended against' }
    }
    foreach ($hint in $script:WTBootCautionHints) {
        if ($haystack -like "*$hint*") {
            return @{ verdict = 'caution'
                      why = 'sync/hardware-feature/security-adjacent: disabling has side effects (files stop syncing, features vanish). Your call, never auto-planned' }
        }
    }
    if ($Category -in @('essential', 'driver-hardware')) {
        return @{ verdict = 'leave'
                  why = "$Category`: runs the OS/hardware, not logon clutter" }
    }
    if (($script:WTBootDisableCandidates -contains $targetBase) -or
            ($script:WTBootDisableCandidates -contains $nameBase)) {
        return @{ verdict = 'disable-candidate'
                  why = 'launcher/chat/music/clip app: autostart is convenience only, launching manually loses nothing' }
    }
    if ($Category -eq 'bloat-candidate') {
        return @{ verdict = 'disable-candidate'
                  why = 'prelauncher/optimizer/telemetry shape: earns nothing resident from logon' }
    }
    if ($Category -eq 'background-helper' -or
            $targetBase -match 'updater|update|tray|helper|prelaunch|crashpad|background|webview') {
        return @{ verdict = 'delay-candidate'
                  why = 'updater/helper: occasionally useful, no need to fight for disk in the first minute after logon' }
    }
    if ($Category -eq 'user-chosen') {
        return @{ verdict = 'disable-candidate'
                  why = 'app you installed: autostart only if you actually open it every session' }
    }
    return @{ verdict = 'investigate'
              why = 'unknown publisher/purpose: identify before deciding; unknown is not a synonym for bloat' }
}

function ConvertFrom-WTBootEventXml {
    <# .SYNOPSIS Parse one Diagnostics-Performance event XML.
       Event 100 carries BootTime/MainPathBootTime/BootPostBootTime
       (ms); events 101-110 name a degradation culprit (Name /
       FriendlyName / DegradationTime). Pure string work so Pester
       can test it without an event log. #>
    param(
        [Parameter(Mandatory)][int]$EventId,
        [Parameter(Mandatory)][string]$Xml,
        [string]$TimeCreated
    )
    $data = @{}
    try {
        $doc = [xml]$Xml
        foreach ($node in $doc.Event.EventData.Data) {
            if ($node.Name) { $data[$node.Name] = [string]$node.'#text' }
        }
    } catch {
        return $null
    }
    if ($EventId -eq 100) {
        $bootMs = 0.0
        [void][double]::TryParse([string]$data['BootTime'],
            [ref]$bootMs)
        if ($bootMs -le 0) { return $null }
        $mainMs = 0.0; $postMs = 0.0
        [void][double]::TryParse([string]$data['MainPathBootTime'],
            [ref]$mainMs)
        [void][double]::TryParse([string]$data['BootPostBootTime'],
            [ref]$postMs)
        return [pscustomobject][ordered]@{
            time = $TimeCreated
            boot_time_ms = $bootMs
            main_path_ms = $mainMs
            post_boot_ms = $postMs
        }
    }
    $degradeMs = 0.0
    [void][double]::TryParse([string]$data['DegradationTime'],
        [ref]$degradeMs)
    $culprit = [string]$data['FriendlyName']
    if (-not $culprit) { $culprit = [string]$data['Name'] }
    if (-not $culprit) { return $null }
    return [pscustomobject][ordered]@{
        time = $TimeCreated
        event_id = $EventId
        name = $culprit
        degradation_ms = $degradeMs
    }
}

# ---------------------------------------------------------------------------
# Live gather (read-only; every source failure is reported, not hidden)
# ---------------------------------------------------------------------------

function Get-WTBootHistory {
    <# .SYNOPSIS Boot durations + degradation culprits from the
       Diagnostics-Performance log. Returns history/culprits/note;
       note explains honestly when the log is empty or needs
       admin. #>
    param([int]$MaxEvents = 60)
    $result = [ordered]@{
        history = @(); culprits = @(); note = $null
    }
    try {
        $events = @(Get-WinEvent -FilterHashtable @{
            LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'
            Id = 100..110
        } -MaxEvents $MaxEvents -ErrorAction Stop)
    } catch {
        $result.note = ("Diagnostics-Performance log unreadable " +
            "($($_.Exception.Message)). It often needs an admin " +
            'shell; re-run collect-boot.ps1 as administrator for ' +
            'boot-duration history. Startup inventory below is ' +
            'unaffected.')
        return [pscustomobject]$result
    }
    if ($events.Count -eq 0) {
        $result.note = ('Diagnostics-Performance log has no boot ' +
            'events yet (fresh install, or logging disabled). ' +
            'Boot duration cannot be measured from history; ' +
            'startup inventory below still applies.')
        return [pscustomobject]$result
    }
    foreach ($event in $events) {
        $parsed = ConvertFrom-WTBootEventXml -EventId $event.Id `
            -Xml $event.ToXml() `
            -TimeCreated $event.TimeCreated.ToString('o')
        if (-not $parsed) { continue }
        if ($event.Id -eq 100) { $result.history += $parsed }
        else { $result.culprits += $parsed }
    }
    return [pscustomobject]$result
}

function Get-WTLogonScheduledTasks {
    <# .SYNOPSIS Non-Microsoft scheduled tasks with a logon/boot
       trigger. Read-only. Returns @() when the cmdlet or
       permission is unavailable. #>
    $tasks = @()
    try {
        foreach ($task in @(Get-ScheduledTask -ErrorAction Stop)) {
            if ($task.TaskPath -like '\Microsoft\*') { continue }
            $triggerTypes = @($task.Triggers | ForEach-Object {
                $_.CimClass.CimClassName })
            $isLogon = $false
            foreach ($t in $triggerTypes) {
                if ($t -match 'Logon|Boot') { $isLogon = $true }
            }
            if (-not $isLogon) { continue }
            $action = @($task.Actions)[0]
            $command = ''
            if ($action) {
                $command = ("{0} {1}" -f $action.Execute,
                    $action.Arguments).Trim()
            }
            $tasks += [pscustomobject]@{
                Name = $task.TaskName
                Command = $command
                Enabled = ($task.State -ne 'Disabled')
                Source = 'Scheduled task (logon)'
            }
        }
    } catch {
        return @()
    }
    @($tasks)
}

function Get-WTBootAudit {
    <# .SYNOPSIS Read-only boot + startup audit. Returns an
       ordered object that serialises straight to the JSON the
       Python boot-audit CLI consumes. Pass -StartupEntries /
       -RunningGroups for testing; defaults are live. #>
    param(
        [object[]]$StartupEntries,
        [object[]]$RunningGroups,
        [switch]$SkipEventLog
    )
    $lastBoot = $null; $uptimeHours = $null
    try {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
        $lastBoot = $os.LastBootUpTime.ToString('o')
        $uptimeHours = [math]::Round(
            ((Get-Date) - $os.LastBootUpTime).TotalHours, 1)
    } catch {
        try {
            $uptimeHours = [math]::Round(
                [Environment]::TickCount64 / 3600000.0, 1)
        } catch { }
    }

    $fastStartup = $null
    try {
        $powerKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power'
        $value = (Get-ItemProperty -Path $powerKey `
            -Name 'HiberbootEnabled' -ErrorAction Stop).HiberbootEnabled
        $fastStartup = ([int]$value -eq 1)
    } catch { $fastStartup = $null }

    $history = @(); $culprits = @(); $note = $null
    if (-not $SkipEventLog) {
        $bootLog = Get-WTBootHistory
        $history = @($bootLog.history)
        $culprits = @($bootLog.culprits)
        $note = $bootLog.note
    } else {
        $note = 'event log skipped by request'
    }

    if ($null -eq $StartupEntries) {
        $StartupEntries = @(Get-WTStartupEntries)
        $StartupEntries += @(Get-WTLogonScheduledTasks)
    }
    if ($null -eq $RunningGroups) {
        $RunningGroups = @()
        try {
            $rows = @(Get-Process -ErrorAction Stop | ForEach-Object {
                [pscustomobject]@{
                    name = $_.ProcessName
                    working_set_mb = [math]::Round(
                        $_.WorkingSet64 / 1MB, 1)
                    path = $(try { $_.Path } catch { $null })
                }
            })
            $RunningGroups = @(Group-WTProcessRows -Rows $rows)
        } catch { $RunningGroups = @() }
    }
    $runningByName = @{}
    foreach ($group in @($RunningGroups)) {
        $runningByName[([string]$group.name).ToLowerInvariant()] = $group
    }

    $entries = @()
    foreach ($entry in @($StartupEntries)) {
        if ($null -eq $entry) { continue }
        $name = [string](Get-WTRowValue $entry @('Name', 'name') '')
        $command = [string](Get-WTRowValue $entry `
            @('Command', 'command') '')
        $source = [string](Get-WTRowValue $entry @('Source', 'source') '')
        $enabled = [bool](Get-WTRowValue $entry `
            @('Enabled', 'enabled') $true)
        $target = Get-WTStartupTargetName $entry
        if (-not $target) { $target = $name }
        $targetBase = (ConvertTo-WTProcessBaseName $target)
        $group = $runningByName[$targetBase.ToLowerInvariant()]
        $publisher = $null; $path = $null
        if ($group) {
            $publisher = $group.publisher
            $path = $group.path
        }
        $category = Get-WTProcessCategory -Name $targetBase `
            -Publisher ([string]$publisher) -Path ([string]$path)
        $verdict = Get-WTBootVerdict -Name $name -Target $targetBase `
            -Command $command -Category $category
        $entries += [pscustomobject][ordered]@{
            name = $name
            target = $targetBase
            command = $command
            source = $source
            enabled = $enabled
            category = $category
            verdict = $verdict.verdict
            why = $verdict.why
            running = ($null -ne $group)
            ram_mb = $(if ($group) {
                [double]$group.working_set_mb } else { 0.0 })
            publisher = $publisher
            path = $path
        }
    }

    [pscustomobject][ordered]@{
        generated = (Get-Date).ToString('o')
        last_boot = $lastBoot
        uptime_hours = $uptimeHours
        fast_startup = $fastStartup
        boot_history = $history
        degradation_culprits = $culprits
        event_log_note = $note
        startup_entries = $entries
    }
}

function Get-WTBootPlan {
    <# .SYNOPSIS Dry-run plan from an audit: disable/delay items
       for enabled disable/delay candidates only, in the shape
       Invoke-WTProcessReductionPlan executes. Protected, caution,
       leave and investigate entries can never appear here --
       re-checked from the verdict, not trusted from the audit.
       Scheduled-task and Startup-folder entries become guidance
       (this module does not delete shortcuts or tasks). #>
    param([Parameter(Mandatory)]$Audit)
    $plan = @()
    foreach ($entry in @(Get-WTOpt $Audit 'startup_entries' @())) {
        if (-not (Get-WTOpt $entry 'enabled' $true)) { continue }
        $verdict = [string](Get-WTOpt $entry 'verdict' '')
        if ($verdict -notin @('disable-candidate',
                'delay-candidate')) { continue }
        $name = [string](Get-WTOpt $entry 'name' '')
        $target = [string](Get-WTOpt $entry 'target' $name)
        if ((Test-WTProcessProtected $target) -or
                (Test-WTProcessProtected $name)) { continue }
        $action = if ($verdict -eq 'disable-candidate') {
            'disable-autostart' } else { 'delay-autostart' }
        $source = [string](Get-WTOpt $entry 'source' '')
        $ram = [double](Get-WTOpt $entry 'ram_mb' 0)
        $evidence = [string](Get-WTOpt $entry 'why' '')
        if ((Get-WTOpt $entry 'running' $false) -and $ram -gt 0) {
            $evidence += " $ram MB resident now."
        }
        $evidence += (' Impact is an estimate: logon contention, ' +
            'not a serial sum of load times.')
        if ($source -notlike 'Registry*') {
            $action = 'app-setting'
            $evidence += (" Autostart is via $source, not a Run " +
                'key: disable it in Task Manager > Startup apps ' +
                'yourself; WinTune does not delete shortcuts ' +
                'or scheduled tasks.')
        }
        $plan += [pscustomobject][ordered]@{
            action = $action
            target = $target
            evidence = $evidence
            expected_saving = 'calmer first minute after logon; ' +
                'RAM only saved while the app stays closed'
            risk = 'low'
            reversibility = 'Undo-WTProcessReduction from the ' +
                'journal, or re-enable in Task Manager > ' +
                'Startup apps'
            category = [string](Get-WTOpt $entry 'category' '')
            instances = 1
            ram_mb = $ram
            startup_name = $name
            startup_source = $source
            command = [string](Get-WTOpt $entry 'command' '')
            guidance = Get-WTProcessAppGuidance -Name $target
        }
    }
    @($plan | Sort-Object ram_mb -Descending)
}

function Format-WTBootAudit {
    <# .SYNOPSIS Human-readable audit + plan summary. #>
    param([Parameter(Mandatory)]$Audit)
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('Boot + startup audit (read-only)')
    [void]$lines.Add('================================')
    if ($Audit.last_boot) {
        [void]$lines.Add(("Last boot: {0} (uptime {1} h)" -f `
            $Audit.last_boot, $Audit.uptime_hours))
    }
    $history = @($Audit.boot_history)
    if ($history.Count -gt 0) {
        $seconds = @($history | ForEach-Object {
            [double]$_.boot_time_ms / 1000.0 })
        [void]$lines.Add((("Boot duration: latest {0:N1}s, median " +
            "{1:N1}s over {2} recorded boot(s) " +
            '(Diagnostics-Performance event 100)') -f `
            $seconds[0], (Get-WTMedian $seconds), $history.Count))
    } elseif ($Audit.event_log_note) {
        [void]$lines.Add("Boot history: $($Audit.event_log_note)")
    }
    foreach ($culprit in @($Audit.degradation_culprits |
            Select-Object -First 5)) {
        [void]$lines.Add(("  degradation culprit: {0} +{1:N1}s" -f `
            $culprit.name,
            ([double]$culprit.degradation_ms / 1000.0)))
    }
    if ($null -ne $Audit.fast_startup) {
        $state = if ($Audit.fast_startup) { 'on' } else { 'off' }
        [void]$lines.Add((("Fast Startup: {0} (reported, not " +
            'flipped -- partial hibernation at shutdown; ' +
            'dual-boot/update caveats, Restart unaffected)') -f $state))
    }
    $entries = @($Audit.startup_entries)
    $enabled = @($entries | Where-Object { $_.enabled })
    [void]$lines.Add('')
    [void]$lines.Add("Startup entries: $($enabled.Count) enabled " +
        "of $($entries.Count)")
    foreach ($entry in $entries) {
        $mark = if ($entry.enabled) { 'on ' } else { 'off' }
        $ram = ''
        if ($entry.running -and $entry.ram_mb -gt 0) {
            $ram = " $($entry.ram_mb) MB"
        }
        [void]$lines.Add(("  [{0}] {1} ({2}/{3}){4} -- {5}" -f `
            $mark, $entry.name, $entry.category, $entry.verdict,
            $ram, $entry.why))
    }
    $plan = @(Get-WTBootPlan -Audit $Audit)
    [void]$lines.Add('')
    if ($plan.Count -gt 0) {
        [void]$lines.Add('Recommendations (ranked by resident ' +
            'RAM; impact is an estimate):')
        foreach ($item in $plan) {
            [void]$lines.Add(("  - {0}: {1} -- {2}" -f `
                $item.action, $item.target, $item.evidence))
            if ($item.guidance) {
                [void]$lines.Add("      $($item.guidance)")
            }
        }
    } else {
        [void]$lines.Add('No autostart changes recommended.')
    }
    $leftAlone = @($enabled | Where-Object {
        $_.verdict -in @('protected', 'caution', 'leave') } |
        ForEach-Object { $_.name })
    if ($leftAlone.Count -gt 0) {
        [void]$lines.Add('Left alone on purpose: ' +
            ($leftAlone -join ', '))
    }
    ($lines -join "`n")
}
