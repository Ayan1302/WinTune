# WinTune one-click launcher -- double-click WinTune.bat.
#
# What it does, in order:
#   1. Checks Python is installed (clear guidance if not; it never
#      installs anything silently).
#   2. Runs the read-only collectors: network, memory/storage/
#      processes, boot/startup, app updates (winget list only).
#      One failing does not stop the rest.
#   3. Builds WinTune-Results.html -- the dashboard with YOUR data
#      already loaded -- and opens it in your browser.
#
# The audit itself is READ-ONLY: it measures and writes result
# files only, changes no settings and deletes nothing. Each run
# also appends one small entry (grades + key metrics, no paths,
# usernames or IP addresses) to backups\history\history.json in
# this folder, so the dashboard can show trends and drift over
# time. Local only, nothing uploaded; delete that one file (or
# use the dashboard's Delete history button) to erase it. Afterwards
# it offers OPTIONAL actions (organise / duplicates / relocate /
# merge folders);
# pressing Enter skips them and changes nothing. Each action scans
# first, shows a plan, and only moves files after you type APPLY --
# journal-first, verified, with an undo command printed.
# No telemetry, no cloud, no account: everything stays on this PC.
# WinTune-Results.html contains your machine details (file names,
# app names, Wi-Fi name) -- review it before sharing, like the
# results files.
#
# Advanced use:  .\WinTune.ps1 -SkipBufferbloat -NoOpen -Actions
#                (-Actions jumps straight to the actions menu)

param(
    [switch]$SkipBufferbloat,
    [switch]$NoOpen,
    [switch]$Actions,
    [switch]$NoBridge
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

Write-Host ''
Write-Host '  WinTune -- measure first, change only what the numbers justify' -ForegroundColor Cyan
Write-Host '  Read-only checks. Nothing will be changed, deleted or uploaded.'
Write-Host '  This takes a few minutes. You can keep using your PC.'
Write-Host ''

# Full required-file list: every collector, action script and lib
# module the audit/actions/bridge can reach. Checking only the
# first few let a partial unzip fail half-way through with a
# confusing missing-function error instead of this clear message.
$requiredFiles = @(
    'dashboard.html', 'actions.ps1', 'bridge-actions.ps1',
    'commands.ps1',
    'collect-results.ps1', 'collect-memory-storage.ps1',
    'collect-boot.ps1', 'collect-app-updates.ps1',
    'collect-battery.ps1', 'collect-documents.ps1',
    'collect-drive.ps1', 'collect-duplicates.ps1',
    'collect-relocate.ps1', 'collect-merge.ps1',
    'collect-photos.ps1',
    'lib\ApplyGate.ps1', 'lib\Boot.ps1', 'lib\Bootstrap.ps1',
    'lib\Common.ps1', 'lib\Declarative.ps1', 'lib\Duplicates.ps1',
    'lib\GameMode.ps1', 'lib\Hardening.ps1', 'lib\Journal.ps1',
    'lib\Maintain.ps1', 'lib\MergeFolders.ps1', 'lib\Memory.ps1',
    'lib\Network.ps1', 'lib\Next.ps1', 'lib\PhotoOrganiser.ps1',
    'lib\Processes.ps1',
    'lib\Relocate.ps1', 'lib\Storage.ps1'
)
$missingFiles = @($requiredFiles | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $root $_) -PathType Leaf)
})
if ($missingFiles.Count) {
    foreach ($needed in $missingFiles) {
        Write-Host "I can't find $needed next to WinTune.bat." -ForegroundColor Red
    }
    Write-Host 'Unzip the whole WinTune ZIP first (do not run from inside'
    Write-Host 'the ZIP), then double-click WinTune.bat in the unzipped folder.'
    exit 1
}

if ($Actions) {
    & (Join-Path $root 'actions.ps1')
    return
}

# --- Python: WINTUNE_PYTHON (WinTune.exe answering for itself)
# first, then the py launcher, then python on PATH. Each candidate
# is PROBED (must actually run the wintune_next core and report a
# version) -- a stale py launcher or a Microsoft Store python stub
# on PATH must not be trusted just for existing. ---
$pyCandidates = @()
if ($env:WINTUNE_PYTHON -and
        (Test-Path -LiteralPath $env:WINTUNE_PYTHON -PathType Leaf)) {
    $pyCandidates += @{ Exe = $env:WINTUNE_PYTHON; Args = @() }
}
if (Get-Command py -ErrorAction SilentlyContinue) {
    $pyCandidates += @{ Exe = 'py'; Args = @('-3') }
}
if (Get-Command python -ErrorAction SilentlyContinue) {
    $pyCandidates += @{ Exe = 'python'; Args = @() }
}
$pyExe = $null; $pyArgs = @(); $wtVersion = $null; $pyVersion = $null
foreach ($candidate in $pyCandidates) {
    try {
        $probeOut = & $candidate.Exe @($candidate.Args +
            @('-m', 'wintune_next', '--version')) 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $probeOut) { continue }
        $pyExe = $candidate.Exe; $pyArgs = @($candidate.Args)
        $wtVersion = (@($probeOut) | Select-Object -First 1).ToString().Trim()
        $versionOut = & $pyExe @($pyArgs + @('--version')) 2>&1
        if ($LASTEXITCODE -eq 0 -and $versionOut) {
            $pyVersion = (@($versionOut) |
                Select-Object -First 1).ToString().Trim()
        }
        break
    } catch { continue }
}
if (-not $pyExe) {
    Write-Host 'Python is not installed yet (or the WinTune core could' -ForegroundColor Yellow
    Write-Host 'not run) -- WinTune needs it for analysis.'
    Write-Host ''
    Write-Host '  1. Go to https://www.python.org/downloads/'
    Write-Host '  2. Download and run the installer.'
    Write-Host '  3. IMPORTANT: tick "Add python.exe to PATH" on the first screen.'
    Write-Host '  4. Then double-click WinTune.bat again.'
    Write-Host ''
    Write-Host 'WinTune will not install anything for you silently -- that'
    Write-Host 'choice stays yours.'
    exit 1
}
if ($wtVersion) { Write-Host "WinTune version: $wtVersion" }
if ($pyVersion) { Write-Host "Found $pyVersion" }

# --- Run the collectors, continuing past individual failures ---
$started = Get-Date
$steps = @(
    @{ Name = 'Network check (latency, jitter, bufferbloat)';
       Script = 'collect-results.ps1';
       Args = @('-SkipTests') + $(if ($SkipBufferbloat) { @('-SkipBufferbloat') } else { @() });
       Output = 'results.txt' },
    @{ Name = 'Memory, storage and processes check';
       Script = 'collect-memory-storage.ps1'; Args = @();
       Output = 'memory-storage-results.txt' },
    @{ Name = 'Boot and startup check';
       Script = 'collect-boot.ps1'; Args = @();
       Output = 'data\boot-results.txt' },
    @{ Name = 'App updates check (winget, read-only list)';
       Script = 'collect-app-updates.ps1'; Args = @();
       Output = 'data\app-updates.json' },
    @{ Name = 'Battery health check (read-only; desktops: no battery)';
       Script = 'collect-battery.ps1'; Args = @();
       Output = 'data\battery.json' }
)
$failed = @()
$stepNo = 0
foreach ($step in $steps) {
    $stepNo++
    Write-Host ''
    Write-Host "===== Step $stepNo of $($steps.Count): $($step.Name) =====" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    try {
        & (Join-Path $root $step.Script) @($step.Args)
    } catch {
        Write-Host "This check hit an error: $($_.Exception.Message)" -ForegroundColor Yellow
        $global:LASTEXITCODE = 1
    }
    $stepExit = $LASTEXITCODE
    $outPath = Join-Path $root $step.Output
    $fresh = (Test-Path $outPath) -and
        ((Get-Item $outPath).LastWriteTime -ge $started.AddSeconds(-5))
    if (-not $fresh -or $stepExit -ne 0) {
        $failed += $step.Name
        Write-Host "Note: $($step.Name) did not produce fresh results." -ForegroundColor Yellow
        Write-Host 'Continuing with the other checks anyway.'
    }
}

# --- Build the pre-loaded dashboard and open it ---
Write-Host ''
Write-Host '===== Building your results dashboard =====' -ForegroundColor Cyan
# Fresh files only: a stale result from a previous run must never
# be embedded as if it were measured just now.
$resultFiles = @(
    'results.txt', 'memory-storage-results.txt',
    'data\boot-results.txt', 'data\network-analysis.txt',
    'data\network-audit.json', 'data\boot-audit.json',
    'data\memory-audit.json', 'data\storage-scan.json',
    'data\process-census.json', 'data\network-probes.csv',
    'data\app-updates.json', 'data\battery.json'
) | ForEach-Object { Join-Path $root $_ } |
    Where-Object {
        (Test-Path -LiteralPath $_ -PathType Leaf) -and
        ((Get-Item -LiteralPath $_).LastWriteTime -ge
            $started.AddSeconds(-5))
    }

$resultsHtml = Join-Path $root 'WinTune-Results.html'
$makeArgs = @('-m', 'wintune_next', 'make-results',
              '--dashboard', (Join-Path $root 'dashboard.html'),
              '--work-dir', $root, '--record-history',
              '--out', $resultsHtml) + @($resultFiles)
& $pyExe @($pyArgs + @('-u') + $makeArgs)
$built = ($LASTEXITCODE -eq 0) -and (Test-Path $resultsHtml)

# --- Plain-English summary on the console too ---
Write-Host ''
Write-Host '===== Your headline result =====' -ForegroundColor Green
$topFix = $null
$resultsTxt = Join-Path $root 'results.txt'
if ((Test-Path -LiteralPath $resultsTxt -PathType Leaf) -and
        ((Get-Item -LiteralPath $resultsTxt).LastWriteTime -ge
            $started.AddSeconds(-5))) {
    $inFixes = $false
    foreach ($line in (Get-Content -LiteralPath $resultsTxt `
            -Encoding UTF8)) {
        if ($line -match 'Ranked fixes:') { $inFixes = $true; continue }
        if ($inFixes -and $line -match '^\s*1\.\s+(.+)$') {
            $topFix = $Matches[1].Trim(); break
        }
    }
}
if ($topFix) {
    Write-Host "Fix this first: $topFix"
} else {
    Write-Host 'Open the dashboard for your grades and ranked fixes.'
}
Write-Host 'Ignore: process-count scare numbers and registry/TCP "optimiser"'
Write-Host 'tweaks -- WinTune filters those placebos out on purpose.'
if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Host "Checks that did not finish: $($failed -join '; ')" -ForegroundColor Yellow
    Write-Host 'The dashboard still shows everything that did measure.'
}
Write-Host ''
Write-Host 'Nothing was changed on your PC by the audit. Applying any fix'
Write-Host 'is a separate, reviewed step with preview, journal and undo.'
Write-Host 'Privacy: WinTune-Results.html and the results files describe this'
Write-Host 'machine -- read them before sharing with anyone.'

if ($built -and -not $NoOpen -and -not $NoBridge) {
    # Serve the dashboard from 127.0.0.1 with a one-time token so fix
    # cards get Preview/Apply/Undo buttons -- no PowerShell needed.
    # The file on disk never contains the token. Blocks until the
    # user finishes / idle timeout / this window is closed. Any
    # failure falls back to the plain file + actions menu below.
    Write-Host ''
    Write-Host 'Opening your dashboard with action buttons...' -ForegroundColor Cyan
    Write-Host 'Preview a fix in the page, read the plan, click Apply --'
    Write-Host 'or copy the advanced command instead. Keep this window'
    Write-Host 'open while you use the buttons; close it to end.'
    & $pyExe @($pyArgs + @('-u', '-m', 'wintune_next', 'bridge',
        '--work-dir', $root, '--dashboard', $resultsHtml))
    if ($LASTEXITCODE -eq 0) {
        Write-Host 'Dashboard session ended. Nothing else changed.'
        return
    }
    Write-Host 'Action buttons could not start; opening the plain'
    Write-Host 'dashboard file instead (copy-command mode).'
    try { Start-Process $resultsHtml } catch { }
} elseif ($built -and -not $NoOpen) {
    Write-Host ''
    Write-Host 'Opening your dashboard in your browser...' -ForegroundColor Cyan
    try { Start-Process $resultsHtml }
    catch {
        Write-Host "Could not open it automatically. Double-click this file:"
        Write-Host "  $resultsHtml"
    }
} elseif ($built) {
    Write-Host ''
    Write-Host "Your dashboard is ready: $resultsHtml"
} else {
    Write-Host ''
    Write-Host 'The dashboard could not be built. Your raw results are in' -ForegroundColor Yellow
    Write-Host 'results.txt and memory-storage-results.txt -- or double-click'
    Write-Host 'dashboard.html and drop those files onto it manually.'
    exit 1
}

# --- Optional actions: Enter = finish, change nothing ---
if (-not $NoOpen -and (Test-Path (Join-Path $root 'actions.ps1'))) {
    Write-Host ''
    Write-Host 'Optional: organise loose files, find duplicates,'
    Write-Host 'relocate a heavy folder, or merge folders into one'
    Write-Host '-- each shows a plan first and'
    Write-Host 'only moves anything after you type APPLY.'
    try {
        $offer = Read-Host 'Type A for actions, or press Enter to finish'
    } catch { $offer = '' }
    if ($offer -eq 'A' -or $offer -eq 'a') {
        & (Join-Path $root 'actions.ps1')
    }
}
