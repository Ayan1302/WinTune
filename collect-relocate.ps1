# WinTune folder relocation -- dry-run plan for review.
#
# HOW TO USE
#   git pull   (or download a fresh ZIP from GitHub)
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-relocate.ps1                 # defaults below
#        .\collect-relocate.ps1 -Source 'D:\Desktop\2025\archive' `
#            -DestinationParent 'D:\Archive\2025'
#   This ONLY validates and measures. It moves nothing. Review the
#   output, then run the apply command it prints.
#
# SAFETY: same-drive moves are instant metadata changes. Cross-drive
# moves copy every byte and are refused unless you explicitly add
# -AllowCrossDrive. Applying journals first, verifies after, and
# prints an undo command. A shortcut can be left at the original
# location so old habits keep working. Absolute-path references in
# project files (e.g. After Effects footage) may need relinking in
# the app afterwards -- the shortcut helps humans, not projects.
# Close apps using files inside the folder before applying.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The output contains your folder paths. Read before sending.

param(
    [string]$Source = 'D:\Desktop\2025\archive',
    [string]$DestinationParent = 'D:\Archive\2025'
)

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\Relocate.ps1'))) {
    Write-Host "I can't find lib\Relocate.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-relocate.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $repoRoot 'lib\Relocate.ps1')
foreach ($cmd in @('Move-WTFolder', 'Undo-WTFolderMove',
                   'Get-WTRelocatePlan')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

Write-Host 'Folder relocation plan (DRY-RUN -- nothing moved yet)'
Write-Host 'Contains folder paths: review before sharing.'
try {
    $result = Move-WTFolder -Source $Source `
        -DestinationParent $DestinationParent -LeaveShortcut
} catch {
    Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Red
    $global:LASTEXITCODE = 1
    return
}
Write-Host ''
Write-Host 'Apply only after review (journal-first, verified, undoable):'
Write-Host "  . .\lib\Relocate.ps1"
Write-Host "  Move-WTFolder -Source $(ConvertTo-WTQuotedArgument $Source) -DestinationParent $(ConvertTo-WTQuotedArgument $DestinationParent) -LeaveShortcut -Apply"
Write-Host 'Undo afterwards with the journal path it prints:'
Write-Host "  Undo-WTFolderMove -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
