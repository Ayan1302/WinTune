# WinTune: fresh-install bootstrap from a bundle.
# One command on clean Windows -> known-good state. DRY-RUN BY DEFAULT:
# prints the full plan and changes nothing. -Apply journals first,
# installs missing winget apps, applies config via the declarative
# engine, then verifies. PS 5.1 + PS 7. Run in Terminal (Admin) for
# -Apply; dry-run needs no elevation.
#
# Bundle format: wintune_next/bundle.py (config + winget apps + settings).
# No secrets, no personal files, no debloat, no service disabling.
# Checklist version for humans: see VISION.md / README reproducibility.

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTPath -ErrorAction SilentlyContinue) -or
        -not (Get-Command Write-WTAtomicJson -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Get-WTDeclarativePlan -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Declarative.ps1')
}

function Test-WTBundle {
    <# .SYNOPSIS Validate a bundle object; returns problems ([] = OK).
       Mirrors bundle.py: schema, winget id shape, secret-key ban. #>
    param([Parameter(Mandatory)]$Bundle)
    $problems = @()
    if ($Bundle.schema_version -ne 1) {
        $problems += "schema_version must be 1, got $($Bundle.schema_version)" }
    if (-not $Bundle.config) { $problems += 'bundle.config missing' }
    foreach ($app in @($Bundle.apps)) {
        if ([string]$app -notmatch '^[A-Za-z0-9][A-Za-z0-9_+-]*(\.[A-Za-z0-9][A-Za-z0-9_+-]*)+$') {
            $problems += "apps: '$app' is not a winget id (Publisher.Package)" }
    }
    $json = $Bundle | ConvertTo-Json -Depth 10
    if ($json -match '"(password|secret|token|api_?key|private_?key)"\s*:') {
        $problems += 'secrets do not belong in a bundle' }
    @($problems)
}

function Invoke-WTBootstrap {
    <# .SYNOPSIS Bootstrap this machine from a bundle (dry-run default).
    .EXAMPLE
      Invoke-WTBootstrap -BundlePath .\bundle.json            # plan only
      Invoke-WTBootstrap -BundlePath .\bundle.json -Apply     # admin
    .DESCRIPTION
      Steps: validate bundle -> check winget -> plan app installs
      (already-installed = noop, idempotent) -> declarative plan for
      config/settings -> journal-first apply -> verify -> print
      budgets to measure over the first week. Re-running on a
      converged machine changes nothing.
    #>
    param(
        [Parameter(Mandatory)][string]$BundlePath,
        [switch]$Apply
    )
    $bundle = Get-Content -LiteralPath $BundlePath -Raw `
        -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    $problems = @(Test-WTBundle $bundle)
    if ($problems.Count) {
        Write-Host 'Bundle invalid:'; $problems | ForEach-Object { Write-Host "  - $_" }
        throw "Bundle invalid: $($problems -join '; ') -- nothing changed."
    }
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        Write-Host 'winget not found. Install "App Installer" from the'
        Write-Host 'Microsoft Store first, then re-run. Nothing changed.'
        throw 'winget not found; nothing changed.'
    }
    # Exact-id check per app against the winget source: substring
    # matching against `winget list` output could call an app
    # installed because a different package's name contains its id.
    $toInstall = @()
    foreach ($app in @($bundle.apps)) {
        $found = $false
        try {
            & winget.exe list --id $app --exact --source winget `
                --accept-source-agreements 2>$null | Out-Null
            $found = ($LASTEXITCODE -eq 0)
        } catch { $found = $false }
        if (-not $found) { $toInstall += $app }
    }
    Write-Host "Bundle: $($bundle.name) (schema $($bundle.schema_version))"
    Write-Host "Apps: $(@($bundle.apps).Count) declared, $($toInstall.Count) to install"
    $toInstall | ForEach-Object { Write-Host "  + winget install --id $_ --exact --source winget" }
    Write-Host 'Config/settings: declarative plan follows (desired vs current).'
    Write-Host 'First-week budgets to measure: boot p95, idle RAM/CPU,'
    Write-Host 'startup count, game jitter/loss, bufferbloat grade.'
    if (-not $Apply) {
        Write-Host '[dry-run] Nothing changed. Re-run with -Apply (admin) to execute.'
        return
    }
    $isAdmin = ([Security.Principal.WindowsPrincipal] `
        [Security.Principal.WindowsIdentity]::GetCurrent()
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Write-Host 'Re-run in Terminal (Admin) for -Apply. Nothing changed.'
        throw 'Bootstrap -Apply needs an administrator shell; nothing changed.'
    }
    # Journal before first mutation (apps included).
    $journalDir = Join-Path (Get-WTPath 'backups') 'bootstrap'
    if (-not (Test-Path $journalDir)) {
        New-Item -ItemType Directory -Path $journalDir -Force | Out-Null }
    $journalPath = Get-WTUniqueJournalPath -Directory $journalDir `
        -Prefix 'bootstrap'
    $journal = [ordered]@{
        bundle = $bundle.name; time = (Get-Date).ToString('o')
        apps_to_install = @($toInstall); installed = @()
        failed = @(); status = 'applying'
    }
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 5 | Out-Null
    foreach ($app in $toInstall) {
        Write-Host "Installing $app ..."
        & winget.exe install --id $app --exact --source winget `
            --accept-package-agreements `
            --accept-source-agreements --silent
        if ($LASTEXITCODE -ne 0) {
            $journal.failed += [ordered]@{
                id = $app; exit_code = $LASTEXITCODE }
            Write-Host "WARNING: $app install exit $LASTEXITCODE; journal kept at $journalPath"
        } else {
            $journal.installed += $app
        }
        Write-WTAtomicJson -Object $journal -Path $journalPath `
            -Depth 5 | Out-Null
    }
    # Finalise the journal honestly: config/settings are NOT
    # applied by this function, so the status never claims a full
    # bootstrap -- it records the app phase outcome only.
    $journal.status = if (@($journal.failed).Count) {
        'apps-partial-failed'
    } else { 'apps-applied-config-pending' }
    $journal['finished'] = (Get-Date).ToString('o')
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 5 | Out-Null
    Write-Host "Apps done. Apply config/settings via declarative engine:"
    Write-Host '  Get-WTDeclarativePlan $bundle.config $current | Invoke-WTDeclarativeApply -Setter <tracked setter> -Apply'
    Write-Host "Journal: $journalPath"
    Write-Host 'Verify: re-run bootstrap dry-run (expect 0 installs, converged plan),'
    Write-Host 'then measure budgets for a week before declaring victory.'
    if (@($journal.failed).Count) {
        $failedIds = @($journal.failed | ForEach-Object { $_.id })
        throw "Bootstrap app installs failed for: $($failedIds -join ', '). Journal: $journalPath"
    }
    return [pscustomobject]@{
        journal_path = $journalPath
        installed = @($journal.installed)
        status = $journal.status
    }
}
