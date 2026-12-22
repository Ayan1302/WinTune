# WinTune: process census + honest reduction plan.
# PS 5.1 + PS 7 compatible. Standalone: auto-loads lib/Common.ps1.
#
# Honest framing, because it matters more than any tweak here:
# 230-270 processes is NORMAL on modern Windows. Since Windows 10,
# services that used to share a handful of svchost.exe hosts are split
# into per-service svchost instances (isolation: one crashing service
# no longer takes its neighbours down), and every browser / Electron
# app (Discord, Spotify, Steam, VS Code...) runs one process per tab,
# renderer, GPU, network service and utility. A big count is mostly
# architecture, not bloat. The count is not the metric: idle CPU,
# idle RAM, and specific named offenders are. Chasing a low number
# (the "only 40 processes!" debloat screenshots) means breaking
# Windows servicing, search, audio, drivers or security for a
# screenshot, and the machine gets worse, not faster.
#
# So this module never disables Windows services, never terminates
# system processes, and contains no process-terminating or
# service-changing cmdlet at all (tests/Processes.Tests.ps1 asserts
# that statically). The only mutation available is removing a
# non-protected app's own logon Run-key value, journal-first with
# undo -- the same thing Task Manager's Startup tab does, with a
# paper trail. Everything else is guidance to use the app's own
# settings. A protected list (below) is enforced in code at every
# layer: categorisation, plan generation, apply, and undo.
#
# Categories (naming follows wintune_next/idle.py, extended):
#   essential         OS / security / shell. Sized, never touched.
#   driver-hardware   Lenovo/Vantage, NVIDIA, Realtek, Intel, AMD,
#                     Logitech etc. Leave alone; it runs your hardware.
#   user-chosen       Apps you installed and presumably want.
#   background-helper Updaters, tray icons, crash handlers, WebView.
#   bloat-candidate   Prelaunchers, "optimizers", telemetry, trialware.
#   unknown           Identify publisher/path before deciding.
#                     Unknown is not a synonym for bloat.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue) -or
        -not (Get-Command Write-WTAtomicJson -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

# ---------------------------------------------------------------------------
# Protected list: never categorised as reducible, never planned,
# never applied against, never restored over. Enforced in code, not
# just in advice. Names are process names without .exe.
# ---------------------------------------------------------------------------

$script:WTProtectedProcesses = @(
    # Kernel / session / core OS
    'System', 'System Idle Process', 'Idle', 'Secure System',
    'Registry', 'Memory Compression', 'smss', 'csrss', 'wininit',
    'winlogon', 'services', 'lsass', 'lsaiso', 'svchost', 'dwm',
    'fontdrvhost', 'sihost', 'taskhostw', 'ctfmon', 'audiodg',
    'conhost', 'dllhost', 'WUDFHost', 'dasHost', 'WmiPrvSE',
    'WmiApSrv', 'AggregatorHost', 'SgrmBroker', 'smartscreen',
    'consent', 'LogonUI', 'userinit', 'LockApp', 'NgcIso',
    'CredentialUIBroker', 'BackgroundTaskHost',
    # Shell / desktop experience
    'explorer', 'RuntimeBroker', 'StartMenuExperienceHost',
    'ShellExperienceHost', 'TextInputHost', 'SearchHost',
    'ApplicationFrameHost', 'SystemSettings', 'GameBar',
    'GameBarFTServer',
    # Security: Defender and friends are untouchable, full stop
    'MsMpEng', 'MsMpEngCP', 'NisSrv', 'MpDefenderCoreService',
    'SecurityHealthService', 'SecurityHealthSystray', 'mssense',
    # Servicing / Windows Update / search / print: disabling these
    # breaks updates, indexing and printing for no measurable gain
    'TrustedInstaller', 'TiWorker', 'spoolsv', 'SearchIndexer',
    'SearchProtocolHost', 'SearchFilterHost', 'MusNotification',
    'UsoClient', 'wuauclt', 'vssvc', 'msdtc'
)

function ConvertTo-WTProcessBaseName {
    <# .SYNOPSIS Normalise a process/exe name: strip path + .exe. #>
    param([string]$Name)
    if (-not $Name) { return '' }
    $base = ($Name -split '[\\/]')[-1].Trim()
    if ($base -match '(?i)\.exe$') { $base = $base -replace '(?i)\.exe$', '' }
    return $base
}

function Test-WTProcessProtected {
    <# .SYNOPSIS $true if the name is on the protected list
       (case-insensitive, .exe suffix tolerated). #>
    param([Parameter(Mandatory)][string]$Name)
    $base = ConvertTo-WTProcessBaseName $Name
    foreach ($protected in $script:WTProtectedProcesses) {
        if ($base -ieq $protected) { return $true }
    }
    return $false
}

function Test-WTProcessServiceLike {
    <# .SYNOPSIS $true for service-hosting process names. Plan
       generation excludes these entirely: this module does not
       disable services, and a Run-key edit is the wrong tool for a
       service anyway (use the app's own settings). #>
    param([Parameter(Mandatory)][string]$Name)
    $base = (ConvertTo-WTProcessBaseName $Name).ToLowerInvariant()
    if ($base -match '(service|svc)\d*$') { return $true }
    $known = @('officeclicktorun', 'armsvc', 'gupdate', 'gupdatem',
               'mozillamaintenance', 'googleupdateservice',
               'microsoftedgeelevationsservice', 'adobeupdateservice')
    return ($known -contains $base)
}

# ---------------------------------------------------------------------------
# Categorisation (pure, unit-tested)
# ---------------------------------------------------------------------------

function Get-WTProcessCategory {
    <# .SYNOPSIS Categorise one process group.
       Returns essential | driver-hardware | user-chosen |
       background-helper | bloat-candidate | unknown.
       Order is deliberate: protected first (always essential, even
       if a publisher/path hint disagrees), then bloat/helper name
       patterns (so "LenovoUpdater" is a helper, not driver), then
       driver names, then known user apps, then publisher hints,
       then Microsoft/Windows-path as essential (idle.py rule: an
       unrecognised OS component is essential, not bloat). #>
    param(
        [Parameter(Mandatory)][string]$Name,
        [string]$Publisher,
        [string]$Path
    )
    $n = (ConvertTo-WTProcessBaseName $Name).ToLowerInvariant()
    $pub = if ($Publisher) { $Publisher.ToLowerInvariant() } else { '' }
    $p = if ($Path) { $Path.ToLowerInvariant() } else { '' }
    if (-not $n) { return 'unknown' }

    if (Test-WTProcessProtected $n) { return 'essential' }

    # Bloat candidates: prelaunchers, placebo "optimizers/cleaners",
    # telemetry/analytics, trialware, forced widgets. Note third-party
    # antivirus is deliberately NOT here: security software is the
    # user's choice to keep or uninstall properly, never ours to
    # label bloat and switch off.
    $bloatPatterns = @('*prelaunch*', '*optimizer*', '*optimiser*',
        '*cleaner*', '*telemetry*', '*analytics*', '*adobe*genuine*',
        'officeclicktorun', '*wildtangent*', 'widgets',
        'widgetservice', 'phoneexperiencehost', 'yourphone',
        '*boost*')
    foreach ($pattern in $bloatPatterns) {
        if ($n -like $pattern) { return 'bloat-candidate' }
    }

    # Background helpers: updaters, tray icons, crash handlers,
    # embedded WebView runtimes. Useful occasionally, earn nothing
    # sitting resident from logon.
    $helperPatterns = @('*updater*', '*update*', '*tray*', '*helper*',
        '*crashpad*', '*crashhandler*', 'msedgewebview2',
        '*webview2*', 'update', 'steamwebhelper')
    foreach ($pattern in $helperPatterns) {
        if ($n -like $pattern) { return 'background-helper' }
    }

    # Driver / hardware vendors, by process name.
    $driverPatterns = @('lenovo*', '*vantage*', 'nvidia*',
        'nvcontainer', 'nvdisplay*', 'realtek*', 'rtk*', 'ravcpl*',
        'intel*', 'igfx*', 'igcc*', 'amd*', 'atieclxx', 'atiesrxx',
        'radeon*', 'logitech*', 'logi*', 'lghub*', 'ghub', 'lcore')
    foreach ($pattern in $driverPatterns) {
        if ($n -like $pattern) { return 'driver-hardware' }
    }

    # Known user-chosen apps (idle.py hints, extended). Respected:
    # sized and, at most, offered their own autostart setting.
    $userExact = @('discord', 'spotify', 'steam', 'cs2', 'valorant',
        'onedrive', 'chrome', 'googlechrome', 'msedge', 'firefox',
        'brave', 'arc', 'code', 'cursor', 'whatsapp', 'telegram',
        'signal', 'slack', 'ms-teams', 'teams', 'obs64', 'obs32',
        'vlc', 'windowsterminal', 'notion', 'obsidian')
    if ($userExact -contains $n) { return 'user-chosen' }
    $userPatterns = @('discord*', 'spotify*', 'riotclient*',
        'whatsapp*', 'opera*', 'claude*', 'telegram*', 'slack*',
        'zoom*', 'wallpaper*', 'notion*', 'obsidian*')
    foreach ($pattern in $userPatterns) {
        if ($n -like $pattern) { return 'user-chosen' }
    }

    # Publisher hints: a hardware vendor's unrecognised process is
    # driver support until proven otherwise.
    $driverPublishers = @('lenovo', 'nvidia', 'realtek', 'intel',
        'advanced micro devices', 'amd', 'logitech')
    foreach ($vendor in $driverPublishers) {
        if ($pub -like "*$vendor*") { return 'driver-hardware' }
    }

    # Microsoft publisher or a Windows system path: OS component we
    # do not recognise by name. Essential, per idle.py -- the safe
    # default is to leave Windows alone, not to call it bloat.
    if ($pub -like 'microsoft*' -or $p -like '*\windows\system32\*' -or
            $p -like '*\windows\syswow64\*') {
        return 'essential'
    }

    return 'unknown'
}

function Get-WTProcessAppGuidance {
    <# .SYNOPSIS Per-app guidance string, or $null. The preferred
       fix for a user-chosen app is always its own setting: it
       survives updates and the app will not just re-add itself. #>
    param([Parameter(Mandatory)][string]$Name)
    $n = (ConvertTo-WTProcessBaseName $Name).ToLowerInvariant()
    switch -Wildcard ($n) {
        'discord*'  { return 'Discord: Settings > Windows Settings > turn off "Open Discord" (and minimise-to-tray if you close it before ranked).' }
        'spotify*'  { return 'Spotify: Settings > Startup and window behaviour > "Open Spotify automatically" = No.' }
        'steam'     { return 'Steam: Settings > Interface > turn off "Run Steam when my computer starts"; close it fully before ranked if it is updating.' }
        'chrome'    { return 'Chrome: Settings > System > turn off "Continue running background apps when Google Chrome is closed"; use Memory Saver for tabs.' }
        'googlechrome' { return 'Chrome: Settings > System > turn off "Continue running background apps when Google Chrome is closed"; use Memory Saver for tabs.' }
        'msedge'    { return 'Edge: Settings > System and performance > turn off "Startup boost" and "Continue running background extensions and apps when Microsoft Edge is closed".' }
        'brave'     { return 'Brave: Settings > System > turn off "Continue running background apps when Brave is closed".' }
        'firefox'   { return 'Firefox: it has no background mode by default; close it before ranked and let tab unloading handle idle tabs.' }
        'opera*'    { return 'Opera: Settings > System > turn off running in the background when closed, if present in your build.' }
        'riotclient*' { return 'Riot Client: tray icon / Settings > turn off launch at Windows startup; it only needs to run when you play.' }
        'onedrive'  { return 'OneDrive: Settings > General > "Start OneDrive when I sign in to Windows" -- only turn this off if you do not use OneDrive sync.' }
        'ms-teams'  { return 'Teams: Settings > General > turn off "Auto-start application" if you do not need it at logon.' }
        'teams'     { return 'Teams: Settings > General > turn off "Auto-start application" if you do not need it at logon.' }
        'slack*'    { return 'Slack: Preferences > Advanced > turn off launch on login, if you do not need it at logon.' }
        'whatsapp*' { return 'WhatsApp: Settings > General > turn off start at login, if present in your build.' }
        'telegram*' { return 'Telegram: Settings > Advanced > turn off "Launch at system startup" / start minimised.' }
        '*updater*' { return 'Updater: prefer the app''s own update setting (check manually, e.g. weekly) over a resident updater. Never disable browser or security updates themselves.' }
        '*update*'  { return 'Updater: prefer the app''s own update setting (check manually, e.g. weekly) over a resident updater. Never disable browser or security updates themselves.' }
        default     { return $null }
    }
}

# ---------------------------------------------------------------------------
# Census: pure grouping over rows, then a read-only live gather
# ---------------------------------------------------------------------------

function Get-WTRowValue {
    # First non-null of several field spellings, hashtable or object.
    param($Row, [string[]]$Names, $Default = $null)
    foreach ($name in $Names) {
        $value = Get-WTOpt $Row $name $null
        if ($null -ne $value) { return $value }
    }
    return $Default
}

function Group-WTProcessRows {
    <# .SYNOPSIS Pure grouping: rows -> per-name groups, largest
       working set first. Row fields: name, working_set_mb,
       private_mb, cpu_seconds, path, publisher (aliases tolerated).
       This is the testable core; the live census feeds it rows. #>
    param([object[]]$Rows = @())
    $groups = @{}
    foreach ($row in @($Rows)) {
        if ($null -eq $row) { continue }
        $name = ConvertTo-WTProcessBaseName `
            ([string](Get-WTRowValue $row @('name', 'Name', 'process_name') ''))
        if (-not $name) { continue }
        $key = $name.ToLowerInvariant()
        if (-not $groups.ContainsKey($key)) {
            $groups[$key] = [ordered]@{
                name = $name; instances = 0
                working_set_mb = 0.0; private_mb = 0.0
                cpu_seconds = 0.0; category = 'unknown'
                protected = (Test-WTProcessProtected $name)
                path = $null; publisher = $null
            }
        }
        $group = $groups[$key]
        $group.instances++
        $group.working_set_mb += [double](Get-WTRowValue $row `
            @('working_set_mb', 'WorkingSetMB', 'ram_mb') 0)
        $group.private_mb += [double](Get-WTRowValue $row `
            @('private_mb', 'PrivateMB') 0)
        $group.cpu_seconds += [double](Get-WTRowValue $row `
            @('cpu_seconds', 'CpuSeconds', 'cpu') 0)
        if (-not $group.path) {
            $group.path = Get-WTRowValue $row @('path', 'Path') $null
        }
        if (-not $group.publisher) {
            $group.publisher = Get-WTRowValue $row `
                @('publisher', 'Publisher') $null
        }
    }
    $sorted = @($groups.Values | Sort-Object {
        $_.working_set_mb } -Descending)
    foreach ($group in $sorted) {
        $group.working_set_mb = [math]::Round($group.working_set_mb, 1)
        $group.private_mb = [math]::Round($group.private_mb, 1)
        $group.cpu_seconds = [math]::Round($group.cpu_seconds, 1)
        $group.category = Get-WTProcessCategory -Name $group.name `
            -Publisher ([string]$group.publisher) `
            -Path ([string]$group.path)
        # Belt and braces: protected is essential even if the
        # category rules above ever change.
        if ($group.protected) { $group.category = 'essential' }
    }
    @($sorted)
}

function Get-WTStartupTargetName {
    <# .SYNOPSIS Which process group a startup entry launches.
       Handles quoted exe paths and Squirrel-style
       "Update.exe --processStart Discord.exe" (the app is Discord,
       not the updater shim). $null when no exe is named. Pure. #>
    param($Entry)
    $command = [string](Get-WTRowValue $Entry @('Command', 'command') '')
    if (-not $command) { return $null }
    $m = [regex]::Match($command,
        '--processStart\s+"?([^"\\/]+)\.exe\b', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value }
    $m = [regex]::Match($command, '([^"\\/]+)\.exe\b', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Get-WTProcessCensusFromRows {
    <# .SYNOPSIS Pure census assembly from rows + startup entries.
       Schema: { total_processes, groups, by_category,
       svchost_instances, autostart_groups } where by_category maps
       each of the six categories to { category, groups, instances,
       ram_mb } and autostart_groups lists group names matched to an
       enabled startup entry. #>
    param([object[]]$Rows = @(), [object[]]$StartupEntries = @())
    $groups = @(Group-WTProcessRows -Rows $Rows)
    $total = 0
    foreach ($group in $groups) { $total += $group.instances }

    $byCategory = [ordered]@{}
    foreach ($category in @('essential', 'driver-hardware',
            'user-chosen', 'background-helper', 'bloat-candidate',
            'unknown')) {
        $byCategory[$category] = [ordered]@{
            category = $category; groups = 0; instances = 0
            ram_mb = 0.0
        }
    }
    foreach ($group in $groups) {
        $bucket = $byCategory[$group.category]
        $bucket.groups++
        $bucket.instances += $group.instances
        $bucket.ram_mb += $group.working_set_mb
    }
    foreach ($category in @($byCategory.Keys)) {
        $byCategory[$category].ram_mb =
            [math]::Round($byCategory[$category].ram_mb, 1)
    }

    $svchostInstances = 0
    foreach ($group in $groups) {
        if ($group.name -ieq 'svchost') {
            $svchostInstances = $group.instances
        }
    }

    # Startup linkage: enabled entries only -- a disabled entry is
    # not autostarting anything, however heavy the running group is.
    $groupByKey = @{}
    foreach ($group in $groups) {
        $groupByKey[$group.name.ToLowerInvariant()] = $group.name
    }
    $autostart = New-Object System.Collections.ArrayList
    foreach ($entry in @($StartupEntries)) {
        if ($null -eq $entry) { continue }
        $enabled = Get-WTRowValue $entry @('Enabled', 'enabled') $true
        if ($enabled -eq $false) { continue }
        $candidates = @()
        $target = Get-WTStartupTargetName $entry
        if ($target) { $candidates += $target }
        $entryName = [string](Get-WTRowValue $entry @('Name', 'name') '')
        if ($entryName) { $candidates += $entryName }
        foreach ($candidate in $candidates) {
            $key = (ConvertTo-WTProcessBaseName $candidate).ToLowerInvariant()
            if ($groupByKey.ContainsKey($key) -and
                    -not $autostart.Contains($groupByKey[$key])) {
                [void]$autostart.Add($groupByKey[$key])
                break
            }
        }
    }

    [ordered]@{
        total_processes = $total
        groups = $groups
        by_category = $byCategory
        svchost_instances = $svchostInstances
        autostart_groups = @($autostart)
    }
}

function Get-WTProcessCensus {
    <# .SYNOPSIS Read-only live census. Get-Process is the count of
       record; CIM (Win32_Process paths) is an optional, guarded
       fill-in for paths access-denied to us, and publisher comes
       from file version info where readable. A process exiting
       mid-scan is skipped, never an error. Nothing is changed. #>
    $cimPaths = @{}
    try {
        foreach ($cim in @(Get-CimInstance Win32_Process `
                -ErrorAction SilentlyContinue)) {
            if ($cim.ExecutablePath) {
                $cimPaths[[int]$cim.ProcessId] = [string]$cim.ExecutablePath
            }
        }
    } catch { }

    $publisherByPath = @{}
    $rows = @()
    foreach ($proc in @(Get-Process -ErrorAction SilentlyContinue)) {
        try {
            $path = $null
            try { $path = [string]$proc.Path } catch { $path = $null }
            if (-not $path -and $cimPaths.ContainsKey([int]$proc.Id)) {
                $path = $cimPaths[[int]$proc.Id]
            }
            $publisher = $null
            if ($path) {
                if ($publisherByPath.ContainsKey($path)) {
                    $publisher = $publisherByPath[$path]
                } else {
                    try {
                        $publisher = [string](Get-Item -LiteralPath $path `
                            -ErrorAction SilentlyContinue).VersionInfo.CompanyName
                    } catch { $publisher = $null }
                    $publisherByPath[$path] = $publisher
                }
            }
            $cpuSeconds = 0.0
            try {
                $cpuSeconds = [double]$proc.TotalProcessorTime.TotalSeconds
            } catch { $cpuSeconds = 0.0 }
            $rows += [ordered]@{
                name = [string]$proc.ProcessName
                working_set_mb = $proc.WorkingSet64 / 1MB
                private_mb = $proc.PrivateMemorySize64 / 1MB
                cpu_seconds = $cpuSeconds
                path = $path
                publisher = $publisher
            }
        } catch { continue }
    }

    $startupEntries = @()
    try {
        if (Get-Command Get-WTStartupEntries -ErrorAction SilentlyContinue) {
            $startupEntries = @(Get-WTStartupEntries)
        }
    } catch { $startupEntries = @() }

    Get-WTProcessCensusFromRows -Rows $rows `
        -StartupEntries $startupEntries
}

# ---------------------------------------------------------------------------
# Honest target maths (pure)
# ---------------------------------------------------------------------------

function Get-WTProcessReductionEstimate {
    <# .SYNOPSIS Floor vs reducible, from a census. The floor
       (essential + driver-hardware) is untouchable. Reducible is
       the union of bloat-candidate groups and non-protected,
       non-essential, non-driver autostart groups -- an upper bound,
       not a goal: some of those apps you want, and a browser you
       open anyway saves nothing by not autostarting. Pure. #>
    param([Parameter(Mandatory)]$Census)
    $groups = @(Get-WTOpt $Census 'groups' @())
    $autostart = @(Get-WTOpt $Census 'autostart_groups' @())
    $autostartKeys = @{}
    foreach ($name in $autostart) {
        $autostartKeys[([string]$name).ToLowerInvariant()] = $true
    }
    $floorInstances = 0; $floorRam = 0.0
    $reducibleInstances = 0; $reducibleRam = 0.0
    $reducibleGroups = @()
    foreach ($group in $groups) {
        $name = [string](Get-WTOpt $group 'name' '')
        $category = [string](Get-WTOpt $group 'category' 'unknown')
        $instances = [int](Get-WTOpt $group 'instances' 0)
        $ram = [double](Get-WTOpt $group 'working_set_mb' 0)
        if ($category -in @('essential', 'driver-hardware') -or
                (Test-WTProcessProtected $name)) {
            $floorInstances += $instances
            $floorRam += $ram
            continue
        }
        # Service-like and unknown groups are never counted as
        # reducible: the plan will not touch them, so the estimate
        # must not promise savings from them either.
        if ((Test-WTProcessServiceLike $name) -or
                $category -eq 'unknown') { continue }
        if ($category -eq 'bloat-candidate' -or
                $autostartKeys.ContainsKey($name.ToLowerInvariant())) {
            $reducibleInstances += $instances
            $reducibleRam += $ram
            $reducibleGroups += $name
        }
    }
    $total = [int](Get-WTOpt $Census 'total_processes' 0)
    [pscustomobject][ordered]@{
        total_processes = $total
        floor_instances = $floorInstances
        floor_ram_mb = [math]::Round($floorRam, 1)
        reducible_instances = $reducibleInstances
        reducible_ram_mb = [math]::Round($reducibleRam, 1)
        reducible_groups = $reducibleGroups
        # Even removing every reducible group (unrealistic: some are
        # wanted apps) cannot go below this. Half of reducible is a
        # sane, honest expectation for autostart/helper tidying.
        absolute_floor_total = $total - $reducibleInstances
        realistic_total = $total -
            [int][math]::Ceiling($reducibleInstances / 2)
    }
}

function Invoke-WTProcesses {
    <# .SYNOPSIS `processes` command: friendly census summary with
       honest framing + JSON export. Read-only. Exports to
       data\process-census.json by default; -ExportJson '' prints
       only (same convention as Invoke-WTMemory). #>
    param([string]$ExportJson = (Join-Path (Get-WTPath 'data') 'process-census.json'))
    $census = Get-WTProcessCensus
    $estimate = Get-WTProcessReductionEstimate -Census $census

    Write-Host '=== Process census (read-only) ==='
    Write-Host ("Total: {0} processes in {1} groups." -f `
        $census.total_processes, @($census.groups).Count)
    Write-Host 'That count is normal on modern Windows: 200-300 at idle'
    Write-Host 'is typical. Since Windows 10 each service gets its own'
    Write-Host 'svchost instance instead of sharing one host, and every'
    Write-Host 'browser/Electron app runs a process per tab/renderer/'
    Write-Host 'utility. The count is not the metric -- idle CPU/RAM and'
    Write-Host 'specific offenders are. A "40 processes" screenshot means'
    Write-Host 'someone broke servicing/search/audio/security, not that'
    Write-Host 'the PC got faster.'
    Write-Host ''
    Write-Host ("svchost: {0} instances. That is per-service splitting" -f `
        $census.svchost_instances)
    Write-Host 'working as designed (one service crashing cannot take its'
    Write-Host 'neighbours down). They are protected here and never planned'
    Write-Host 'against; do not chase this number.'
    $multiNames = @('chrome', 'googlechrome', 'msedge', 'firefox',
        'brave', 'opera', 'discord', 'spotify', 'steam', 'code',
        'slack', 'ms-teams', 'teams', 'whatsapp', 'telegram',
        'riotclientservices', 'msedgewebview2')
    $multi = @($census.groups | Where-Object {
        $multiNames -contains $_.name.ToLowerInvariant() -and
        $_.instances -gt 1 })
    if ($multi.Count -gt 0) {
        Write-Host 'Browser/Electron multi-process groups (normal architecture,'
        Write-Host 'one process per tab/renderer/GPU/utility):'
        foreach ($group in $multi) {
            Write-Host ("  {0,-24} x{1,-3} {2,8} MB working set" -f `
                $group.name, $group.instances, $group.working_set_mb)
        }
    }
    Write-Host ''
    Write-Host 'By category:'
    foreach ($category in @($census.by_category.Keys)) {
        $bucket = $census.by_category[$category]
        Write-Host ("  {0,-18} {1,3} groups  {2,4} instances  {3,9} MB" -f `
            $category, $bucket.groups, $bucket.instances, $bucket.ram_mb)
    }
    Write-Host ''
    Write-Host 'Top groups by working set:'
    foreach ($group in @($census.groups | Select-Object -First 10)) {
        Write-Host ("  {0,-28} x{1,-3} {2,8} MB  [{3}]" -f `
            $group.name, $group.instances, $group.working_set_mb,
            $group.category)
    }
    if (@($census.autostart_groups).Count -gt 0) {
        Write-Host ("Autostart-linked groups: {0}" -f `
            ($census.autostart_groups -join ', '))
    } else {
        Write-Host 'Autostart-linked groups: none matched.'
    }
    Write-Host ''
    Write-Host 'Realistic target, honestly:'
    Write-Host ("  Untouchable floor (essential + driver/hardware): {0} instances, {1} MB." -f `
        $estimate.floor_instances, $estimate.floor_ram_mb)
    Write-Host ("  Reducible upper bound (bloat + autostart helpers): {0} instances, {1} MB." -f `
        $estimate.reducible_instances, $estimate.reducible_ram_mb)
    Write-Host ("  Removing ALL of that (you will not want to) lands at {0};" -f `
        $estimate.absolute_floor_total)
    Write-Host ("  tidying autostart/helpers realistically lands near {0}." -f `
        $estimate.realistic_total)
    Write-Host '  Judge success by idle CPU/RAM and a quieter logon, not by'
    Write-Host '  hitting a process-count number.'
    Write-Host ''
    Write-Host 'Next step (dry-run plan, changes nothing):'
    Write-Host '  Get-WTProcessReductionPlan | Format-Table action, target, expected_saving'
    if ($ExportJson) {
        $parent = Split-Path $ExportJson -Parent
        if ($parent -and -not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        $census | ConvertTo-Json -Depth 6 |
            Set-Content -Path $ExportJson -Encoding UTF8
        Write-Host "Census exported to $ExportJson"
    }
    $census
}

# ---------------------------------------------------------------------------
# Reduction plan (dry-run objects; generation changes nothing)
# ---------------------------------------------------------------------------

function Get-WTProcessReductionPlan {
    <# .SYNOPSIS Dry-run plan from a census. Actions:
       disable-autostart | delay-autostart | app-setting |
       game-mode-close. Only non-protected autostart / helper /
       user-chosen / bloat groups are ever planned; essential,
       driver-hardware, unknown, protected and service-like groups
       are excluded by re-checking the name here, not by trusting
       the census category. Never a service change, never a
       termination: disable/delay mean the app's own Run-key value,
       app-setting/game-mode are guidance for you, not executed.
       Pass -Census/-StartupEntries for testing; defaults are live. #>
    param($Census, [object[]]$StartupEntries)
    if (-not $Census) { $Census = Get-WTProcessCensus }
    if ($null -eq $StartupEntries) {
        $StartupEntries = @()
        try {
            if (Get-Command Get-WTStartupEntries -ErrorAction SilentlyContinue) {
                $StartupEntries = @(Get-WTStartupEntries)
            }
        } catch { $StartupEntries = @() }
    }

    # Enabled startup entry per group name (first match wins).
    $entryByGroup = @{}
    foreach ($entry in @($StartupEntries)) {
        if ($null -eq $entry) { continue }
        if ((Get-WTRowValue $entry @('Enabled', 'enabled') $true) -eq $false) {
            continue
        }
        $candidates = @()
        $target = Get-WTStartupTargetName $entry
        if ($target) { $candidates += $target }
        $entryName = [string](Get-WTRowValue $entry @('Name', 'name') '')
        if ($entryName) { $candidates += $entryName }
        foreach ($candidate in $candidates) {
            $key = (ConvertTo-WTProcessBaseName $candidate).ToLowerInvariant()
            if (-not $entryByGroup.ContainsKey($key)) {
                $entryByGroup[$key] = $entry
            }
        }
    }

    $plan = @()
    foreach ($group in @(Get-WTOpt $Census 'groups' @())) {
        $name = [string](Get-WTOpt $group 'name' '')
        if (-not $name) { continue }
        $category = [string](Get-WTOpt $group 'category' 'unknown')
        $instances = [int](Get-WTOpt $group 'instances' 0)
        $ram = [double](Get-WTOpt $group 'working_set_mb' 0)

        # Hard exclusions, re-checked from the name itself.
        if (Test-WTProcessProtected $name) { continue }
        if (Test-WTProcessServiceLike $name) { continue }
        if ($category -in @('essential', 'driver-hardware', 'unknown')) {
            continue
        }

        $entry = $null
        $key = $name.ToLowerInvariant()
        if ($entryByGroup.ContainsKey($key)) { $entry = $entryByGroup[$key] }
        $isAutostart = ($null -ne $entry)
        $guidance = Get-WTProcessAppGuidance -Name $name
        $saving = (("~{0} instance(s), ~{1} MB working set at census " +
            'time (only saved while the app stays closed; Windows ' +
            'reclaims RAM on demand anyway)') -f $instances, $ram)
        $evidenceBase = (("{0}: {1} instance(s), {2} MB working set, " +
            'category {3}') -f $name, $instances, $ram, $category)

        $action = $null; $evidence = $null
        $risk = 'low'; $reversibility = $null
        if ($isAutostart -and $guidance -and
                $category -eq 'user-chosen') {
            # Wanted app: its own toggle beats a registry edit.
            $action = 'app-setting'
            $evidence = "$evidenceBase, autostarts at logon. $guidance"
            $reversibility = 'Toggle the same app setting back on.'
        } elseif ($isAutostart -and $category -eq 'bloat-candidate') {
            $action = 'disable-autostart'
            $evidence = "$evidenceBase, autostarts at logon and earns nothing at idle."
            $reversibility = 'Undo-WTProcessReduction from the journal, or re-enable in Task Manager > Startup apps.'
        } elseif ($isAutostart -and $category -eq 'background-helper') {
            # Updaters/helpers are occasionally useful: delay the
            # logon launch rather than banishing the app. Apply
            # backs up and removes the Run value and prints how to
            # add a truly delayed Task Scheduler launch; it does
            # not silently pretend a delay was created.
            $action = 'delay-autostart'
            $evidence = "$evidenceBase, autostarts at logon. $guidance"
            $reversibility = 'Undo-WTProcessReduction from the journal restores the exact Run value.'
        } elseif ($isAutostart -and $category -eq 'user-chosen') {
            $action = 'disable-autostart'
            $evidence = "$evidenceBase, autostarts at logon; launch it when you want it instead."
            $reversibility = 'Undo-WTProcessReduction from the journal, or re-enable in Task Manager > Startup apps.'
        } elseif ($category -eq 'user-chosen' -and $guidance -and
                $name.ToLowerInvariant() -in @('chrome', 'googlechrome',
                    'msedge', 'brave', 'opera', 'firefox')) {
            $action = 'app-setting'
            $evidence = "$evidenceBase. $guidance"
            $reversibility = 'Toggle the same browser setting back on.'
        } elseif ($category -eq 'user-chosen' -and $ram -ge 300) {
            $action = 'game-mode-close'
            $evidence = "$evidenceBase, heavy while resident. Close it before ranked (or add it to your Game Mode close list); nothing here closes it for you."
            if ($guidance) { $evidence += " $guidance" }
            $reversibility = 'Reopen the app; no state was changed.'
        } elseif ($category -eq 'background-helper' -and $guidance) {
            $action = 'app-setting'
            $evidence = "$evidenceBase. $guidance"
            $reversibility = 'Toggle the same app setting back on.'
        } else {
            continue
        }

        # disable/delay are only executable against a Run-key entry.
        # A Startup-folder shortcut becomes guidance instead: this
        # module does not delete shortcuts.
        $startupName = $null; $startupSource = $null; $command = $null
        if ($entry) {
            $startupName = [string](Get-WTRowValue $entry @('Name', 'name') '')
            $startupSource = [string](Get-WTRowValue $entry @('Source', 'source') '')
            $command = [string](Get-WTRowValue $entry @('Command', 'command') '')
        }
        if ($action -in @('disable-autostart', 'delay-autostart') -and
                $startupSource -notlike 'Registry*') {
            $action = 'app-setting'
            $evidence += ' Autostart is via the Startup folder, not a Run key: remove/disable that shortcut in Task Manager > Startup apps yourself.'
            $reversibility = 'Re-enable in Task Manager > Startup apps.'
        }

        $plan += [pscustomobject][ordered]@{
            action = $action
            target = $name
            evidence = $evidence
            expected_saving = $saving
            risk = $risk
            reversibility = $reversibility
            category = $category
            instances = $instances
            ram_mb = $ram
            startup_name = $startupName
            startup_source = $startupSource
            command = $command
            guidance = $guidance
        }
    }
    @($plan | Sort-Object ram_mb -Descending)
}

# ---------------------------------------------------------------------------
# Apply / undo: Run-key values only, journal-first, protected refused
# ---------------------------------------------------------------------------

$script:WTRunKeyBySource = @{
    'Registry (user)'            = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    'Registry (machine)'         = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run'
    'Registry (machine, 32-bit)' = 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
}

function Get-WTRunKeyValue {
    # Current Run value data, or $null when key/value is absent.
    param([string]$KeyPath, [string]$ValueName)
    if (-not (Test-Path $KeyPath)) { return $null }
    $props = Get-ItemProperty -Path $KeyPath -ErrorAction SilentlyContinue
    if ($props -and ($props.PSObject.Properties.Name -contains $ValueName)) {
        return [string]$props.$ValueName
    }
    return $null
}

function Invoke-WTProcessReductionPlan {
    <# .SYNOPSIS Execute a reduction plan, dry-run by default.
       -Apply handles ONLY disable/delay-autostart, and only as a
       journal-first backup + removal of the app's own Run-key
       value (verified after removal, undo command printed).
       app-setting / game-mode-close items are printed as guidance
       and never executed. Protected, service-like, unknown-action
       and mismatched targets are refused even if a hand-made plan
       contains them. The Run key is derived from the plan's
       startup_source allowlist, never trusted from the plan. #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Plan,
        [switch]$Apply
    )
    $executable = @()
    foreach ($item in @($Plan)) {
        if ($null -eq $item) { continue }
        $action = [string](Get-WTOpt $item 'action' '')
        $target = [string](Get-WTOpt $item 'target' '')
        if ($action -notin @('disable-autostart', 'delay-autostart',
                'app-setting', 'game-mode-close')) {
            Write-Host "REFUSED: unknown action '$action' for '$target'."
            continue
        }
        if (-not $target -or (Test-WTProcessProtected $target) -or
                (Test-WTProcessServiceLike $target)) {
            Write-Host "REFUSED: '$target' is protected or service-like; never planned against."
            continue
        }
        if ($action -in @('app-setting', 'game-mode-close')) {
            Write-Host ("[guidance] {0} ({1}): {2}" -f $target, $action,
                [string](Get-WTOpt $item 'evidence' ''))
            continue
        }
        $source = [string](Get-WTOpt $item 'startup_source' '')
        $startupName = [string](Get-WTOpt $item 'startup_name' '')
        if (-not $script:WTRunKeyBySource.ContainsKey($source) -or
                -not $startupName -or
                (Test-WTProcessProtected $startupName)) {
            Write-Host "REFUSED: '$target' has no allowlisted Run-key startup entry (source '$source')."
            continue
        }
        $keyPath = $script:WTRunKeyBySource[$source]
        $current = Get-WTRunKeyValue -KeyPath $keyPath `
            -ValueName $startupName
        if ($null -eq $current) {
            Write-Host "[skip] $target`: Run value '$startupName' not present in $keyPath (already disabled?)."
            continue
        }
        # The value being removed must actually launch the target
        # (or be named for it): a plan may not point a benign target
        # name at somebody else's Run value.
        $launched = Get-WTStartupTargetName `
            ([pscustomobject]@{ Command = $current })
        if (($launched -and (Test-WTProcessProtected $launched)) -or
                ($startupName -ine $target -and $launched -ine $target)) {
            Write-Host "REFUSED: Run value '$startupName' launches '$launched', not '$target'."
            continue
        }
        $executable += [ordered]@{
            action = $action; target = $target; key_path = $keyPath
            value_name = $startupName; value_data = $current
            removed = $false
        }
        $verb = if ($action -eq 'delay-autostart') {
            'delay (back up + remove logon Run value; see note below)'
        } else { 'disable (back up + remove logon Run value)' }
        Write-Host ("{0} {1}: {2} '{3}' from {4} = {5}" -f `
            $(if ($Apply) { '[apply]' } else { '[dry-run]' }),
            $target, $verb, $startupName, $keyPath, $current)
    }

    if (-not $Apply) {
        Write-Host '[dry-run] Nothing changed. Re-run with -Apply to journal + apply the items above.'
        return
    }
    if ($executable.Count -eq 0) {
        Write-Host 'Nothing executable to apply; no journal written, nothing changed.'
        return
    }

    # Journal FIRST, before any mutation, with every before-state.
    $journalDir = Join-Path (Get-WTPath 'backups') 'processes'
    if (-not (Test-Path $journalDir)) {
        New-Item -ItemType Directory -Path $journalDir -Force | Out-Null
    }
    $journalPath = Get-WTUniqueJournalPath -Directory $journalDir `
        -Prefix 'processes'
    $journal = [ordered]@{
        kind = 'process-reduction'; version = 1
        time = (Get-Date).ToString('o'); applied = $false
        entries = $executable
    }
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 6 | Out-Null

    $removedAny = $false
    foreach ($entry in $executable) {
        try {
            Remove-ItemProperty -Path $entry.key_path `
                -Name $entry.value_name -ErrorAction Stop
            $check = Get-WTRunKeyValue -KeyPath $entry.key_path `
                -ValueName $entry.value_name
            if ($null -ne $check) {
                throw "Run value '$($entry.value_name)' still present after removal."
            }
            $entry.removed = $true
            $removedAny = $true
            $journal.applied = $true
            Write-WTAtomicJson -Object $journal -Path $journalPath `
                -Depth 6 | Out-Null
            Write-Host "Verified removed: '$($entry.value_name)' from $($entry.key_path) ($($entry.target) will not autostart at next logon; it is not closed now)."
            if ($entry.action -eq 'delay-autostart') {
                Write-Host '  Delay note: no delayed launch was created automatically.'
                Write-Host "  For a true delay, add a Task Scheduler task with a logon trigger delayed by a few minutes running: $($entry.value_data)"
                Write-Host '  Until then this behaves as disabled-at-logon; undo below restores it exactly.'
            }
        } catch {
            Write-Host "FAILED for $($entry.target): $($_.Exception.Message) (machine Run keys need an admin shell). Journal before-state is safe at $journalPath."
        }
    }
    if ($removedAny) {
        Write-Host "Journal: $journalPath"
        Write-Host 'Undo with:'
        Write-Host "  Undo-WTProcessReduction -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    } else {
        Write-Host "Nothing was removed; journal (applied=false) at $journalPath is a no-op to undo."
    }
}

function Read-WTProcessJournal {
    <# .SYNOPSIS Validate a process-reduction journal or throw with
       a clear reason. Pure validation: touches no registry. A
       journal pointing outside the Run-key allowlist, or at a
       protected target/value, is rejected outright. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath -PathType Leaf)) {
        throw "Journal not found: $JournalPath -- nothing changed. Pass the exact path printed by Invoke-WTProcessReductionPlan -Apply (in backups\processes\)."
    }
    try {
        $journal = Get-Content -LiteralPath $JournalPath -Raw `
            -Encoding UTF8 -ErrorAction Stop |
            ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "Journal at $JournalPath could not be read/parsed ($($_.Exception.Message)) -- nothing changed."
    }
    if ((Get-WTOpt $journal 'kind' '') -ne 'process-reduction') {
        throw "Journal at $JournalPath is not a process-reduction journal (kind='$(Get-WTOpt $journal 'kind' '')') -- nothing changed."
    }
    $entries = @(Get-WTOpt $journal 'entries' @())
    if ((Get-WTOpt $journal 'applied' $false) -eq $true -and
            $entries.Count -eq 0) {
        throw "Journal at $JournalPath claims applied=true but has no entries -- nothing changed."
    }
    $allowlist = @($script:WTRunKeyBySource.Values)
    foreach ($entry in $entries) {
        $keyPath = [string](Get-WTOpt $entry 'key_path' '')
        $valueName = [string](Get-WTOpt $entry 'value_name' '')
        $target = [string](Get-WTOpt $entry 'target' '')
        if ($allowlist -notcontains $keyPath) {
            throw "Journal entry key_path '$keyPath' is not an allowlisted Run key -- nothing changed."
        }
        if (-not $valueName -or (Test-WTProcessProtected $valueName) -or
                ($target -and (Test-WTProcessProtected $target))) {
            throw "Journal entry for '$target'/'$valueName' is protected or unnamed -- nothing changed."
        }
        if ($null -eq (Get-WTOpt $entry 'value_data' $null)) {
            throw "Journal entry '$valueName' is missing value_data -- nothing changed."
        }
    }
    return $journal
}

function Undo-WTProcessReduction {
    <# .SYNOPSIS Restore Run values from a process-reduction journal.
       Validates first; applied=false (or already undone) is a safe
       no-op. Refuses to overwrite a different value that appeared
       since. Success is only claimed after every restored value is
       re-read and verified. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    $journal = Read-WTProcessJournal -JournalPath $JournalPath
    if ((Get-WTOpt $journal 'applied' $false) -eq $false -or
            (Get-WTOpt $journal 'undone' $false) -eq $true) {
        Write-Host 'Journal was never applied (or already undone); nothing to undo.'
        return
    }
    $entries = @(Get-WTOpt $journal 'entries' @() |
        Where-Object { (Get-WTOpt $_ 'removed' $false) -eq $true })
    if ($entries.Count -eq 0) {
        Write-Host 'Journal has no removed entries; nothing to undo.'
        return
    }
    # Pre-check every conflict before changing anything, so a
    # half-restore cannot happen over a value the user re-added.
    foreach ($entry in $entries) {
        $current = Get-WTRunKeyValue -KeyPath $entry.key_path `
            -ValueName $entry.value_name
        if ($null -ne $current -and $current -ne [string]$entry.value_data) {
            throw "Run value '$($entry.value_name)' in $($entry.key_path) now holds a different command ('$current'); refusing to overwrite it. Nothing changed."
        }
    }
    foreach ($entry in $entries) {
        if (-not (Test-Path $entry.key_path)) {
            New-Item -Path $entry.key_path -Force | Out-Null
        }
        Set-ItemProperty -Path $entry.key_path -Name $entry.value_name `
            -Value ([string]$entry.value_data) -ErrorAction Stop
        $check = Get-WTRunKeyValue -KeyPath $entry.key_path `
            -ValueName $entry.value_name
        if ($check -ne [string]$entry.value_data) {
            throw "Run value '$($entry.value_name)' did not verify after restore (re-read '$check')."
        }
        Write-Host "Verified back: '$($entry.value_name)' in $($entry.key_path) ($($entry.target) will autostart again at next logon)."
    }
    try {
        $journal | Add-Member -NotePropertyName applied `
            -NotePropertyValue $false -Force
        $journal | Add-Member -NotePropertyName undone `
            -NotePropertyValue $true -Force
        $journal | Add-Member -NotePropertyName undone_at `
            -NotePropertyValue (Get-Date).ToString('o') -Force
        Write-WTAtomicJson -Object $journal -Path $JournalPath `
            -Depth 6 | Out-Null
    } catch {
        Write-Host "Warning: values are back, but the journal could not be marked undone: $($_.Exception.Message)"
    }
    Write-Host "Restored $($entries.Count) Run value(s) from $JournalPath"
}
