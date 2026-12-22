# WinTune photo organiser -- dry-run plan for review (v1.25.0).
#
# HOW TO USE
#   Open PowerShell inside the WinTune folder, then:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-photos.ps1 -Source 'D:\iPhone' `
#            -Destination 'D:\Photos'
#   This ONLY scans metadata and plans. It moves nothing. Review
#   the output, then run the apply command it prints (or use the
#   dashboard Organise photos buttons).
#
# SAFETY: dates come from inside each file (EXIF
# DateTimeOriginal / video creation_time), never the modified
# date. Files with no date inside are labelled and skipped unless
# -FallbackModified is given (then marked modified-fallback).
# Nothing is converted; exact duplicates are kept aside in
# WinTune-Quarantine, never deleted; same-name different files are
# kept both, renamed 'name (2)'. Cross-drive copies every byte and
# needs -AllowCrossDrive. Applying journals first, verifies after,
# and prints an undo command restoring original names/locations.
#
# PRIVACY -- READ THIS BEFORE SHARING
#   The output contains your folder/file paths. Read before sending.

param(
    [string]$Source = 'D:\iPhone',
    [string]$Destination = 'D:\Photos',
    [switch]$AllowCrossDrive,
    [switch]$FallbackModified
)

$ErrorActionPreference = 'Continue'
$repoRoot = $PSScriptRoot
if (-not $repoRoot) { $repoRoot = (Get-Location).Path }
if (-not (Test-Path (Join-Path $repoRoot 'lib\PhotoOrganiser.ps1'))) {
    Write-Host "I can't find lib\PhotoOrganiser.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-photos.ps1 inside the WinTune folder and re-run."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $repoRoot

. (Join-Path $repoRoot 'lib\PhotoOrganiser.ps1')
foreach ($cmd in @('Organise-WTPhotos', 'Undo-WTPhotoOrganise',
                   'Get-WTPhotoPlan')) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Host "Missing command $cmd -- update with 'git pull' and re-run." -ForegroundColor Red
        $global:LASTEXITCODE = 1
        return
    }
}

Write-Host 'Photo organiser plan (DRY-RUN -- nothing moved yet)'
Write-Host 'Contains file paths: review before sharing.'
try {
    $result = Organise-WTPhotos -Source $Source `
        -Destination $Destination `
        -AllowCrossDrive:$AllowCrossDrive `
        -FallbackModified:$FallbackModified
} catch {
    Write-Host "Plan refused: $($_.Exception.Message)" -ForegroundColor Red
    $global:LASTEXITCODE = 1
    return
}
Write-Host ''
Write-Host 'Apply only after review (journal-first, verified, undoable):'
Write-Host "  . .\lib\PhotoOrganiser.ps1"
$cross = if ($AllowCrossDrive) { ' -AllowCrossDrive' } else { '' }
$fallback = if ($FallbackModified) { ' -FallbackModified' } else { '' }
Write-Host "  Organise-WTPhotos -Source $(ConvertTo-WTQuotedArgument $Source) -Destination $(ConvertTo-WTQuotedArgument $Destination)$cross$fallback -Apply"
Write-Host 'Undo afterwards with the journal path it prints:'
Write-Host "  Undo-WTPhotoOrganise -JournalPath '<path printed by apply>'"
$global:LASTEXITCODE = 0
