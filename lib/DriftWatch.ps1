# WinTune: optional drift watch (v1.27.0). PS 5.1 + 7.
#
# Opt-in only: nothing is scheduled until the user runs
# Install-WTDriftWatch (or: .\wintune-cli.ps1 drift --install).
# The scheduled job is READ-ONLY: once a week it runs the drift
# check against local history and writes the result to
# backups\drift\last-drift.txt. It never applies a fix, never
# touches Defender/firewall/Windows Update/services, and sends
# nothing anywhere. Uninstall removes exactly that one task.

if (-not (Get-Command Get-WTRoot -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

$script:WTDriftTaskName = 'WinTune Drift Watch (read-only)'

function Get-WTDriftWatchStatus {
    <# .SYNOPSIS Is the optional drift watch installed? #>
    try {
        $task = Get-ScheduledTask -TaskName $script:WTDriftTaskName `
            -ErrorAction Stop
        [pscustomobject]@{
            installed = $true
            state     = [string]$task.State
            message   = ('Drift watch is ON: a read-only check ' +
                'runs weekly and writes backups\drift\last-drift.txt. ' +
                'It never changes settings. Turn it off with: ' +
                '.\wintune-cli.ps1 drift --uninstall')
        }
    } catch {
        [pscustomobject]@{
            installed = $false
            state     = 'not installed'
            message   = ('Drift watch is OFF (the default). ' +
                'Turn on the optional weekly read-only check with: ' +
                '.\wintune-cli.ps1 drift --install')
        }
    }
}

function Install-WTDriftWatch {
    <# .SYNOPSIS Register the weekly read-only drift check.
       Dry-run by default; -Apply actually registers the task. #>
    param([switch]$Apply)
    $root = Get-WTRoot
    $entry = Join-Path $root 'wintune-cli.ps1'
    if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) {
        throw "wintune-cli.ps1 not found in $root -- nothing scheduled."
    }
    $powershell = Join-Path $env:SystemRoot `
        'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = (('-NoProfile -ExecutionPolicy Bypass ' +
        '-File "{0}" drift-check') -f $entry)
    if (-not $Apply) {
        Write-Host '[dry-run] Would register scheduled task:'
        Write-Host ("  Name: {0}" -f $script:WTDriftTaskName)
        Write-Host '  When: weekly, Mondays 10:00 (only if PC is on)'
        Write-Host ("  Runs: {0} {1}" -f $powershell, $arguments)
        Write-Host '  Read-only: writes backups\drift\last-drift.txt, changes no settings.'
        Write-Host '[dry-run] Re-run with -Apply to schedule it.'
        return
    }
    $action = New-ScheduledTaskAction -Execute $powershell `
        -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday `
        -At '10:00'
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName $script:WTDriftTaskName `
        -Action $action -Trigger $trigger -Settings $settings `
        -Description ('WinTune read-only drift check: warns if a ' +
            'fix changed back. Never applies fixes.') `
        -Force -ErrorAction Stop | Out-Null
    Write-Host 'Drift watch ON: weekly read-only check scheduled.'
    Write-Host 'Result lands in backups\drift\last-drift.txt.'
    Write-Host 'Turn off any time: .\wintune-cli.ps1 drift --uninstall'
}

function Uninstall-WTDriftWatch {
    <# .SYNOPSIS Remove exactly the WinTune drift task. #>
    param([switch]$Apply)
    $status = Get-WTDriftWatchStatus
    if (-not $status.installed) {
        Write-Host 'Drift watch is already off. Nothing to remove.'
        return
    }
    if (-not $Apply) {
        Write-Host ('[dry-run] Would remove scheduled task: {0}' -f `
            $script:WTDriftTaskName)
        Write-Host '[dry-run] Re-run with -Apply to remove it.'
        return
    }
    Unregister-ScheduledTask -TaskName $script:WTDriftTaskName `
        -Confirm:$false -ErrorAction Stop
    Write-Host 'Drift watch OFF: scheduled task removed.'
}
