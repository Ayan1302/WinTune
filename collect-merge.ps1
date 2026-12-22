# WinTune merge folders -- dry-run plan for review (v1.23.0).
#
# HOW TO USE
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-merge.ps1 -Sources 'D:\Photos 2','D:\Photos 3' `
#            -Destination 'D:\Photos'
#   This ONLY scans and plans. It moves nothing. Review the
#   output, then run the apply command it prints (or use the
#   dashboard Merge folders buttons).
#
# SAFETY: same-name different files are kept both, renamed
# 'name (2)'; exact duplicates (size + SHA256) are kept aside in
# WinTune-Quarantine, never deleted; shortcuts/open files stay
# where they are. Cross-drive merges copy every byte and need
# -AllowCrossDrive. Applying journals first, verifies after,
# removes only empty source folders, and prints an undo command
# that restores the original folders.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The output contains your folder paths. Read before sending.

param(
    [string[]]$Sources = @('D:\Photos 2', 'D:\Photos 3'),
    [string]$Destination = 'D:\Photos',
    [switch]$AllowCrossDrive
)

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\MergeFolders.ps1'))) {
    Write-Host "I can't find lib\MergeFolders.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-merge.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $repoRoot 'lib\MergeFolders.ps1')
foreach ($cmd in @('Merge-WTFolders', 'Undo-WTMergeFolders',
                   'Get-WTMergePlan')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

Write-Host 'Merge folders plan (DRY-RUN -- nothing moved yet)'
Write-Host 'Contains folder paths: review before sharing.'
try {
    $result = Merge-WTFolders -Sources $Sources `
        -Destination $Destination `
        -AllowCrossDrive:$AllowCrossDrive
} catch {
    Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Red
    $global:LASTEXITCODE = 1
    return
}
$sourceList = ($Sources | ForEach-Object {
    ConvertTo-WTQuotedArgument ([string]$_) }) -join ','
Write-Host ''
Write-Host 'Apply only after review (journal-first, verified, undoable):'
Write-Host "  . .\lib\MergeFolders.ps1"
$cross = if ($AllowCrossDrive) { ' -AllowCrossDrive' } else { '' }
Write-Host "  Merge-WTFolders -Sources $sourceList -Destination $(ConvertTo-WTQuotedArgument $Destination)$cross -Apply"
Write-Host 'Undo afterwards with the journal path it prints:'
Write-Host "  Undo-WTMergeFolders -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
