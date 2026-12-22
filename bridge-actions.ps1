# WinTune dashboard bridge actions -- structured JSON in/out.
#
# Called ONLY by the local bridge server (wintune_next/bridge.py),
# which WinTune.exe / WinTune.bat start on 127.0.0.1 with a one-time
# token. This script is not a user entry point: the request arrives
# as a JSON file (never interpolated into a command line) and the
# result leaves as one WINTUNE-BRIDGE-JSON:{...} line.
#
# Same safety contract as actions.ps1: plan first (read-only),
# apply only with a plan the bridge stored server-side after the
# user saw the summary and clicked Apply, journal-first, verified,
# undo by journal, quarantine never deletes, protected paths /
# shortcuts / game/app/system folders refused by lib/ checks.
# Controlled Folder Access blocks stop before any move with calm
# allow-app guidance -- never turn Defender or CFA off.

param(
    [Parameter(Mandatory)][string]$RequestPath
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
Set-Location $root

function Send-WTBridgeResult {
    param([hashtable]$Result)
    $json = $Result | ConvertTo-Json -Depth 8 -Compress
    Write-Output "WINTUNE-BRIDGE-JSON:$json"
}

try {
    $req = Get-Content -LiteralPath $RequestPath -Raw |
        ConvertFrom-Json
} catch {
    Send-WTBridgeResult @{ ok = $false
        message = 'Invalid bridge request. Nothing was changed.' }
    return
}

foreach ($lib in @('lib\Storage.ps1', 'lib\Duplicates.ps1',
                   'lib\Relocate.ps1', 'lib\Network.ps1')) {
    if (-not (Test-Path (Join-Path $root $lib))) {
        Send-WTBridgeResult @{ ok = $false
            message = "I can't find $lib next to bridge-actions.ps1. Re-run WinTune.exe / WinTune.bat from the unzipped folder." }
        return
    }
}
# Dot-source at top level (scope-safe; see collect-results.ps1).
. (Join-Path $root 'lib\Storage.ps1')
. (Join-Path $root 'lib\Duplicates.ps1')
. (Join-Path $root 'lib\Relocate.ps1')
. (Join-Path $root 'lib\Network.ps1')

function Get-WTBridgePlanSummary {
    param([object[]]$Plan, [string]$Destination)
    $totalMB = 0.0
    foreach ($entry in @($Plan)) {
        if ($null -ne $entry.size_mb) {
            $totalMB += [double]$entry.size_mb }
    }
    $preview = @($Plan | Select-Object -First 10 | ForEach-Object {
        @{ from = [string]$_.from; to = [string]$_.to } })
    return @{
        count = @($Plan).Count
        total_mb = [math]::Round($totalMB, 1)
        destination = $Destination
        preview = $preview
        more = [math]::Max(0, @($Plan).Count - 10)
    }
}

function Test-WTBridgeCfa {
    <# Returns calm CFA guidance string, or $null if not blocking. #>
    param([object[]]$Plan)
    try { $pre = Get-WTStoragePlanPreflight -Plan $Plan }
    catch { return $null }
    if (-not $pre.cfa_blocking) { return $null }
    return ('Stopped before moving anything: Windows Controlled ' +
        'Folder Access is protecting this folder, and this app is ' +
        'not in its allowed list yet. That protection is doing its ' +
        'job -- do NOT turn it or Defender off. To allow WinTune ' +
        'through: Windows Security > Virus & threat protection > ' +
        'Ransomware protection > Allow an app through Controlled ' +
        'folder access > add WinTune.exe (or powershell.exe for ' +
        'the .bat path), then preview again. Your plan is unchanged.')
}


function ConvertTo-WTBridgeCalmError {
    <# Map raw Windows/PowerShell errors to mom-calm copy.
       Raw text travels separately as `details` for the dashboard
       Advanced/details toggle; it is never the main message. #>
    param([string]$Raw)
    if ($Raw -match '(?i)controlled folder access|ransomware protection') {
        return @{ error_code = 'controlled_folder_access'
            message = 'Stopped before changing anything: Windows Controlled Folder Access is protecting this folder, and WinTune is not in its allowed list yet. That protection is doing its job -- do not turn it or Defender off. To allow WinTune: Windows Security > Virus & threat protection > Ransomware protection > Allow an app through Controlled folder access, add WinTune.exe (or powershell.exe for the .bat path), then preview again. Nothing was changed.' }
    }
    if ($Raw -match '(?i)cim resource|access to a cim|set-netconnectionprofile|networkcategory|not running powershell elevated|requires elevation|administrator permission|0x80041003|access denied|access is denied|unauthorizedaccess|permission denied') {
        return @{ error_code = 'admin_required'; requires_admin = $true
            message = 'This one needs administrator permission. Nothing was changed. Choose "Reopen WinTune with permission" and Windows will ask you to approve; WinTune then reopens this same results dashboard, and you preview and confirm again before anything changes.' }
    }
    if ($Raw -match '(?i)relocation refused:\s*(.+?)\s*Nothing moved\.?$') {
        return @{ error_code = 'relocate_refused'
            message = "WinTune will not move this folder. $($Matches[1]) Nothing was moved." }
    }
    return @{ error_code = 'action_failed'
        message = 'WinTune stopped before finishing that step, so it did not apply the change. Nothing was changed unless an Undo button or journal is shown. You can preview again, or open the technical details below if you want help diagnosing it.' }
}

function Invoke-WTBridgeOrganise {
    param($Req)
    if ($Req.phase -eq 'plan') {
        $label = ''
        $invokeArgs = @{}
        if ($Req.params.target -eq 'documents') {
            $label = 'Documents'
            $inventory = Get-WTDocumentsInventory
            $planResult = Get-WTDocumentsPlan -Inventory $inventory
        } else {
            $folder = if ($Req.params.target -eq 'downloads') {
                Join-Path $env:USERPROFILE 'Downloads'
            } else { [string]$Req.params.path }
            if (-not (Test-Path -LiteralPath $folder `
                    -PathType Container)) {
                return @{ ok = $false
                    message = "Folder not found: $folder -- nothing done." }
            }
            $label = $folder
            $inventory = Get-WTDriveInventory -Root $folder
            $planResult = Get-WTDrivePlan -Inventory $inventory
            $invokeArgs = @{
                allowed_source_roots = @($inventory.root)
                allowed_destination_roots = @(
                    (Join-Path $inventory.root 'Organised'))
            }
        }
        $plan = @($planResult.plan)
        $summary = Get-WTBridgePlanSummary $plan `
            "Organised\<Category>\<Year> under $label"
        $summary.label = $label
        $cfa = Test-WTBridgeCfa $plan
        return @{ ok = $true; summary = $summary
                  plan = @{ entries = $plan; invoke = $invokeArgs }
                  message = if ($plan.Count -eq 0) {
                      "Good news: no loose files to organise in $label. This folder is already tidy."
                  } elseif ($cfa) { $cfa } else {
                      "Preview only -- nothing has moved. Apply will file $($plan.Count) file(s) as shown, journal-first, with an Undo button afterwards."
                  } }
    }
    $plan = @($Req.plan.entries)
    $cfa = Test-WTBridgeCfa $plan
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $invokeArgs = @{}
    if ($Req.plan.invoke.allowed_source_roots) {
        $invokeArgs.AllowedSourceRoots =
            @($Req.plan.invoke.allowed_source_roots)
        $invokeArgs.AllowedDestinationRoots =
            @($Req.plan.invoke.allowed_destination_roots)
    }
    $result = Invoke-WTStoragePlan -Plan $plan -Apply @invokeArgs
    return @{ ok = $true; count = $result.count
              journal_path = $result.journal_path
              undo_kind = 'storage'
              message = "Done: $($result.count) file(s) organised. Nothing was deleted; Undo puts everything back." }
}

function Invoke-WTBridgeDuplicates {
    param($Req)
    if ($Req.phase -eq 'plan') {
        $folder = if ($Req.params.path) {
            [string]$Req.params.path
        } else { Join-Path $env:USERPROFILE 'Downloads' }
        if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
            return @{ ok = $false
                message = "Folder not found: $folder -- nothing done." }
        }
        $scan = Get-WTDuplicateScan -Roots @($folder)
        $planResult = Get-WTDuplicatePlan -Scan $scan
        $plan = @($planResult.plan)
        $summary = Get-WTBridgePlanSummary $plan `
            'WinTune-Quarantine on the same drive (a move, never a delete)'
        $summary.groups = @($planResult.groups).Count
        $summary.reclaimable_gb = $planResult.reclaimable_gb
        $summary.label = $folder
        $cfa = Test-WTBridgeCfa $plan
        return @{ ok = $true; summary = $summary
                  plan = @{ entries = $plan; folder = $folder }
                  message = if ($plan.Count -eq 0) {
                      'Good news: no verified duplicates found here. Nothing to quarantine.'
                  } elseif ($cfa) { $cfa } else {
                      "Preview only -- nothing has moved. One copy of each file always stays in place; Apply quarantines $($plan.Count) extra cop(ies). Space is reclaimed only when YOU later delete the quarantine folder."
                  } }
    }
    $plan = @($Req.plan.entries)
    $cfa = Test-WTBridgeCfa $plan
    if ($cfa) { return @{ ok = $false; message = $cfa } }
    $quarantineRoots = @($plan | ForEach-Object {
        ([string]$_.to).Substring(0, 2) + '\WinTune-Quarantine'
    } | Select-Object -Unique)
    $result = Invoke-WTStoragePlan -Plan $plan -Apply `
        -AllowedSourceRoots @([string]$Req.plan.folder) `
        -AllowedDestinationRoots $quarantineRoots `
        -AllowOrganisedSources
    return @{ ok = $true; count = $result.count
              journal_path = $result.journal_path
              undo_kind = 'storage'
              message = "Done: $($result.count) extra cop(ies) quarantined -- nothing deleted. Undo restores every copy." }
}

function Invoke-WTBridgeRelocate {
    param($Req)
    $source = [string]$Req.params.source
    $destParent = [string]$Req.params.destination_parent
    if ($Req.phase -eq 'plan') {
        # Cross-drive is previewable from the dashboard (v1.15.0):
        # validate WITH -AllowCrossDrive so the user sees the real
        # plan (size/count/free space) plus strong warnings, and
        # Apply stays locked behind the acknowledgement checkbox.
        # Every other refusal still surfaces specific + calm.
        $check = Get-WTRelocatePlan -Source $source `
            -DestinationParent $destParent -LeaveShortcut `
            -AllowCrossDrive
        if (-not $check.ok) {
            return Send-WTBridgeRelocateRefusal $check
        }
        try {
            # Dry-run: validates + measures + free-space check,
            # moves nothing.
            $dry = Move-WTFolder -Source $source `
                -DestinationParent $destParent -LeaveShortcut `
                -AllowCrossDrive
        } catch {
            return ConvertTo-WTBridgeRelocateFailure `
                ([string]$_.Exception.Message) $null
        }
        $cross = [bool]$dry.plan.cross_drive
        $totalBytes = [long]$dry.stats.total_bytes
        $freeBytes = $dry.destination_free_bytes
        $sizeGb = [math]::Round($totalBytes / 1GB, 2)
        $freeGb = if ($null -ne $freeBytes) {
            [math]::Round([long]$freeBytes / 1GB, 2) } else { $null }
        $message = if ($cross) {
            ("Preview only -- nothing has moved. This move copies " +
             "every byte: $($dry.stats.file_count) file(s), " +
             "$sizeGb GB, from $source to " +
             "$($dry.plan.destination)" +
             $(if ($null -ne $freeGb) {
                 " (destination drive has $freeGb GB free)" }
               else { '' }) +
             ". It can take a long time for a big folder. Close " +
             "the game/app and launcher using it first; a launcher " +
             "may need relinking afterwards. A shortcut is left " +
             "where the folder was, the copy is verified, and Undo " +
             "copies it back (also a long copy). Tick the " +
             "understanding box below to unlock Apply.")
        } else {
            'Preview only -- nothing has moved. Apply moves the whole folder, leaves a shortcut where it was, verifies, and offers Undo. Close apps using files inside it first; project files with absolute paths may need relinking.'
        }
        return @{ ok = $true
                  summary = @{
                      count = $dry.stats.file_count
                      total_mb = [math]::Round(
                          [double]$totalBytes / 1MB, 1)
                      total_bytes = $totalBytes
                      total_gb = $sizeGb
                      destination = [string]$dry.plan.destination
                      destination_free_bytes = $freeBytes
                      destination_free_gb = $freeGb
                      source = $source
                      cross_drive = $cross
                      requires_acknowledgement = $cross
                      warnings = @($dry.plan.warnings)
                      label = $source
                      preview = @(@{ from = $source
                                     to = [string]$dry.plan.destination })
                      more = 0 }
                  plan = @{ source = $source
                            destination_parent = $destParent
                            allow_cross_drive = $cross
                            total_bytes = $totalBytes
                            file_count = $dry.stats.file_count }
                  message = $message }
    }
    # Apply: only the server-side stored plan decides whether
    # cross-drive was previewed/acknowledged; re-validate paths,
    # protected folders and free space before anything moves.
    $allowCross = [bool]$Req.plan.allow_cross_drive
    $check = Get-WTRelocatePlan -Source $source `
        -DestinationParent $destParent -LeaveShortcut `
        -AllowCrossDrive:$allowCross
    if (-not $check.ok) {
        return Send-WTBridgeRelocateRefusal $check
    }
    $journalDir = Join-Path $root 'backups\relocate'
    $started = Get-Date
    try {
        $result = Move-WTFolder -Source $source `
            -DestinationParent $destParent -LeaveShortcut `
            -AllowCrossDrive:$allowCross -Apply
    } catch {
        $journalPath = $null
        if (Test-Path -LiteralPath $journalDir) {
            $newest = Get-ChildItem -LiteralPath $journalDir `
                -Filter 'relocate-*.json' -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTime -ge $started.AddSeconds(-2) } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($newest) { $journalPath = $newest.FullName }
        }
        return ConvertTo-WTBridgeRelocateFailure `
            ([string]$_.Exception.Message) $journalPath
    }
    $cross = [bool]$result.plan.cross_drive
    return @{ ok = $true; journal_path = $result.journal_path
              undo_kind = 'relocate'
              cross_drive = $cross
              total_bytes = [long]$result.stats.total_bytes
              source = $source
              destination = [string]$result.plan.destination
              message = if ($cross) {
                  'Done: folder copied to the other drive and verified, shortcut left behind. Undo copies every byte back, so it can also take a long time.'
              } else {
                  'Done: folder moved and verified, shortcut left behind. Undo moves it back.' } }
}

function Send-WTBridgeRelocateRefusal {
    param($Check)
    $details = @($Check.refusal_details | ForEach-Object {
        @{ code = [string]$_.code; message = [string]$_.message
           calm = [string]$_.calm
           suggestion = [string]$_.suggestion } })
    $why = ($details | ForEach-Object {
        "$($_.calm) $($_.suggestion)" }) -join ' '
    $code = if (@($details | Where-Object {
            $_.code -eq 'insufficient_space' }).Count) {
        'insufficient_space' } else { 'relocate_refused' }
    return @{ ok = $false; error_code = $code
              refusals = $details
              message = "WinTune will not move this folder. $why Nothing was moved."
              details = (@($Check.refusals) -join ' ') }
}

function ConvertTo-WTBridgeRelocateFailure {
    <# Calm failure/partial state: never auto-delete, journal named. #>
    param([string]$Raw, [string]$JournalPath)
    if ($Raw -match '(?i)not enough free space') {
        return @{ ok = $false; error_code = 'insufficient_space'
                  journal_path = $JournalPath
                  message = 'Not enough free space on the destination drive for this folder, so WinTune did not start (or finish) the copy. Nothing was auto-deleted. Free up space on that drive yourself, or choose a destination drive with more room, then preview again.'
                  details = $Raw }
    }
    $journalNote = if ($JournalPath) {
        " The journal records the exact state: $JournalPath."
    } else { '' }
    return @{ ok = $false; error_code = 'relocate_failed'
              journal_path = $JournalPath
              message = ("The move did not finish cleanly, so treat " +
                  "both locations with care: the original may still " +
                  "be intact and a partial copy may exist at the " +
                  "destination. Nothing was auto-deleted.$journalNote " +
                  "Check both folders before retrying or deleting " +
                  "anything yourself; close apps using the folder " +
                  "first.")
              details = $Raw }
}

function Invoke-WTBridgeNetwork {
    param($Req)
    $change = [string]$Req.params.change
    $dns = @('1.1.1.1', '9.9.9.9')
    if ($Req.params.dns_servers) {
        $dns = @($Req.params.dns_servers | ForEach-Object {
            [string]$_ })
    }
    $what = switch ($change) {
        'DnsServers' { "Set DNS to $($dns -join ', '). Menus/logins/browsing may feel faster; in-game ping does not change." }
        'NetworkProfilePrivate' { 'Set your home network profile Public -> Private. Home network only -- keep Public on cafe/airport Wi-Fi.' }
        'NicPowerSavingOff' { 'Stop Windows powering down the network adapter. WARNING: Wi-Fi may briefly disconnect/reconnect as the adapter resets.' }
    }
    if ($Req.phase -eq 'plan') {
        # Dry-run prints the exact plan and changes nothing.
        Invoke-WTNetworkApply -Change $change -DnsServers $dns | Out-Null
        return @{ ok = $true
                  summary = @{ count = 1; total_mb = 0
                               destination = $what; label = $change
                               preview = @(); more = 0 }
                  plan = @{ change = $change; dns_servers = $dns }
                  message = "Preview only -- nothing has changed. $what Journal written first on Apply; Undo restores the exact previous setting. Network fixes need administrator permission to apply; if this WinTune session does not have it, the dashboard will offer to reopen WinTune with permission -- nothing changes until you preview and confirm again." }
    }
    $journalDir = Join-Path $root 'backups\network'
    $before = @()
    if (Test-Path $journalDir) {
        $before = @(Get-ChildItem $journalDir -Filter 'network-*.json' |
            ForEach-Object { $_.FullName })
    }
    Invoke-WTNetworkApply -Change $change -DnsServers $dns -Apply |
        Out-Null
    $journalPath = $null
    if (Test-Path $journalDir) {
        $new = Get-ChildItem $journalDir -Filter 'network-*.json' |
            Where-Object { $before -notcontains $_.FullName } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($new) { $journalPath = $new.FullName }
    }
    return @{ ok = $true; journal_path = $journalPath
              undo_kind = 'network'
              message = "Done: $what Re-run the network check to prove it helped; Undo restores the previous setting." }
}


function Invoke-WTBridgeMeasure {
    <# Read-only before/after proof metrics (v1.13.0). Only the
       requested checks run; failures yield $null, never a guess.
       No paths, usernames or IP addresses leave this function. #>
    param($Req)
    $checks = @($Req.params.checks | ForEach-Object { [string]$_ })
    $metrics = @{}
    if ($checks -contains 'dns') {
        $times = @()
        foreach ($i in 1..5) {
            try {
                $sw = [System.Diagnostics.Stopwatch]::StartNew()
                Resolve-DnsName -Name 'one.one.one.one' -Type A `
                    -DnsOnly -ErrorAction Stop | Out-Null
                $sw.Stop(); $times += $sw.Elapsed.TotalMilliseconds
            } catch { }
        }
        $metrics.dns_ms = if ($times.Count) {
            [math]::Round((Get-WTMedian ([double[]]$times)), 1)
        } else { $null }
    }
    if ($checks -contains 'profile') {
        try {
            $metrics.profile = [string](
                Get-NetConnectionProfile -ErrorAction Stop |
                Select-Object -First 1).NetworkCategory
        } catch { $metrics.profile = $null }
    }
    if ($checks -contains 'nic') {
        try {
            $active = Get-NetAdapter -ErrorAction Stop |
                Where-Object Status -eq 'Up' | Select-Object -First 1
            $pm = Get-NetAdapterPowerManagement -Name $active.Name `
                -ErrorAction SilentlyContinue
            $metrics.nic_allow_turn_off = if ($pm) {
                ConvertTo-WTNicAllowTurnOff `
                    $pm.AllowComputerToTurnOffDevice
            } else { $null }
        } catch { $metrics.nic_allow_turn_off = $null }
    }
    if ($checks -contains 'gateway') {
        $metrics.gateway_jitter_ms = $null
        $metrics.gateway_loss_pct = $null
        try {
            $cfg = Get-NetIPConfiguration -ErrorAction Stop |
                Where-Object { $_.IPv4DefaultGateway } |
                Select-Object -First 1
            $gateway = [string]$cfg.IPv4DefaultGateway.NextHop
            $times = @(); $sent = 10
            foreach ($i in 1..$sent) {
                $reply = Test-Connection -ComputerName $gateway `
                    -Count 1 -ErrorAction SilentlyContinue
                if ($reply) {
                    $times += [double]$reply.ResponseTime
                }
            }
            if ($times.Count -ge 2) {
                $diffs = @()
                for ($i = 1; $i -lt $times.Count; $i++) {
                    $diffs += [math]::Abs($times[$i] - $times[$i-1])
                }
                $metrics.gateway_jitter_ms = [math]::Round(
                    ($diffs | Measure-Object -Average).Average, 1)
                $metrics.gateway_loss_pct = [math]::Round(
                    100.0 * ($sent - $times.Count) / $sent, 1)
            }
        } catch { }
    }
    return @{ ok = $true; metrics = $metrics
              message = 'Measured read-only for before/after proof.' }
}

function Invoke-WTBridgeUndo {
    param($Req)
    $kind = [string]$Req.params.kind
    $journal = [string]$Req.params.journal_path
    switch ($kind) {
        'storage' { Undo-WTStoragePlan -JournalPath $journal | Out-Null }
        'relocate' { Undo-WTFolderMove -JournalPath $journal | Out-Null }
        'network' { Undo-WTNetworkApply -JournalPath $journal | Out-Null }
        default {
            return @{ ok = $false
                message = "Unknown undo type '$kind'. Nothing was changed." }
        }
    }
    $cross = $false
    if ($kind -eq 'relocate') {
        try {
            $j = Get-Content -LiteralPath $journal -Raw |
                ConvertFrom-Json
            $cross = [bool]($j.PSObject.Properties['same_drive'] -and
                -not $j.same_drive)
        } catch { }
    }
    return @{ ok = $true; cross_drive = $cross
              message = if ($cross) {
                  'Undone: folder copied back to its original drive and the shortcut removed.'
              } else {
                  'Undone: everything is back where it started.' } }
}

try {
    $result = switch ([string]$req.action) {
        'organise' { Invoke-WTBridgeOrganise $req }
        'duplicates' { Invoke-WTBridgeDuplicates $req }
        'relocate' { Invoke-WTBridgeRelocate $req }
        'network' { Invoke-WTBridgeNetwork $req }
        'undo' { Invoke-WTBridgeUndo $req }
        'measure' { Invoke-WTBridgeMeasure $req }
        default {
            @{ ok = $false
               message = "Unknown action '$($req.action)'. Nothing was changed." }
        }
    }
    Send-WTBridgeResult $result
} catch {
    $raw = [string]$_.Exception.Message
    $calm = ConvertTo-WTBridgeCalmError $raw
    $result = @{ ok = $false; message = $calm.message
                 details = $raw; error_code = $calm.error_code }
    if ($calm.requires_admin) { $result.requires_admin = $true }
    Send-WTBridgeResult $result
}
