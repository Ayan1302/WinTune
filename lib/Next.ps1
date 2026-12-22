# WinTune: robust boot statistics in pure PowerShell,
# config validation, and a thin wrapper around the optional Python
# analytics core (wintune_next/). Drop-in: copy to lib\Next.ps1 and add
# 'Next' to the module list in wintune.ps1. Read-only: nothing here
# changes the system. Compatible with Windows PowerShell 5.1 and PS 7.
#
# Why two implementations? The PowerShell functions below cover the
# boot-verdict maths so WinTune keeps working with zero new dependencies.
# The Python core adds change-point detection, culprit scoring,
# recommendations, redacted reports and dashboard v2, and is where the
# logic is unit-tested cross-platform. If they ever disagree, Python wins.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

function Get-WTMad {
    # Median absolute deviation: spread that one freak boot cannot poison.
    param([double[]]$Values)
    if (-not $Values -or $Values.Count -lt 2) { return 0.0 }
    $med = Get-WTMedian $Values
    $devs = @($Values | ForEach-Object { [math]::Abs($_ - $med) })
    return [double](Get-WTMedian $devs)
}

function Get-WTRobustSigma {
    # MAD scaled to a sigma-like spread, floored so a very consistent
    # machine does not turn +3s into a 10-sigma "regression".
    param([double[]]$Values)
    if (-not $Values -or $Values.Count -eq 0) { return 0.0 }
    $med = Get-WTMedian $Values
    $sigma = (Get-WTMad $Values) / 0.6745
    return [math]::Max($sigma, [math]::Max(2.0, 0.03 * $med))
}

# Named BootDuration (not BootVerdict): lib/Boot.ps1 owns
# Get-WTBootVerdict (startup-entry classification); loading both
# modules must not let one silently replace the other.
function Get-WTBootDurationVerdict {
    <#
    .SYNOPSIS
      Judge one boot against the boots before it.
    .DESCRIPTION
      Replacement for a fixed regressionPercent/regressionMinSec rule.
      A boot is a regression only when it is both
      statistically unusual for this machine (robust z) and practically
      meaningful (seconds). Returns Label/Reason/Baseline/Z.
    #>
    param(
        [Parameter(Mandatory)][double]$TotalSec,
        [double[]]$PriorTotals = @(),
        [int]$MinHistory = 5,
        [double]$ZSlow = 2.0,
        [double]$ZRegression = 3.5,
        [double]$MinShiftSec = 8.0
    )
    if ($PriorTotals.Count -lt $MinHistory) {
        return [pscustomobject]@{
            Label = 'insufficient-data'; Baseline = $null; Z = 0.0
            Reason = "only $($PriorTotals.Count) prior boot(s); need $MinHistory to judge"
        }
    }
    $base = Get-WTMedian $PriorTotals
    $z = ($TotalSec - $base) / (Get-WTRobustSigma $PriorTotals)
    $shift = $TotalSec - $base
    $label = 'normal'
    if ($z -ge $ZRegression -and $shift -ge $MinShiftSec) { $label = 'regression' }
    elseif ($z -ge $ZSlow -and $shift -ge ($MinShiftSec / 2)) { $label = 'slow' }
    elseif ($z -le -$ZSlow -and $shift -le -($MinShiftSec / 2)) { $label = 'fast' }
    $reason = '{0:N0}s vs usual {1:N0}s ({2:+0;-0}s, {3:N1} robust sigmas)' -f `
        $TotalSec, $base, $shift, $z
    [pscustomobject]@{
        Label = $label; Baseline = $base; Z = [math]::Round($z, 2); Reason = $reason
    }
}

function Test-WTConfig {
    <#
    .SYNOPSIS
      Validate wintune.json; returns a list of problems (empty = OK).
    .DESCRIPTION
      Today a typo'd key is silently ignored and an unknown power plan is
      handed to powercfg as if it were a GUID. This makes config mistakes
      loud and specific. Mirrors wintune_next/config.py (which is the
      fully-tested version); keep the two schemas in sync.
    #>
    param($Config)
    if (-not $Config) {
        # No config yet is a finding, not a terminating error.
        if (-not (Get-WTConfigPath)) {
            return @('no wintune.json yet: Copy-Item .\examples\balanced.json .\wintune.json')
        }
        $Config = Get-WTConfig
    }
    $problems = New-Object System.Collections.ArrayList
    $known = @{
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
    foreach ($section in $Config.PSObject.Properties.Name) {
        if (-not $known.ContainsKey($section)) {
            [void]$problems.Add("unknown section '$section' (typo?)")
            continue
        }
        foreach ($key in $Config.$section.PSObject.Properties.Name) {
            if ($known[$section] -notcontains $key) {
                [void]$problems.Add("unknown key '$section.$key' (typo?)")
            }
        }
    }
    $plan = Get-WTOpt (Get-WTOpt $Config 'power' $null) 'plan' $null
    if ($plan -and @('balanced', 'high-performance', 'power-saver') -notcontains $plan) {
        [void]$problems.Add("power.plan must be balanced/high-performance/power-saver, got '$plan'")
    }
    $startup = Get-WTOpt $Config 'startup' $null
    if ($startup) {
        $overlap = @($startup.disable | Where-Object { @($startup.keep) -contains $_ })
        if ($overlap.Count) {
            [void]$problems.Add("patterns in both startup.disable and startup.keep (keep wins): $($overlap -join ', ')")
        }
    }
    @($problems)
}

function Export-WTStartupJson {
    # The recommendation engine's startup input, in the shape it expects.
    param([string]$Path = (Join-Path (Get-WTPath 'data') 'startup.json'))
    @(Get-WTStartupEntries | ForEach-Object {
        [ordered]@{ Name = $_.Name; Command = $_.Command
                    Enabled = [bool]$_.Enabled; Source = $_.Source }
    }) | ConvertTo-Json -Depth 3 | Set-Content -Path $Path -Encoding UTF8
    $Path
}

function Invoke-WTNext {
    <#
    .SYNOPSIS
      Run the Python analytics core (analyze/recommend/report/dashboard).
    .EXAMPLE
      Invoke-WTNext recommend
      Invoke-WTNext dashboard
    #>
    param(
        [ValidateSet('analyze', 'recommend', 'report', 'dashboard', 'validate')]
        [string]$Action = 'recommend',
        [switch]$Redact
    )
    # WINTUNE_PYTHON (set by WinTune.exe to itself) wins, so the
    # bundled analytics core answers with no Python install.
    $pythonExe = $null
    if ($env:WINTUNE_PYTHON -and (Test-Path $env:WINTUNE_PYTHON)) {
        $pythonExe = $env:WINTUNE_PYTHON
    } else {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
        if ($python) { $pythonExe = $python.Source }
    }
    if (-not $pythonExe) {
        Write-WTLog 'Python not found; install Python 3.10+ or use the pure-PowerShell verdicts (Get-WTBootDurationVerdict).' 'WARN'
        return
    }
    $data = Get-WTPath 'data'
    $configPath = Get-WTConfigPath
    if (-not $configPath) {
        Write-WTLog 'No wintune.json yet: Copy-Item .\examples\balanced.json .\wintune.json' 'WARN'
        return
    }
    $startupJson = Export-WTStartupJson
    $cliArgs = @('-m', 'wintune_next', $Action,
                 '--boots', (Join-Path $data 'boots.csv'),
                 '--memory', (Join-Path $data 'memory.csv'),
                 '--startup', $startupJson,
                 '--config', $configPath)
    if ($Action -eq 'dashboard') {
        $cliArgs += @('--out', (Join-Path $data 'dashboard-v2.html'))
    }
    if ($Action -eq 'report') {
        $cliArgs += @('--out', (Join-Path $data 'report.json'))
        if ($Redact) { $cliArgs += '--redact' }
    }
    if ($Action -eq 'validate') {
        $cliArgs = @('-m', 'wintune_next', 'validate', '--config', $configPath)
    }
    # The package must be importable: run from the WinTune root, where
    # wintune_next\ would live after integration.
    Push-Location (Get-WTRoot)
    try { & $pythonExe @cliArgs } finally { Pop-Location }
}
