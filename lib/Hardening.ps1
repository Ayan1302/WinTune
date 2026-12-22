# WinTune edge-case hardening (v1.16.0) -- dot-source this file.
# Helpers for: open/locked files, long paths, OneDrive
# placeholders, destination free space, sleep prevention during
# long copies, and calm Undo recovery. Nothing here moves files.

function Test-WTCloudPlaceholder {
    <# .SYNOPSIS True for OneDrive Files-On-Demand placeholders.
       Opening one triggers a download, so organisers skip them. #>
    param([Parameter(Mandatory)][string]$Path)
    try {
        $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        $attrs = [int]$item.Attributes
        # RecallOnDataAccess 0x400000, Offline 0x1000, Reparse 0x400
        return [bool]($attrs -band (0x400000 -bor 0x1000 -bor 0x400))
    } catch { return $false }
}

function Test-WTFileLocked {
    <# .SYNOPSIS True if another app has the file open. #>
    param([Parameter(Mandatory)][string]$Path)
    try {
        $stream = [System.IO.File]::Open($Path, 'Open', 'ReadWrite', 'None')
        $stream.Close(); $stream.Dispose()
        return $false
    } catch [System.IO.IOException] { return $true }
      catch { return $false }
}

function Get-WTPathIssue {
    <# .SYNOPSIS Per-file path problem or $null. Emoji/unicode
       names are fine; >260 chars and trailing space/dot are not. #>
    param([Parameter(Mandatory)][string]$Path)
    if ($Path.Length -gt 260) {
        return "very long path ($($Path.Length) characters) -- skipped; shorten a folder name above it"
    }
    $name = Split-Path -Leaf $Path
    if ($name -ne $name.Trim() -or $name.EndsWith('.')) {
        return 'file name ends with a space or dot -- skipped'
    }
    return $null
}

function Get-WTPreflightSkip {
    <# .SYNOPSIS Calm skip reason for a file, or $null to proceed.
       Order: placeholder (never trigger download), locked, path. #>
    param([Parameter(Mandatory)][string]$Path)
    if (Test-WTCloudPlaceholder $Path) {
        return 'OneDrive placeholder -- skipped so WinTune does not start a surprise download; choose "Always keep on this device" in OneDrive, then preview again'
    }
    $issue = Get-WTPathIssue $Path
    if ($issue) { return $issue }
    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and
        (Test-WTFileLocked $Path)) {
        return 'open in another app -- close that app, then preview again; WinTune skipped this file and continued'
    }
    return $null
}

function Test-WTDestinationFreeSpace {
    <# .SYNOPSIS Recheck free space at apply time (it can change
       between preview and apply). #>
    param([Parameter(Mandatory)][string]$DestinationParent,
          [Parameter(Mandatory)][long]$NeededBytes)
    try {
        $root = [System.IO.Path]::GetPathRoot(
            [System.IO.Path]::GetFullPath($DestinationParent))
        $free = (Get-PSDrive -Name $root.TrimEnd(':\')).Free
        if ($null -ne $free -and $free -lt $NeededBytes) {
            return "Not enough free space on the destination drive ($free bytes free, $NeededBytes needed). Nothing was moved. Free up space yourself or choose another drive, then preview again."
        }
    } catch { }
    return $null
}

$script:WTSleepGuardActive = $false
function Start-WTSleepGuard {
    <# .SYNOPSIS Keep Windows awake during a long copy/apply.
       Always pair with Stop-WTSleepGuard in a finally block. #>
    try {
        if (-not ('WinTune.SleepGuard' -as [type])) {
            Add-Type -Namespace WinTune -Name SleepGuard -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern uint SetThreadExecutionState(uint flags);
'@
        }
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        [void][WinTune.SleepGuard]::SetThreadExecutionState(0x80000001)
        $script:WTSleepGuardActive = $true
    } catch { }
}
function Stop-WTSleepGuard {
    try {
        if ($script:WTSleepGuardActive) {
            [void][WinTune.SleepGuard]::SetThreadExecutionState(0x80000000)
            $script:WTSleepGuardActive = $false
        }
    } catch { }
}

function Get-WTUndoRecoveryMessage {
    <# .SYNOPSIS Calm specific Undo failure, or $null to proceed. #>
    param([Parameter(Mandatory)][string]$JournalPath,
          [string]$Target = '')
    if (-not (Test-Path -LiteralPath $JournalPath)) {
        return "Journal not found: $JournalPath -- WinTune cannot undo automatically because its journal ($JournalPath) is missing -- it may have been deleted or the WinTune folder was moved. Nothing was changed. Recover by hand: move the files back from the destination/quarantine folder yourself (names are preserved), or put the journal back under backups\ and try Undo again."
    }
    if ($Target -and -not (Test-Path -LiteralPath $Target)) {
        return "WinTune cannot undo because $Target no longer exists where the journal expects -- it may have been renamed or deleted. Nothing was changed. Rename it back, or move the files back by hand, then try Undo again."
    }
    return $null
}

function Write-WTPartialCopyRecovery {
    param([string]$JournalPath, [string]$Source, [string]$Destination)
    Write-Host 'The copy did not finish, so there may be a partial copy at the destination while the original remains.' -ForegroundColor Yellow
    Write-Host "  Original:    $Source"
    Write-Host "  Destination: $Destination"
    Write-Host "  Journal:     $JournalPath"
    Write-Host 'Nothing was auto-deleted. Check both folders: if the original is complete, delete the partial copy yourself and preview again; if the destination is complete, Undo from the journal puts things back.'
}
