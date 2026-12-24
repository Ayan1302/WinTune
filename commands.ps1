# WinTune command entry point (v1.19.0).
#
# A new PowerShell window knows none of WinTune's commands -- that
# is normal, not an error in your PC. Load them all with ONE line
# from inside the WinTune folder:
#
#   Set-ExecutionPolicy -Scope Process Bypass
#   . .\commands.ps1
#
# Then e.g. Move-WTFolder, Merge-WTFolders, Undo-WTMergeFolders,
# Undo-WTStoragePlan work in that window. Dashboard buttons need
# none of this; this file is the developer layer.
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
$missingLibs = @()
foreach ($lib in @('Hardening.ps1', 'Common.ps1', 'Storage.ps1',
                   'Duplicates.ps1', 'Relocate.ps1',
                   'MergeFolders.ps1', 'PhotoOrganiser.ps1', 'Network.ps1',
                   'Boot.ps1', 'Journal.ps1',
                   'Measure.ps1', 'DriftWatch.ps1')) {
    $path = Join-Path $root "lib\$lib"
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        . $path
    } else {
        $missingLibs += "lib\$lib"
    }
}
if ($missingLibs.Count) {
    Write-Host 'WinTune commands are INCOMPLETE in this window.' -ForegroundColor Red
    foreach ($missing in $missingLibs) {
        Write-Host "  Missing: $missing" -ForegroundColor Red
    }
    Write-Host 'Unzip the whole WinTune ZIP (do not run from inside it),'
    Write-Host 'open PowerShell in the unzipped folder, and run:'
    Write-Host '  . .\commands.ps1'
    Write-Host 'Commands from the missing files will not work until then.'
    $global:LASTEXITCODE = 1
    return
}
$global:LASTEXITCODE = 0
Write-Host 'WinTune commands loaded for this window.' -ForegroundColor Green
Write-Host 'Examples (dry-run first, -Apply only after review):'
Write-Host "  Move-WTFolder -Source 'D:\Desktop\2025\archive' -DestinationParent 'D:\Archive\2025' -LeaveShortcut"
Write-Host "  Undo-WTFolderMove -JournalPath '<path printed by apply>'"
Write-Host "  Merge-WTFolders -Sources 'D:\Photos 2','D:\Photos 3' -Destination 'D:\Photos'"
Write-Host "  Undo-WTMergeFolders -JournalPath '<path printed by apply>'"
Write-Host "  Undo-WTStoragePlan -JournalPath '<path printed by apply>'"
Write-Host "  Organise-WTPhotos -Source 'D:\iPhone' -Destination 'D:\Photos'"
Write-Host "  Undo-WTPhotoOrganise -JournalPath '<path printed by apply>'"
Write-Host 'Profile (new laptop): python -m wintune_next declarative-profile export --out wintune.json'
Write-Host 'Update check (opt-in): python -m wintune_next check-update'
Write-Host 'Simple entry: .\wintune-cli.ps1 help  (audit | measure | speed | apply dns | undo -Last | support-bundle)'
Write-Host 'New window later? Run the same two lines again -- or just use the dashboard buttons.'
function wintune {
    # Simple verb entry (v1.26.0): wintune audit | measure |
    # apply dns | undo -Last | support-bundle. Preview first.
    & (Join-Path $root 'wintune-cli.ps1') @args
}
