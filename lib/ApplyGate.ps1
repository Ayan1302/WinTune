# WinTune Next: apply gate (Phase 1 safety). PS 5.1 + PS 7 compatible.
#
# IDEAS.md critique #5: config was trusted blindly -- typo'd keys
# silently ignored, an unknown power.plan handed to powercfg as if it
# were a GUID. Test-WTConfig (lib/Next.ps1) validates; this gate is
# the enforcement point: every apply path calls Assert-WTApplyGate
# BEFORE any mutation, and an invalid config, a protected-path change
# or a plan containing refused actions stops the apply cold with all
# problems listed at once.
#
# The gate is deliberately standalone (its own protected-pattern and
# schema copies) so it can be loaded first and can never be bypassed
# by load order. If lib/Next.ps1 is loaded, its Test-WTConfig is used
# as the schema check; otherwise the built-in mirror runs. Keep the
# schema below in sync with wintune_next/config.py / lib/Next.ps1.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTConfig -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

$script:WTGateProtectedPatterns = @(
    '*defender*', '*firewall*', '*windowsupdate*', '*windows update*',
    '*wuauserv*', '*services.*.startmode*', '*services.*.disabled*',
    '*telemetry.disable*', '*nagle*', '*networkthrottlingindex*'
)
# Process names config must never ask Game Mode to close. Mirror of
# lib/GameMode.ps1's protected list (duplicated so the gate stands
# alone; GameMode re-checks at close time regardless).
$script:WTGateProtectedProcesses = @(
    'system', 'idle', 'registry', 'smss', 'csrss', 'wininit',
    'winlogon', 'services', 'lsass', 'svchost', 'dwm', 'explorer',
    'audiodg', 'fontdrvhost', 'wudfhost', 'msmpeng', 'msmpengcp',
    'nissrv', 'securityhealthservice', 'securityhealthsystray',
    'mpdefendercoreservice', 'mssense', 'sense'
)
$script:WTGateKnownConfig = @{
    startup       = @('disable', 'keep')
    power         = @('plan', 'fastStartup')
    memory        = @('ensureCompression', 'edgeNoBackground', 'alertAppMB')
    gaming        = @('disableGameBarCapture', 'gameMode')
    gameMode      = @('closeApps', 'reopenApps', 'powerPlan')
    boot          = @('targetSec', 'compareWithLast', 'regressionPercent',
                      'regressionMinSec', 'trackerDelayMinutes')
    drift         = @('checkDelayMinutes')
    delayedLaunch = @('delayMinutes', 'gapSeconds', 'apps')
    maintenance   = @('tempOlderThanDays')
    health        = @('driverMaxAgeYears', 'biosMaxAgeYears',
                      'minFreePercent', 'maxUptimeDays')
    apps          = @('install')
    safety        = @('createRestorePoint')
    network       = @('enabled', 'probeCount', 'probeIntervalSec',
                      'bufferbloatTest', 'dnsBenchmark', 'endpoints')
}
$script:WTGatePowerPlans = @('balanced', 'high-performance', 'power-saver')

function Test-WTGateProtectedPath {
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Path)
    foreach ($pattern in $script:WTGateProtectedPatterns) {
        if ($Path.ToLowerInvariant() -like $pattern) { return $true }
    }
    return $false
}

function Get-WTGateProp {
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

function Get-WTGatePropName {
    param($Object)
    if ($null -eq $Object) { return @() }
    if ($Object -is [System.Collections.IDictionary]) {
        return @($Object.Keys | ForEach-Object { "$_" })
    }
    @($Object.PSObject.Properties.Name)
}

function Test-WTGateProtectedProcessName {
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Name)
    $bare = $Name.Trim().ToLowerInvariant()
    if ($bare.EndsWith('.exe')) { $bare = $bare.Substring(0, $bare.Length - 4) }
    # Wildcard patterns that could match a protected process are also
    # refused: 'ms*' must not smuggle MsMpEng into closeApps.
    foreach ($protected in $script:WTGateProtectedProcesses) {
        if ($bare -eq $protected) { return $true }
        if ($bare.Contains('*') -and $protected -like $bare) { return $true }
    }
    return $false
}

function Get-WTApplyGateConfigProblem {
    # Schema + value sanity for config. Uses Test-WTConfig from
    # lib/Next.ps1 when loaded; the built-in mirror otherwise. The
    # extra checks below (ranges, protected asks) always run.
    param([Parameter(Mandatory)]$Config)
    $problems = New-Object System.Collections.ArrayList
    # Test-WTConfig expects a PSCustomObject (ConvertFrom-Json shape);
    # hashtable configs use the built-in mirror below.
    if (($Config -isnot [System.Collections.IDictionary]) -and
        (Get-Command Test-WTConfig -ErrorAction SilentlyContinue)) {
        foreach ($problem in @(Test-WTConfig $Config)) {
            [void]$problems.Add("$problem")
        }
    } else {
        foreach ($section in (Get-WTGatePropName $Config)) {
            if (-not $script:WTGateKnownConfig.ContainsKey($section)) {
                [void]$problems.Add("unknown section '$section' (typo?)")
                continue
            }
            $values = Get-WTGateProp $Config $section $null
            foreach ($key in (Get-WTGatePropName $values)) {
                if ($script:WTGateKnownConfig[$section] -notcontains $key) {
                    [void]$problems.Add("unknown key '$section.$key' (typo?)")
                }
            }
        }
        $plan = Get-WTGateProp (Get-WTGateProp $Config 'power' $null) `
            'plan' $null
        if ($plan -and $script:WTGatePowerPlans -notcontains "$plan") {
            [void]$problems.Add(
                "power.plan must be balanced/high-performance/power-saver, got '$plan'")
        }
        $startup = Get-WTGateProp $Config 'startup' $null
        if ($startup) {
            $keep = @(Get-WTGateProp $startup 'keep' @())
            $overlap = @(Get-WTGateProp $startup 'disable' @() |
                Where-Object { $keep -contains $_ })
            if ($overlap.Count) {
                [void]$problems.Add(
                    "patterns in both startup.disable and startup.keep (keep wins): $($overlap -join ', ')")
            }
        }
    }

    # Value sanity the schema check does not cover.
    $gameMode = Get-WTGateProp $Config 'gameMode' $null
    $gamePlan = Get-WTGateProp $gameMode 'powerPlan' $null
    if ($gamePlan -and "$gamePlan" -ne '' -and
        $script:WTGatePowerPlans -notcontains "$gamePlan") {
        [void]$problems.Add(
            "gameMode.powerPlan must be balanced/high-performance/power-saver, got '$gamePlan'")
    }
    foreach ($app in @(Get-WTGateProp $gameMode 'closeApps' @())) {
        if (Test-WTGateProtectedProcessName "$app") {
            [void]$problems.Add(
                "gameMode.closeApps asks to close protected process '$app'; refused")
        }
    }
    $startup = Get-WTGateProp $Config 'startup' $null
    foreach ($pattern in @(Get-WTGateProp $startup 'disable' @())) {
        if (Test-WTGateProtectedPath "startup.disable.$pattern") {
            [void]$problems.Add(
                "startup.disable pattern '$pattern' targets a protected item; refused")
        }
    }
    $maintenance = Get-WTGateProp $Config 'maintenance' $null
    $tempDays = Get-WTGateProp $maintenance 'tempOlderThanDays' $null
    if ($null -ne $tempDays) {
        $days = 0
        if (-not [int]::TryParse("$tempDays", [ref]$days) -or
            $days -lt 0 -or $days -gt 365) {
            [void]$problems.Add(
                "maintenance.tempOlderThanDays must be an integer 0..365, got '$tempDays'")
        }
    }
    $boot = Get-WTGateProp $Config 'boot' $null
    foreach ($key in @('targetSec', 'regressionPercent', 'regressionMinSec')) {
        $value = Get-WTGateProp $boot $key $null
        if ($null -ne $value -and
            ($value -isnot [int] -and $value -isnot [long] -and
             $value -isnot [double])) {
            [void]$problems.Add("boot.$key must be a number, got '$value'")
        }
    }
    @($problems)
}

function Get-WTApplyGateProblem {
    <#
    .SYNOPSIS All reasons an apply must not proceed ([] = gate open).
    .DESCRIPTION
      Pure check over any combination of -Config, -Changes (journal
      change list) and -Plan (declarative plan). Apply paths call
      Assert-WTApplyGate with whatever they have; this function is
      the testable core.
    #>
    param($Config = $null, $Changes = $null, $Plan = $null)
    $problems = New-Object System.Collections.ArrayList
    if ($null -ne $Config) {
        foreach ($problem in @(Get-WTApplyGateConfigProblem $Config)) {
            [void]$problems.Add($problem)
        }
    }
    if ($null -ne $Changes) {
        $seen = @{}
        foreach ($change in @($Changes)) {
            $path = Get-WTGateProp $change 'Path' $null
            if (-not $path) {
                [void]$problems.Add('change with missing Path; refused')
                continue
            }
            if (Test-WTGateProtectedPath "$path") {
                [void]$problems.Add(
                    "$path`: protected by WinTune safety rules; refused")
            }
            if ($seen.ContainsKey("$path")) {
                [void]$problems.Add(
                    "$path`: duplicate change path; undo order ambiguous")
            }
            $seen["$path"] = $true
        }
    }
    if ($null -ne $Plan) {
        foreach ($action in @(Get-WTGateProp $Plan 'Actions' @())) {
            $path = "$(Get-WTGateProp $action 'Path' '')"
            $kind = "$(Get-WTGateProp $action 'Kind' '')"
            if ($kind -eq 'refused-protected' -or
                (Test-WTGateProtectedPath $path)) {
                [void]$problems.Add(
                    "$path`: protected by WinTune safety rules; refused")
            }
        }
        foreach ($refused in @(Get-WTGateProp $Plan 'Refused' @())) {
            $path = "$(Get-WTGateProp $refused 'Path' '')"
            $message = "$path`: protected by WinTune safety rules; refused"
            if (-not $problems.Contains($message)) {
                [void]$problems.Add($message)
            }
        }
    }
    @($problems)
}

function Assert-WTApplyGate {
    <#
    .SYNOPSIS The gate every apply path must call before mutating.
    .DESCRIPTION
      Throws listing every problem if the config is invalid, a change
      targets a protected path, or the plan contains refused actions.
      Returns $true when the gate is open. Call it before journaling
      and before the first mutation -- a refused apply must leave no
      trace on the system.
    .EXAMPLE
      Assert-WTApplyGate -Config (Get-WTConfig) -Plan $plan
    #>
    param($Config = $null, $Changes = $null, $Plan = $null)
    $problems = @(Get-WTApplyGateProblem -Config $Config `
        -Changes $Changes -Plan $Plan)
    if ($problems.Count) {
        throw ("Apply gate refused ($($problems.Count) problem(s)):`n  - " +
            ($problems -join "`n  - "))
    }
    return $true
}
