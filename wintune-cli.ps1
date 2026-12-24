# WinTune single entry point (v1.26.0). PS 5.1 + 7.
#
# One verb instead of a folder full of scripts:
#   .\wintune-cli.ps1 audit                 read-only check + dashboard
#   .\wintune-cli.ps1 measure [--label before|after]
#   .\wintune-cli.ps1 measure compare       median before vs after
#   .\wintune-cli.ps1 apply dns|profile|nic preview; add --apply to do it
#   .\wintune-cli.ps1 undo [--last|--all]   preview; add --apply + type UNDO
#   .\wintune-cli.ps1 boot-culprits         what slows startup, how often
#   .\wintune-cli.ps1 drift [--install|--uninstall|--status]
#   .\wintune-cli.ps1 speed                 live download/upload/ping test
#   .\wintune-cli.ps1 support-bundle        one redacted zip to send
#   .\wintune-cli.ps1 help
#
# Safety: preview is the default everywhere. Apply uses the same
# journal-first, verified-undo machinery as the dashboard. Undo
# dispatches only to the known Undo-WT* functions for journals
# found under backups\. Nothing here disables Defender, the
# firewall, Windows Update or any Windows service.
param(
    [Parameter(Position = 0)]
    [string]$Verb = 'help',
    [Parameter(Position = 1)]
    [string]$Arg1 = '',
    [string]$Label = 'none',
    [switch]$Apply,
    [switch]$Last,
    [switch]$All,
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Status,
    [switch]$History
)

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

function Get-WTPython {
    if ($env:WINTUNE_PYTHON -and
            (Test-Path -LiteralPath $env:WINTUNE_PYTHON `
                -PathType Leaf)) {
        return $env:WINTUNE_PYTHON
    }
    foreach ($name in @('py', 'python')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

function Invoke-WTPython {
    param([string[]]$PyArgs)
    $python = Get-WTPython
    if (-not $python) {
        Write-Host 'Python was not found, so this verb cannot run.'
        Write-Host 'Install Python from python.org (tick "Add python.exe to PATH"),'
        Write-Host 'or use WinTune.exe, which needs no Python. Nothing was changed.'
        $global:LASTEXITCODE = 1
        return
    }
    Push-Location $root
    try {
        & $python -m wintune_next @PyArgs
        $global:LASTEXITCODE = $LASTEXITCODE
    } finally { Pop-Location }
}

function Show-WTHelp {
    Write-Host 'WinTune -- measure, decide, apply with undo, watch drift.'
    Write-Host ''
    Write-Host '  .\wintune-cli.ps1 audit                  read-only check, dashboard opens'
    Write-Host '  .\wintune-cli.ps1 measure                record this boot (changes nothing)'
    Write-Host '  .\wintune-cli.ps1 measure -Label before  label it before a fix'
    Write-Host '  .\wintune-cli.ps1 measure compare        median before vs after proof'
    Write-Host '  .\wintune-cli.ps1 apply dns              preview a fix (dns|profile|nic)'
    Write-Host '  .\wintune-cli.ps1 apply dns -Apply       do it, journal-first, undoable'
    Write-Host '  .\wintune-cli.ps1 undo                   list what can be undone'
    Write-Host '  .\wintune-cli.ps1 undo -Last -Apply      undo newest fix (type UNDO)'
    Write-Host '  .\wintune-cli.ps1 undo -All -Apply       undo all fixes, newest first'
    Write-Host '  .\wintune-cli.ps1 boot-culprits          what slows startup, how often'
    Write-Host '  .\wintune-cli.ps1 drift                  check nothing changed back'
    Write-Host '  .\wintune-cli.ps1 drift -Install         optional weekly read-only watch'
    Write-Host '  .\wintune-cli.ps1 speed                  live speed test (download/upload/ping)'
    Write-Host '  .\wintune-cli.ps1 speed -History         past tests, no new test'
    Write-Host '  .\wintune-cli.ps1 support-bundle         one redacted zip to send for help'
}

switch ($Verb.ToLower()) {
    'help' { Show-WTHelp }
    'audit' {
        $launcher = Join-Path $root 'WinTune.ps1'
        if (Test-Path -LiteralPath $launcher -PathType Leaf) {
            & $launcher
        } else {
            Write-Host 'WinTune.ps1 launcher not found beside wintune-cli.ps1.'
            Write-Host 'Unzip the whole WinTune ZIP first. Nothing was changed.'
            $global:LASTEXITCODE = 1
        }
    }
    'measure' {
        if ($Arg1 -eq 'compare') {
            Invoke-WTPython @('measure', 'compare',
                '--work-dir', $root)
            break
        }
        if ($Label -notin @('before', 'after', 'none')) {
            Write-Host 'Label must be before, after or none. Nothing recorded.'
            $global:LASTEXITCODE = 2
            break
        }
        . (Join-Path $root 'lib\Measure.ps1')
        $sample = Get-WTMeasureSample
        $dataDir = Join-Path $root 'data'
        if (-not (Test-Path $dataDir)) {
            New-Item -ItemType Directory -Path $dataDir -Force |
                Out-Null
        }
        $samplePath = Join-Path $dataDir 'measure-sample.json'
        $sample | ConvertTo-Json |
            Set-Content -LiteralPath $samplePath -Encoding UTF8
        Invoke-WTPython @('measure', 'record', '--work-dir', $root,
            '--label', $Label, '--from-file', $samplePath)
    }
    'apply' {
        $changes = @{
            'dns'     = 'DnsServers'
            'profile' = 'NetworkProfilePrivate'
            'nic'     = 'NicPowerSavingOff'
        }
        $key = $Arg1.ToLower()
        if (-not $changes.ContainsKey($key)) {
            Write-Host 'Which fix? Use: apply dns | apply profile | apply nic'
            Write-Host 'Preview is the default; add -Apply to do it (journal-first, undoable).'
            Write-Host 'File fixes (organise/merge/photos/relocate) live in the dashboard cards.'
            $global:LASTEXITCODE = 2
            break
        }
        . (Join-Path $root 'lib\Network.ps1')
        if ($Apply) {
            Invoke-WTNetworkApply -Change $changes[$key] -Apply
        } else {
            Invoke-WTNetworkApply -Change $changes[$key]
            Write-Host 'Preview only -- nothing changed. Re-run with -Apply to do it.'
        }
    }
    'undo' {
        $mode = if ($All) { '--all' }
                elseif ($Last) { '--last' } else { $null }
        if (-not $Apply -or -not $mode) {
            $pyArgs = @('undo', '--work-dir', $root)
            if ($mode) { $pyArgs += $mode }
            Invoke-WTPython $pyArgs
            if ($Apply -and -not $mode) {
                Write-Host 'Pick -Last or -All with -Apply. Nothing was undone.'
            }
            break
        }
        # Plan from Python (discovery only), execute here through
        # the known Undo-WT* functions, newest first.
        $python = Get-WTPython
        if (-not $python) {
            Write-Host 'Python was not found; cannot find journals safely. Nothing was undone.'
            $global:LASTEXITCODE = 1
            break
        }
        Push-Location $root
        try {
            $planJson = & $python -m wintune_next undo `
                --work-dir $root $mode --json
        } finally { Pop-Location }
        $plan = ($planJson -join "`n") | ConvertFrom-Json
        $items = @($plan.items)
        if ($items.Count -eq 0) {
            Write-Host 'Nothing to undo. Nothing was changed.'
            break
        }
        foreach ($item in $items) {
            Write-Host (('  Undo: {0} ({1})' -f $item.plain_name,
                $item.journal_name))
        }
        $typed = Read-Host 'Type UNDO to put these back (anything else cancels)'
        if ($typed -ne 'UNDO') {
            Write-Host 'Cancelled. Nothing was undone.'
            break
        }
        foreach ($lib in @('Network.ps1', 'Storage.ps1',
                'Relocate.ps1', 'MergeFolders.ps1',
                'PhotoOrganiser.ps1', 'Processes.ps1',
                'Journal.ps1', 'Declarative.ps1')) {
            $path = Join-Path $root ('lib\' + $lib)
            if (Test-Path -LiteralPath $path -PathType Leaf) {
                . $path
            }
        }
        $allowed = @('Undo-WTNetworkApply', 'Undo-WTStoragePlan',
            'Undo-WTFolderMove', 'Undo-WTMergeFolders',
            'Undo-WTPhotoOrganise', 'Undo-WTProcessReduction',
            'Undo-WTJournal', 'Undo-WTDeclarativeApply')
        $failed = 0
        foreach ($item in $items) {
            if ($item.undo_function -notin $allowed) {
                Write-Host (('  Skipped {0}: unknown undo type.' -f `
                    $item.journal_name))
                $failed++
                continue
            }
            try {
                & $item.undo_function `
                    -JournalPath $item.journal_path | Out-Null
                Write-Host (('  Undone: {0}' -f $item.plain_name))
            } catch {
                $failed++
                Write-Host (('  Could not undo {0}: {1}' -f `
                    $item.plain_name, $_.Exception.Message))
                Write-Host '  Stopping here; later fixes stay applied. Re-run undo to retry.'
                break
            }
        }
        $global:LASTEXITCODE = if ($failed) { 1 } else { 0 }
    }
    'boot-culprits' {
        $audit = Join-Path $root 'data\boot-audit.json'
        if (Test-Path -LiteralPath $audit -PathType Leaf) {
            Invoke-WTPython @('boot-audit', '--audit', $audit)
        } else {
            Write-Host 'No boot audit yet. Run .\wintune-cli.ps1 audit first (read-only),'
            Write-Host 'then boot-culprits shows what slows startup and how often.'
            $global:LASTEXITCODE = 1
        }
    }
    'drift' {
        . (Join-Path $root 'lib\DriftWatch.ps1')
        if ($Install) {
            Install-WTDriftWatch -Apply:$Apply
            if (-not $Apply) {
                Write-Host 'Preview only. Re-run: .\wintune-cli.ps1 drift -Install -Apply'
            }
        } elseif ($Uninstall) {
            Uninstall-WTDriftWatch -Apply:$Apply
            if (-not $Apply) {
                Write-Host 'Preview only. Re-run: .\wintune-cli.ps1 drift -Uninstall -Apply'
            }
        } elseif ($Status) {
            (Get-WTDriftWatchStatus).message | Write-Host
        } else {
            Invoke-WTPython @('drift-check', '--work-dir', $root)
        }
    }
    'drift-check' {
        # Scheduled-task target: read-only, result to a local file.
        $driftDir = Join-Path $root 'backups\drift'
        if (-not (Test-Path $driftDir)) {
            New-Item -ItemType Directory -Path $driftDir -Force |
                Out-Null
        }
        $python = Get-WTPython
        $lines = @()
        if ($python) {
            Push-Location $root
            try {
                $lines = @(& $python -m wintune_next drift-check `
                    --work-dir $root)
                $code = $LASTEXITCODE
            } finally { Pop-Location }
        } else {
            $lines = @('Drift check could not run: Python not found.')
            $code = 1
        }
        $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
        @('WinTune drift check -- ' + $stamp) + $lines |
            Set-Content -LiteralPath (Join-Path $driftDir `
                'last-drift.txt') -Encoding UTF8
        $lines | Write-Host
        $global:LASTEXITCODE = $code
    }
    'speed' {
        $pyArgs = @('speed', '--work-dir', $root)
        if ($History) { $pyArgs += '--history' }
        Invoke-WTPython $pyArgs
    }
    'support-bundle' {
        . (Join-Path $root 'lib\Measure.ps1')
        $info = Get-WTSystemInfo
        $dataDir = Join-Path $root 'data'
        if (-not (Test-Path $dataDir)) {
            New-Item -ItemType Directory -Path $dataDir -Force |
                Out-Null
        }
        $infoPath = Join-Path $dataDir 'system-info.json'
        $info | ConvertTo-Json -Depth 4 |
            Set-Content -LiteralPath $infoPath -Encoding UTF8
        Invoke-WTPython @('support-bundle', '--work-dir', $root,
            '--from-file', $infoPath)
    }
    default {
        Write-Host (('Unknown verb ''{0}''. Nothing was changed.' -f `
            $Verb))
        Show-WTHelp
        $global:LASTEXITCODE = 2
    }
}
