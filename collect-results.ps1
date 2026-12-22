# WinTune laptop check -- one script, one results file.
#
# HOW TO USE (no git needed)
#   1. Download the ZIP from GitHub (green Code button -> Download ZIP),
#      unzip it, and open PowerShell inside the unzipped folder.
#   2. Run:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-results.ps1
#   3. Send results.txt back for assessment. Optionally also send
#      data\network-probes.csv. data\network-audit.json contains your
#      Wi-Fi network name and running-process names -- only share it if
#      you are happy to.
#
# READ-ONLY: this measures and writes result files only. It changes no
# settings, applies nothing, and never touches Defender/firewall/Update.

param(
    [switch]$SkipBufferbloat,
    [switch]$SkipTests
)

$ErrorActionPreference = 'Continue'

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
if (-not (Test-Path (Join-Path $root 'lib\Network.ps1'))) {
    Write-Host "I can't find lib\Network.ps1 next to this script." -ForegroundColor Red
    Write-Host "Put collect-results.ps1 inside the unzipped WinTune folder and run it again."
    $global:LASTEXITCODE = 1
    return
}
Set-Location $root

# --- Python: WINTUNE_PYTHON (set by WinTune.exe to itself, so the
# bundled analytics core answers -- no Python install needed), else
# prefer the py launcher, fall back to python on PATH ---
$script:PyExe = $null; $script:PyArgs = @()
if ($env:WINTUNE_PYTHON -and (Test-Path $env:WINTUNE_PYTHON)) {
    $script:PyExe = $env:WINTUNE_PYTHON
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $script:PyExe = 'py'; $script:PyArgs = @('-3')
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $script:PyExe = 'python'
}
function Invoke-WTPython {
    param([string[]]$PyCallArgs)
    if (-not $script:PyExe) {
        Write-Host "Python not found. Install it from python.org (tick 'Add python.exe to PATH'), then re-run."
        $script:CollectorFailed = $true
        return
    }
    & $script:PyExe @($script:PyArgs + @('-u') + $PyCallArgs)
    if ($LASTEXITCODE -ne 0) { $script:CollectorFailed = $true }
}

$script:CollectorFailed = $false
function Invoke-Step {
    param([string]$Title, [scriptblock]$Body)
    Write-Host ""
    Write-Host "===== $Title =====" -ForegroundColor Cyan
    try { & $Body }
    catch {
        Write-Host "STEP FAILED: $($_.Exception.Message)" -ForegroundColor Yellow
        $script:CollectorFailed = $true
    }
}

$resultsPath = Join-Path $root 'results.txt'
# Rename stale outputs aside first: a failed run must not leave last
# run's audit/analysis looking fresh to the dashboard.
foreach ($stale in @('data\network-audit.json',
                     'data\network-analysis.txt',
                     'data\network-report.json',
                     'data\network-dashboard.html')) {
    $stalePath = Join-Path $root $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}
# Transcript ownership: only stop a transcript WE started. If the
# user already had one running, Start-Transcript fails and the
# finally block must not stop theirs.
$script:TranscriptStarted = $false
try {
    Start-Transcript -Path $resultsPath -Force -ErrorAction Stop |
        Out-Null
    $script:TranscriptStarted = $true
} catch {
    Write-Host 'Note: could not start a transcript (one may already be running); results.txt may not be updated.'
    $script:CollectorFailed = $true
}

Write-Host "WinTune laptop check -- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Write-Host "PowerShell $($PSVersionTable.PSVersion)"
Write-Host "Read-only measurement. Nothing will be applied or changed."

# Load the PowerShell modules HERE, at the top level of this script.
# Do NOT move these dot-source lines into Invoke-Step, a function, or
# any other scriptblock: dot-sourcing inside a child scope defines the
# functions in that scope only, and they vanish when it returns --
# which is exactly the v1.0.1 bug ("Invoke-WTNetwork is not
# recognized" right after "Modules loaded OK").
. (Join-Path $root 'lib\Next.ps1')
. (Join-Path $root 'lib\Network.ps1')

# Verify the functions the steps below need actually exist now.
$requiredFunctions = @(
    'Invoke-WTNetwork', 'Invoke-WTNetworkProbe',
    'Invoke-WTBufferbloatTest', 'Export-WTNetworkAudit', 'Get-WTPath'
)
$missingFunctions = @($requiredFunctions | Where-Object {
    -not (Get-Command $_ -ErrorAction SilentlyContinue)
})
if ($missingFunctions.Count -gt 0) {
    Write-Host ""
    Write-Host "The PowerShell modules did not load properly." -ForegroundColor Red
    Write-Host "Missing functions: $($missingFunctions -join ', ')"
    Write-Host "Make sure collect-results.ps1 is inside the unzipped WinTune"
    Write-Host "folder (next to the lib folder), then run it again."
    Write-Host "Send results.txt back either way -- it shows what happened."
    if ($script:TranscriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
        $script:TranscriptStarted = $false
    }
    $global:LASTEXITCODE = 1
    return
}
Write-Host "Modules loaded OK (verified: $($requiredFunctions -join ', '))."

# First run? Create wintune.json from the balanced example so every
# step has a real config. It is gitignored, so `git pull` updates
# will never conflict with it, and it is yours to edit.
if (-not (Get-WTConfigPath)) {
    $example = Join-Path $root 'examples\balanced.json'
    if (Test-Path $example) {
        Copy-Item $example (Join-Path $root 'wintune.json')
        Write-Host "Created wintune.json from examples\balanced.json (edit it to customise; it is gitignored)."
    }
}

try {
    Invoke-Step 'Python version' { Invoke-WTPython @('--version') }
    Invoke-Step 'WinTune version' { Invoke-WTPython @('-m', 'wintune_next', '--version') }
    if (-not $SkipTests) {
        Invoke-Step 'Python test suite (expect: OK at the end)' {
            Invoke-WTPython @('-m', 'unittest', 'discover', '-s', 'tests')
        }
    }

    Invoke-Step 'Network audit (read-only)' {
        $audit = Invoke-WTNetwork -BenchmarkDns
        $auditPath = Join-Path (Get-WTPath 'data') 'network-audit.json'
        $audit | ConvertTo-Json -Depth 6 | Set-Content -Path $auditPath -Encoding UTF8
        Write-Host "Audit JSON saved to data\network-audit.json"
    }

    Invoke-Step 'Latency probe, idle (100 rounds, ~1-2 min)' {
        $null = Invoke-WTNetworkProbe -Count 100 -Load idle
    }

    Write-Host ""
    $answer = if ($SkipBufferbloat) { 'skip' } else { Read-Host "Bufferbloat test next: it probes idle, then asks you to start a big upload (game update / cloud backup / speed test) and press Enter. Press Enter to run it, or type skip" }
    if ($answer -ne 'skip') {
        Invoke-Step 'Bufferbloat test (idle vs loaded)' {
            Invoke-WTBufferbloatTest -Count 60
        }
    } else {
        Write-Host "Bufferbloat test skipped."
    }

    Invoke-Step 'Python network analysis of your real probes' {
        $probes = Join-Path $root 'data\network-probes.csv'
        $auditJson = Join-Path $root 'data\network-audit.json'
        if ((Test-Path $probes) -and (Test-Path $auditJson)) {
            # Capture explicitly and echo line by line: in v1.0.2 this
            # section came out blank in results.txt even though the
            # same command prints fine when run by hand. Writing each
            # line with Write-Host puts it in the transcript for sure,
            # and the text copy survives even if the transcript does not.
            $analysisArgs = @('-m', 'wintune_next', 'network-analyze',
                '--probes', $probes, '--audit', $auditJson,
                '--out', (Join-Path $root 'data\network-report.json'),
                '--html', (Join-Path $root 'data\network-dashboard.html'))
            if ($script:PyExe) {
                $analysisOut = & $script:PyExe @($script:PyArgs + @('-u') + $analysisArgs) 2>&1
                $analysisExit = $LASTEXITCODE
                $analysisLines = @($analysisOut | ForEach-Object { "$_" })
                foreach ($line in $analysisLines) { Write-Host $line }
                $analysisLines | Set-Content -Path (Join-Path $root 'data\network-analysis.txt') -Encoding UTF8
                if ($analysisExit -ne 0) {
                    Write-Host "Analysis exited with code $analysisExit -- send results.txt back, the output above shows why." -ForegroundColor Yellow
                    $script:CollectorFailed = $true
                }
            } else {
                Write-Host "Python not found, so the analysis cannot run. Install it from python.org, then re-run."
                $script:CollectorFailed = $true
            }
        } else {
            Write-Host "Probe/audit files missing, so there is nothing to analyse yet."
            $script:CollectorFailed = $true
        }
    }

    Write-Host ""
    Write-Host "===== DONE =====" -ForegroundColor Green
    Write-Host "Send results.txt back for assessment (plus data\network-probes.csv"
    Write-Host "if you can; data\network-audit.json only if you're happy to share it)."
}
finally {
    if ($script:TranscriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
        $script:TranscriptStarted = $false
    }
}
$global:LASTEXITCODE = if ($script:CollectorFailed) { 1 } else { 0 }
