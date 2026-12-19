# WinTune Next: state-first Game Mode (Phase 1 safety).
# PS 5.1 + PS 7 compatible.
#
# IDEAS.md critique #2: the original Game Mode force-killed apps 3
# seconds after CloseMainWindow (unsaved drafts = data loss), wrote
# its restore state AFTER closing apps (a crash mid-close lost the
# restore list), and remembered only the first process's path. This
# version inverts all three:
#   1. restore state (every matched app: name/path/args/pid + active
#      power plan) is written to disk BEFORE anything is closed;
#   2. closing is a graceful CloseMainWindow request with a real
#      timeout, and apps that do not close are REPORTED, left running;
#   3. force-kill happens only with explicit -Force, never for
#      protected processes, and is recorded as forced in the state;
#   4. Stop-WTGameMode restores the power plan (verified via
#      powercfg) and reopens exactly the apps that were closed.
# Dry-run by default: Start/Stop change nothing without -Apply.
# This is not a "gaming booster": it closes only apps the user listed
# in config gameMode.closeApps, touches no services, no Defender,
# no firewall, and promises no FPS.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTPath -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'ApplyGate.ps1')
}
if (-not (Get-Command Write-WTJournal -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Journal.ps1')
}

$script:WTProtectedProcesses = @(
    'system', 'idle', 'registry', 'smss', 'csrss', 'wininit',
    'winlogon', 'services', 'lsass', 'svchost', 'dwm', 'explorer',
    'audiodg', 'fontdrvhost', 'wudfhost', 'msmpeng', 'msmpengcp',
    'nissrv', 'securityhealthservice', 'securityhealthsystray',
    'mpdefendercoreservice', 'mssense', 'sense', 'searchindexer',
    'spoolsv', 'conhost'
)
# Well-known Windows power scheme GUIDs (powercfg /list).
$script:WTPowerPlanGuids = @{
    'balanced'         = '381b4222-f694-41f0-9685-ff5bb260df2e'
    'high-performance' = '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c'
    'power-saver'      = 'a1841308-3541-4fab-bc81-f71556f20b4a'
}

function Get-WTGameModeProp {
    param($Object, [Parameter(Mandatory)][string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    if ($Object -is [System.Collections.IDictionary]) {
        if ($Object.Contains($Name)) { return $Object[$Name] }
        foreach ($key in $Object.Keys) {
            if ("$key" -ieq $Name) { return $Object[$key] }
        }
        return $Default
    }
    $prop = $Object.PSObject.Properties[$Name]
    if ($prop) { return $prop.Value }
    return $Default
}

function Test-WTProtectedProcess {
    # Pure. Accepts 'MsMpEng', 'msmpeng.exe', or a wildcard pattern
    # that could match a protected process ('ms*') -- all refused.
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Name)
    $bare = $Name.Trim().ToLowerInvariant()
    if ($bare.EndsWith('.exe')) { $bare = $bare.Substring(0, $bare.Length - 4) }
    foreach ($protected in $script:WTProtectedProcesses) {
        if ($bare -eq $protected) { return $true }
        if ($bare.Contains('*') -and $protected -like $bare) { return $true }
    }
    return $false
}

function ConvertFrom-WTPowerCfgActiveScheme {
    # Pure: parse `powercfg /getactivescheme` output (locale-tolerant:
    # only the GUID is extracted, never the localised plan name).
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Text)
    $match = [regex]::Match($Text,
        '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
    if (-not $match.Success) { return $null }
    $match.Value.ToLowerInvariant()
}

function Get-WTActivePowerPlanGuid {
    $output = & powercfg.exe /getactivescheme 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    ConvertFrom-WTPowerCfgActiveScheme ($output -join "`n")
}

function Set-WTActivePowerPlan {
    # Checked + verified: the original undo/game paths ignored the
    # powercfg exit code (critique #3). Returns $true only when the
    # active scheme reads back as the requested GUID.
    param([Parameter(Mandatory)][string]$Guid)
    & powercfg.exe /setactive $Guid | Out-Null
    if ($LASTEXITCODE -ne 0) { return $false }
    return ((Get-WTActivePowerPlanGuid) -eq $Guid.ToLowerInvariant())
}

function Get-WTGameModeClosePlan {
    <#
    .SYNOPSIS Pure planning: classify running apps against closeApps.
    .DESCRIPTION
      -RunningApps: objects with Name (+ optional Id/Path). Returns
      entries with Action = close | refused-protected. Protected
      processes are refused even if config explicitly lists them.
      Apps not running simply do not appear (nothing to restore).
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()]$RunningApps,
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$CloseApps
    )
    $plan = @()
    foreach ($app in @($RunningApps)) {
        $name = "$(Get-WTGameModeProp $app 'Name' '')"
        if (-not $name) { continue }
        $matched = $false
        foreach ($pattern in $CloseApps) {
            $barePattern = $pattern.Trim()
            if ($barePattern.ToLowerInvariant().EndsWith('.exe')) {
                $barePattern = $barePattern.Substring(
                    0, $barePattern.Length - 4)
            }
            if ($name -like $barePattern) { $matched = $true; break }
        }
        if (-not $matched) { continue }
        $action = 'close'
        if (Test-WTProtectedProcess $name) { $action = 'refused-protected' }
        $plan += [pscustomobject]@{
            Name   = $name
            Id     = Get-WTGameModeProp $app 'Id' $null
            Path   = Get-WTGameModeProp $app 'Path' $null
            Args   = Get-WTGameModeProp $app 'Args' $null
            Action = $action
        }
    }
    $plan
}

function New-WTGameModeState {
    # Pure: the restore state, built (and by Start-WTGameMode written)
    # before anything is closed.
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()]$Plan,
        [string]$PowerPlanGuid = '',
        [string]$RequestedPowerPlan = ''
    )
    $now = (Get-Date).ToString('o')
    [ordered]@{
        schema             = 1
        kind               = 'game-mode'
        status             = 'planned'
        created            = $now
        updated            = $now
        powerPlanGuid      = $(if ($PowerPlanGuid) { $PowerPlanGuid } else { $null })
        requestedPowerPlan = $(if ($RequestedPowerPlan) {
                                   $RequestedPowerPlan } else { $null })
        apps               = @($Plan | ForEach-Object {
            [ordered]@{
                name       = $_.Name
                id         = $_.Id
                path       = $_.Path
                args       = $_.Args
                action     = $_.Action
                closeState = $(if ($_.Action -eq 'refused-protected') {
                                   'refused-protected' } else { 'pending' })
            }
        })
    }
}

function Get-WTGameModeStatePath {
    if (Get-Command Get-WTPath -ErrorAction SilentlyContinue) {
        return (Join-Path (Get-WTPath 'backups') 'game-mode-state.json')
    }
    $root = Split-Path $PSScriptRoot -Parent
    Join-Path (Join-Path $root 'backups') 'game-mode-state.json'
}

function Write-WTGameModeState {
    param(
        [Parameter(Mandatory)]$State,
        [Parameter(Mandatory)][string]$Path
    )
    if (Get-Command Write-WTJournal -ErrorAction SilentlyContinue) {
        Write-WTJournal $State $Path | Out-Null
        return
    }
    $directory = Split-Path $Path -Parent
    if ($directory -and -not (Test-Path $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
    $State | ConvertTo-Json -Depth 6 | Set-Content -Path $Path -Encoding UTF8
}

function Start-WTGameMode {
    <#
    .SYNOPSIS State-first Game Mode: record, then gracefully close.
    .DESCRIPTION
      Dry-run by default (plan only). With -Apply: writes restore
      state BEFORE closing anything, requests graceful close
      (CloseMainWindow) with -TimeoutSec to comply, reports apps that
      stayed open, and force-kills ONLY with explicit -Force (never
      protected processes). Optionally switches power plan, verified.
      -RunningApps injects the app list (tests/dry-run); live mode
      enumerates Get-Process.
    .EXAMPLE
      Start-WTGameMode -CloseApps @('Spotify','Discord') -PowerPlan high-performance
      Start-WTGameMode -CloseApps @('Spotify') -Apply
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$CloseApps,
        [string]$PowerPlan = '',
        [string]$StatePath = '',
        [int]$TimeoutSec = 10,
        [switch]$Force,
        $Config = $null,
        $RunningApps = $null,
        [switch]$Apply
    )
    if ($PowerPlan -and -not $script:WTPowerPlanGuids.ContainsKey($PowerPlan)) {
        throw "Unknown power plan '$PowerPlan' (balanced/high-performance/power-saver)"
    }
    if ($TimeoutSec -lt 1 -or $TimeoutSec -gt 300) {
        throw "TimeoutSec must be 1..300, got $TimeoutSec"
    }
    if ($null -ne $Config) {
        if (-not (Get-Command Assert-WTApplyGate -ErrorAction SilentlyContinue)) {
            throw 'Config supplied but lib/ApplyGate.ps1 is not loaded; refusing to run ungated.'
        }
        Assert-WTApplyGate -Config $Config | Out-Null
    }
    if (-not $StatePath) { $StatePath = Get-WTGameModeStatePath }

    $live = $null -eq $RunningApps
    if ($live) {
        $RunningApps = @(Get-Process -ErrorAction SilentlyContinue |
            ForEach-Object {
                $path = $null
                try { $path = $_.Path } catch { $path = $null }
                [pscustomobject]@{
                    Name = $_.ProcessName; Id = $_.Id; Path = $path
                    Args = $null
                }
            })
    }
    $plan = @(Get-WTGameModeClosePlan -RunningApps $RunningApps `
        -CloseApps $CloseApps)
    $currentGuid = ''
    if ($live) {
        $guid = Get-WTActivePowerPlanGuid
        if ($guid) { $currentGuid = $guid }
    }
    $state = New-WTGameModeState -Plan $plan -PowerPlanGuid $currentGuid `
        -RequestedPowerPlan $PowerPlan

    if (-not $Apply) {
        return [pscustomobject]@{
            DryRun = $true; State = $state; StatePath = $StatePath
            WouldClose = @($plan | Where-Object Action -eq 'close' |
                ForEach-Object { $_.Name })
            RefusedProtected = @($plan |
                Where-Object Action -eq 'refused-protected' |
                ForEach-Object { $_.Name })
            Closed = @(); StillRunning = @(); Forced = @()
        }
    }
    if (-not $live) {
        throw '-RunningApps is for dry-run planning; -Apply needs live processes.'
    }

    # State FIRST, before closing anything (critique #2). If the
    # machine dies after this line, Stop-WTGameMode can still restore.
    $state.status = 'closing'
    Write-WTGameModeState $state $StatePath

    $closed = @(); $stillRunning = @(); $forced = @()
    $targets = @($state.apps | Where-Object { $_.action -eq 'close' })
    foreach ($target in $targets) {
        $proc = Get-Process -Id $target.id -ErrorAction SilentlyContinue
        if (-not $proc) {
            $target.closeState = 'already-exited'
            $closed += $target.name
            continue
        }
        $requested = $false
        try {
            if ($proc.MainWindowHandle -ne 0) {
                $requested = $proc.CloseMainWindow()
            }
        } catch { $requested = $false }
        if (-not $requested) {
            # No main window to ask politely (tray/background app).
            # Without -Force we leave it alone and say so.
            $target.closeState = 'no-main-window'
        }
        Write-WTGameModeState $state $StatePath
    }

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    foreach ($target in $targets) {
        if ($target.closeState -eq 'already-exited') { continue }
        $proc = Get-Process -Id $target.id -ErrorAction SilentlyContinue
        while ($target.closeState -eq 'pending' -and $proc -and
               -not $proc.HasExited -and (Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 250
            $proc.Refresh()
        }
        if (-not $proc -or $proc.HasExited) {
            $target.closeState = 'closed'
            $closed += $target.name
        } elseif ($Force -and -not (Test-WTProtectedProcess $target.name)) {
            # Explicit -Force only, protected re-checked at kill time.
            try {
                Stop-Process -Id $target.id -Force -ErrorAction Stop
                $target.closeState = 'forced'
                $forced += $target.name
            } catch {
                $target.closeState = 'still-running'
                $stillRunning += $target.name
            }
        } else {
            $target.closeState = 'still-running'
            $stillRunning += $target.name
        }
        Write-WTGameModeState $state $StatePath
    }

    $powerPlanApplied = $false
    if ($PowerPlan) {
        $powerPlanApplied = Set-WTActivePowerPlan `
            $script:WTPowerPlanGuids[$PowerPlan]
        if (-not $powerPlanApplied) {
            Write-Host "WARNING: power plan '$PowerPlan' did not verify; restore state kept at $StatePath"
        }
    }
    $state.status = 'active'
    Write-WTGameModeState $state $StatePath
    if ($stillRunning.Count) {
        Write-Host ("Still running (left alone; re-run with -Force to " +
            "force-kill): " + ($stillRunning -join ', '))
    }
    [pscustomobject]@{
        DryRun = $false; State = $state; StatePath = $StatePath
        WouldClose = @(); RefusedProtected = @($plan |
            Where-Object Action -eq 'refused-protected' |
            ForEach-Object { $_.Name })
        Closed = $closed; StillRunning = $stillRunning; Forced = $forced
        PowerPlanApplied = $powerPlanApplied
    }
}

function Stop-WTGameMode {
    <#
    .SYNOPSIS Restore from Game Mode state: power plan + reopen apps.
    .DESCRIPTION
      Dry-run by default. With -Apply: restores the recorded power
      plan (verified via powercfg), reopens apps that were closed
      (recorded path, not already running), and marks the state
      restored. Apps that were refused/still-running are untouched.
    #>
    param(
        [string]$StatePath = '',
        [switch]$NoReopenApps,
        [switch]$Apply
    )
    if (-not $StatePath) { $StatePath = Get-WTGameModeStatePath }
    if (-not (Test-Path $StatePath)) {
        throw "No Game Mode state at $StatePath (nothing to restore)"
    }
    $state = Get-Content $StatePath -Raw | ConvertFrom-Json
    $toReopen = @(@($state.apps) | Where-Object {
        $_.closeState -in @('closed', 'forced') -and $_.path })
    if (-not $Apply) {
        return [pscustomobject]@{
            DryRun = $true; StatePath = $StatePath
            WouldRestorePowerPlan = $state.powerPlanGuid
            WouldReopen = @($toReopen | ForEach-Object { $_.name })
            Reopened = @(); PowerPlanRestored = $false
        }
    }
    $powerPlanRestored = $false
    if ($state.powerPlanGuid) {
        $powerPlanRestored = Set-WTActivePowerPlan "$($state.powerPlanGuid)"
        if (-not $powerPlanRestored) {
            throw "Power plan restore to $($state.powerPlanGuid) did not verify; state kept at $StatePath"
        }
    }
    $reopened = @()
    if (-not $NoReopenApps) {
        foreach ($app in $toReopen) {
            $running = Get-Process -Name $app.name `
                -ErrorAction SilentlyContinue
            if ($running) { continue }
            if (-not (Test-Path $app.path)) {
                Write-Host "Cannot reopen $($app.name): $($app.path) not found"
                continue
            }
            if ($app.args) {
                Start-Process -FilePath $app.path -ArgumentList $app.args
            } else {
                Start-Process -FilePath $app.path
            }
            $reopened += $app.name
        }
    }
    $state.status = 'restored'
    Write-WTGameModeState $state $StatePath
    [pscustomobject]@{
        DryRun = $false; StatePath = $StatePath
        WouldRestorePowerPlan = $null; WouldReopen = @()
        Reopened = $reopened; PowerPlanRestored = $powerPlanRestored
    }
}
