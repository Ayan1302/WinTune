# WinTune memory + storage + processes check -- one script, one
# results file. (The script name stays collect-memory-storage.ps1.)
#
# HOW TO USE
#   If you already have the folder and use git:
#        git pull
#   Otherwise download the ZIP from GitHub (green Code button ->
#   Download ZIP) and unzip it. Then open PowerShell inside the
#   folder and run:
#        Set-ExecutionPolicy -Scope Process Bypass
#        .\collect-memory-storage.ps1
#   It measures memory, storage and running processes. The storage
#   scan can take a few minutes on a full drive -- let it finish,
#   don't close the window.
#
# PRIVACY -- READ THIS BEFORE SHARING ANYTHING
#   The results include file names, folder paths, app names and
#   process names from your machine (that is the point: they show
#   what is using your RAM, disk and CPU, and which processes are
#   running). Open memory-storage-results.txt and read it before
#   sending it to anyone. Same for data\memory-audit.json,
#   data\storage-scan.json and data\process-census.json.
#
# READ-ONLY: this measures and writes result files only. It changes
# no settings, applies nothing, deletes nothing, moves nothing, and
# never touches Defender/firewall/Update.

$ErrorActionPreference = 'Continue'

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
foreach ($module in @('lib\Memory.ps1', 'lib\Storage.ps1', 'lib\Processes.ps1')) {
    if (-not (Test-Path (Join-Path $root $module))) {
        Write-Host "I can't find $module next to this script." -ForegroundColor Red
        Write-Host "Put collect-memory-storage.ps1 inside the WinTune folder"
        Write-Host "(next to the lib folder), update with 'git pull' or a fresh"
        Write-Host "ZIP download, and run it again."
        $global:LASTEXITCODE = 1
        return
    }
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

# Run one Python analysis command and make sure its output lands in
# the transcript: capture it explicitly (2>&1) and echo it line by
# line with Write-Host, then check the exit code. In v1.0.2 this kind
# of section came out blank in the results file even though the same
# command prints fine when run by hand; the capture-and-echo pattern
# (v1.0.3) is what fixed it, so keep it.
function Invoke-WTPythonAnalysis {
    param([string]$InputPath, [string[]]$AnalysisArgs)
    if (-not (Test-Path $InputPath)) {
        Write-Host "Input file missing ($InputPath), so there is nothing to analyse yet."
        Write-Host "That usually means the audit/scan step above failed -- send"
        Write-Host "memory-storage-results.txt back, it shows what happened."
        $script:CollectorFailed = $true
        return
    }
    if (-not $script:PyExe) {
        Write-Host "Python not found, so the analysis cannot run. Install it from python.org (tick 'Add python.exe to PATH'), then re-run."
        $script:CollectorFailed = $true
        return
    }
    $analysisOut = & $script:PyExe @($script:PyArgs + @('-u') + $AnalysisArgs) 2>&1
    $analysisExit = $LASTEXITCODE
    foreach ($line in @($analysisOut | ForEach-Object { "$_" })) {
        Write-Host $line
    }
    if ($analysisExit -ne 0) {
        Write-Host "Analysis exited with code $analysisExit -- send memory-storage-results.txt back, the output above shows why." -ForegroundColor Yellow
        $script:CollectorFailed = $true
    }
}

$resultsPath = Join-Path $root 'memory-storage-results.txt'
# Rename stale JSON outputs aside first: a failed audit/scan/census must
# not leave last run's file to be analysed or embedded as fresh.
foreach ($stale in @('data\memory-audit.json',
                     'data\storage-scan.json',
                     'data\process-census.json')) {
    $stalePath = Join-Path $root $stale
    if (Test-Path -LiteralPath $stalePath) {
        Move-Item -LiteralPath $stalePath `
            -Destination "$stalePath.stale" -Force `
            -ErrorAction SilentlyContinue
    }
}
# Transcript ownership: only stop a transcript WE started.
$script:TranscriptStarted = $false
try {
    Start-Transcript -Path $resultsPath -Force -ErrorAction Stop |
        Out-Null
    $script:TranscriptStarted = $true
} catch {
    Write-Host 'Note: could not start a transcript (one may already be running); memory-storage-results.txt may not be updated.'
    $script:CollectorFailed = $true
}

Write-Host "WinTune memory + storage + processes check -- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Write-Host "PowerShell $($PSVersionTable.PSVersion)"
Write-Host "Read-only measurement. Nothing will be applied, changed, moved or deleted."
Write-Host ""
Write-Host "PRIVACY: these results include file names, folder paths, app" -ForegroundColor Yellow
Write-Host "names and process names from this machine. Review" -ForegroundColor Yellow
Write-Host "memory-storage-results.txt before sharing it with anyone." -ForegroundColor Yellow

# Load the PowerShell modules HERE, at the top level of this script.
# Do NOT move these dot-source lines into Invoke-Step, a function, or
# any other scriptblock: dot-sourcing inside a child scope defines the
# functions in that scope only, and they vanish when it returns --
# which is exactly the v1.0.2 bug ("Invoke-WTMemory is not
# recognized" right after "Modules loaded OK").
. (Join-Path $root 'lib\Memory.ps1')
. (Join-Path $root 'lib\Storage.ps1')
. (Join-Path $root 'lib\Processes.ps1')

# Verify the functions the steps below need actually exist now.
$requiredFunctions = @('Invoke-WTMemory', 'Invoke-WTStorage', 'Invoke-WTProcesses', 'Get-WTPath')
$missingFunctions = @($requiredFunctions | Where-Object {
    -not (Get-Command $_ -ErrorAction SilentlyContinue)
})
if ($missingFunctions.Count -gt 0) {
    Write-Host ""
    Write-Host "The PowerShell modules did not load properly." -ForegroundColor Red
    Write-Host "Missing functions: $($missingFunctions -join ', ')"
    Write-Host "Make sure collect-memory-storage.ps1 is inside the WinTune"
    Write-Host "folder (next to the lib folder), update with 'git pull' or a"
    Write-Host "fresh ZIP download, then run it again."
    Write-Host "Send memory-storage-results.txt back either way -- it shows what happened."
    if ($script:TranscriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
        $script:TranscriptStarted = $false
    }
    $global:LASTEXITCODE = 1
    return
}
Write-Host "Modules loaded OK (verified: $($requiredFunctions -join ', '))."

try {
    Invoke-Step 'Python version' { Invoke-WTPython @('--version') }
    Invoke-Step 'WinTune version' { Invoke-WTPython @('-m', 'wintune_next', '--version') }

    Invoke-Step 'Memory audit (read-only)' {
        $audit = Invoke-WTMemory
        $auditPath = Join-Path (Get-WTPath 'data') 'memory-audit.json'
        if ($null -ne $audit) {
            $audit | ConvertTo-Json -Depth 10 | Set-Content -Path $auditPath -Encoding UTF8
            Write-Host "Audit JSON saved to data\memory-audit.json"
        } else {
            Write-Host "The memory audit returned nothing to save -- the Python" -ForegroundColor Yellow
            Write-Host "analysis below will be skipped. Send the results file back." -ForegroundColor Yellow
            $script:CollectorFailed = $true
        }
    }

    Invoke-Step 'Storage scan (read-only, may take a few minutes)' {
        Write-Host "Scanning... this only reads file names and sizes. Nothing is"
        Write-Host "deleted or moved. Let it finish."
        $scan = Invoke-WTStorage
        $scanPath = Join-Path (Get-WTPath 'data') 'storage-scan.json'
        if ($null -ne $scan) {
            $scan | ConvertTo-Json -Depth 10 | Set-Content -Path $scanPath -Encoding UTF8
            Write-Host "Scan JSON saved to data\storage-scan.json"
        } else {
            Write-Host "The storage scan returned nothing to save -- the Python" -ForegroundColor Yellow
            Write-Host "analysis below will be skipped. Send the results file back." -ForegroundColor Yellow
            $script:CollectorFailed = $true
        }
    }

    Invoke-Step 'Process census (read-only)' {
        Write-Host "Counting and categorising running processes. Nothing is"
        Write-Host "closed, killed or changed -- this only looks."
        $census = Invoke-WTProcesses
        $censusPath = Join-Path (Get-WTPath 'data') 'process-census.json'
        if ($null -ne $census) {
            $census | ConvertTo-Json -Depth 10 | Set-Content -Path $censusPath -Encoding UTF8
            Write-Host "Census JSON saved to data\process-census.json"
        } else {
            Write-Host "The process census returned nothing to save -- the Python" -ForegroundColor Yellow
            Write-Host "analysis below will be skipped. Send the results file back." -ForegroundColor Yellow
            $script:CollectorFailed = $true
        }
    }

    Invoke-Step 'Python process analysis of your census' {
        $censusJson = Join-Path $root 'data\process-census.json'
        Invoke-WTPythonAnalysis -InputPath $censusJson -AnalysisArgs @(
            '-m', 'wintune_next', 'process-audit', '--census', $censusJson)
    }

    Invoke-Step 'Python memory analysis of your audit' {
        $auditJson = Join-Path $root 'data\memory-audit.json'
        Invoke-WTPythonAnalysis -InputPath $auditJson -AnalysisArgs @(
            '-m', 'wintune_next', 'memory-audit', '--audit', $auditJson)
    }

    Invoke-Step 'Python storage analysis of your scan' {
        $scanJson = Join-Path $root 'data\storage-scan.json'
        Invoke-WTPythonAnalysis -InputPath $scanJson -AnalysisArgs @(
            '-m', 'wintune_next', 'storage-analyze', '--scan', $scanJson)
    }

    Write-Host ""
    Write-Host "===== DONE =====" -ForegroundColor Green
    Write-Host "Nothing was applied, changed, moved or deleted -- this only measured."
    Write-Host "Files written:"
    Write-Host "  memory-storage-results.txt   (this transcript)"
    Write-Host "  data\memory-audit.json"
    Write-Host "  data\storage-scan.json"
    Write-Host "  data\process-census.json"
    Write-Host ""
    Write-Host "PRIVACY REMINDER: these files include file names, folder paths," -ForegroundColor Yellow
    Write-Host "app names and process names. Open memory-storage-results.txt," -ForegroundColor Yellow
    Write-Host "read it through, and only then send it back for assessment." -ForegroundColor Yellow
}
finally {
    if ($script:TranscriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
        $script:TranscriptStarted = $false
    }
}
$global:LASTEXITCODE = if ($script:CollectorFailed) { 1 } else { 0 }
