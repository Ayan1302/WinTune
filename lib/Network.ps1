# WinTune: network audit + latency probes for gaming
# (CS2 / Valorant). Drop-in: copy to lib\Network.ps1, add 'Network' to the
# module list in wintune.ps1, add a `network` command dispatching to
# Invoke-WTNetwork. Compatible with Windows PowerShell 5.1 and PS 7.
#
# Philosophy, same as WinTune: measure -> decide -> apply (journal-first,
# with undo) -> watch drift. Audit and probes are READ-ONLY. The only
# mutations available are three small, reversible, journalled changes
# (DNS servers, home network profile, NIC power saving), each dry-run by
# default. Nothing here disables Defender/firewall/services, and the
# suggestion engine is filtered against placebo "latency fix" registry
# hacks (Nagle, NetworkThrottlingIndex, TCP optimizers -- see
# NETWORK.md for why they do nothing for UDP game traffic).
#
# What matters for CS2/Valorant, in order: jitter + loss, latency under
# load (bufferbloat), the local link (Wi-Fi vs Ethernet), routing to the
# actual Mumbai/Singapore server. Headline ping and DNS are context.

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/Network.Tests.ps1)
# ---------------------------------------------------------------------------

# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue) -or
        -not (Get-Command Write-WTAtomicJson -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

function ConvertTo-WTNicAllowTurnOff {
    <# .SYNOPSIS Normalise AllowComputerToTurnOffDevice to $true/$false/$null.
       On PS 5.1 the property is a NetAdapterPowerManagement.Setting enum
       (Enabled/Disabled/Unsupported), NOT a Boolean -- assigning $false
       throws a cast error (found on real hardware, v1.0.3). Accept enum,
       string, bool, or numeric forms from any host/version. #>
    param($Value)
    if ($null -eq $Value) { return $null }
    if ($Value -is [bool]) { return $Value }
    switch ("$Value".Trim().ToLowerInvariant()) {
        'enabled'     { return $true }
        'true'        { return $true }
        '1'           { return $true }
        'disabled'    { return $false }
        'false'       { return $false }
        '0'           { return $false }
        default       { return $null }  # Unsupported / unknown: report, don't guess
    }
}

function Set-WTNicAllowTurnOff {
    <# .SYNOPSIS Set NIC 'allow computer to turn off this device' via the
       Setting enum, then re-read and verify the state actually changed. #>
    param([Parameter(Mandatory)][string]$Name,
          [Parameter(Mandatory)][bool]$Allow)
    $pm = Get-NetAdapterPowerManagement -Name $Name -ErrorAction Stop
    $wanted = if ($Allow) { 'Enabled' } else { 'Disabled' }
    $enumType = 'Microsoft.PowerShell.Cmdletization.GeneratedTypes.NetAdapterPowerManagement.Setting' -as [type]
    if ($enumType) {
        $pm.AllowComputerToTurnOffDevice = [Enum]::Parse($enumType, $wanted)
    } else {
        # Host without the generated enum type: string assignment lets
        # PowerShell coerce; never assign a bare Boolean (cast error).
        $pm.AllowComputerToTurnOffDevice = $wanted
    }
    $pm | Set-NetAdapterPowerManagement -ErrorAction Stop
    $check = Get-NetAdapterPowerManagement -Name $Name -ErrorAction Stop
    $now = ConvertTo-WTNicAllowTurnOff $check.AllowComputerToTurnOffDevice
    if ($now -ne $Allow) {
        throw "NIC power saving on $Name did not verify: wanted allow_turn_off=$Allow, re-read $($check.AllowComputerToTurnOffDevice)."
    }
    Write-Host "Verified: NIC power saving (allow turn off) on $Name is now $now."
}

function Get-WTPercentile {
    param([double[]]$Values, [double]$Percentile = 95)
    if (-not $Values -or $Values.Count -eq 0) { return $null }
    $s = @($Values | Sort-Object)
    if ($s.Count -eq 1) { return [double]$s[0] }
    $rank = ($Percentile / 100) * ($s.Count - 1)
    $lo = [math]::Floor($rank); $hi = [math]::Ceiling($rank)
    if ($lo -eq $hi) { return [double]$s[[int]$rank] }
    return [double]($s[$lo] + ($s[$hi] - $s[$lo]) * ($rank - $lo))
}

function Get-WTJitter {
    # Mean absolute successive difference: packet-to-packet variation,
    # which is what game interpolation has to hide. Order matters.
    param([double[]]$RttsInOrder)
    if (-not $RttsInOrder -or $RttsInOrder.Count -lt 2) { return $null }
    $sum = 0.0
    for ($i = 1; $i -lt $RttsInOrder.Count; $i++) {
        $sum += [math]::Abs($RttsInOrder[$i] - $RttsInOrder[$i - 1])
    }
    return $sum / ($RttsInOrder.Count - 1)
}

function Get-WTProbeSummary {
    <# .SYNOPSIS Summarise probe samples for one endpoint.
       Samples: objects with RttMs ($null = lost packet). #>
    param([object[]]$Samples)
    $rtts = @($Samples | Where-Object { $null -ne $_.RttMs } |
              ForEach-Object { [double]$_.RttMs })
    $n = @($Samples).Count
    $lost = $n - $rtts.Count
    $med = if ($rtts.Count) { Get-WTMedian $rtts } else { $null }
    [pscustomobject]@{
        Samples  = $n
        Lost     = $lost
        LossPct  = if ($n) { [math]::Round(100 * $lost / $n, 2) } else { 0 }
        MedianMs = if ($null -ne $med) { [math]::Round($med, 1) } else { $null }
        P95Ms    = if ($rtts.Count) { [math]::Round((Get-WTPercentile $rtts 95), 1) } else { $null }
        MinMs    = if ($rtts.Count) { [math]::Round(($rtts | Measure-Object -Minimum).Minimum, 1) } else { $null }
        MaxMs    = if ($rtts.Count) { [math]::Round(($rtts | Measure-Object -Maximum).Maximum, 1) } else { $null }
        JitterMs = if ($rtts.Count -gt 1) { [math]::Round((Get-WTJitter $rtts), 1) } else { $null }
    }
}

function ConvertFrom-WTPingText {
    <# .SYNOPSIS Parse Windows/Linux ping output into samples.
       Summary lines are ignored so packets are not double-counted. #>
    param([Parameter(Mandatory)][string]$Text, [string]$Endpoint = 'unknown')
    $out = @()
    foreach ($line in ($Text -split "`r?`n")) {
        $low = $line.ToLowerInvariant()
        if ($low -match 'statistics|packets:|round trip') { continue }
        # NOTE: do not chain two -match operators with -and here: the
        # second -match overwrites $Matches, losing the captured RTT
        # (first CI run caught exactly that: every reply parsed as 0).
        # Capture with [regex]::Match so the groups survive.
        $m = [regex]::Match($line, 'time([=<])\s*([\d.]+)\s*ms',
                            'IgnoreCase')
        if ($m.Success -and
            $low -match 'reply from|bytes from|icmp_seq') {
            $v = [double]$m.Groups[2].Value
            if ($m.Groups[1].Value -eq '<') { $v = [math]::Min($v, 0.5) }
            $out += [pscustomobject]@{ Endpoint = $Endpoint; RttMs = $v }
        } elseif ($low -match 'request timed out|destination .*unreachable|general failure') {
            $out += [pscustomobject]@{ Endpoint = $Endpoint; RttMs = $null }
        }
    }
    @($out)
}

function ConvertFrom-WTTracertText {
    <# .SYNOPSIS Parse tracert/traceroute output.
       A timed-out hop usually means ICMP rate-limiting at that router,
       not broken forwarding -- later hops answering proves traffic
       passes. Do not escalate to the ISP over a silent middle hop. #>
    param([Parameter(Mandatory)][string]$Text)
    $hops = @()
    foreach ($line in ($Text -split "`r?`n")) {
        if ($line -notmatch '^\s*(\d+)\s+(.*)$') { continue }
        $hop = [int]$Matches[1]; $rest = $Matches[2]
        if ($rest -match 'Tracing route|over a maximum') { continue }
        $times = @([regex]::Matches($rest, '<?\s*([\d.]+)\s*ms') |
                   ForEach-Object { [double]$_.Groups[1].Value })
        $ip = $null
        if ($rest -match '\(?(\d{1,3}(?:\.\d{1,3}){3})\)?') { $ip = $Matches[1] }
        $hops += [pscustomobject]@{
            Hop = $hop; Ip = $ip; TimesMs = $times
            Timeout = ($times.Count -eq 0)
        }
    }
    @($hops)
}

function Test-WTForbiddenNetworkSuggestion {
    <# .SYNOPSIS Myth filter: $true if text suggests a placebo/security cut.
       Negated warnings ("do not disable Defender") are allowed. #>
    param([Parameter(Mandatory)][string]$Text)
    $t = $Text.ToLowerInvariant()
    $t = [regex]::Replace($t, "(do not|never|don't)[^.]*", '')
    $patterns = @('tcpackfrequency', 'tcpnodelay', 'nagle',
                  'networkthrottlingindex', 'systemresponsiveness',
                  'tcp optimizer', 'disable (the )?(firewall|defender)',
                  'turn off (the )?(firewall|defender)', 'disable ipv6')
    foreach ($p in $patterns) { if ($t -match $p) { return $true } }
    return $false
}

function Get-WTNetworkEndpoints {
    <# .SYNOPSIS Probe endpoints: anycast baselines + configured game servers.
       Game server addresses are NEVER hardcoded (Riot/Valve rotate them;
       CS2 uses Steam Datagram Relay). Add yours in config network.endpoints
       as "valorant-mumbai=203.0.113.10" -- get the address from the
       in-game net graph / CS2 console `status` / Resource Monitor while
       in a match (see NETWORK.md). Bengaluru->Mumbai ~15-30 ms and
       Bengaluru->Singapore ~45-65 ms are healthy-route expectations. #>
    param($Config, [string]$Gateway)
    $eps = @(
        [pscustomobject]@{ Name = 'cloudflare-dns'; Host = '1.1.1.1'; Kind = 'anycast' }
        [pscustomobject]@{ Name = 'google-dns';     Host = '8.8.8.8'; Kind = 'anycast' }
        [pscustomobject]@{ Name = 'quad9-dns';      Host = '9.9.9.9'; Kind = 'anycast' }
    )
    if ($Gateway) {
        $eps = @([pscustomobject]@{ Name = 'gateway'; Host = $Gateway; Kind = 'local' }) + $eps
    }
    $net = Get-WTOpt $Config 'network' $null
    foreach ($entry in @(Get-WTOpt $net 'endpoints' @())) {
        if ($entry -match '^([^=]+)=(.+)$') {
            $eps += [pscustomobject]@{ Name = $Matches[1].Trim()
                                       Host = $Matches[2].Trim(); Kind = 'game' }
        } elseif ($entry) {
            $eps += [pscustomobject]@{ Name = $entry; Host = $entry; Kind = 'custom' }
        }
    }
    @($eps)
}

# ---------------------------------------------------------------------------
# Audit (read-only)
# ---------------------------------------------------------------------------

function Get-WTWifiInfo {
    # netsh is the reliable source for band/channel/signal on Windows;
    # Get-NetAdapter alone does not expose them consistently.
    $info = [ordered]@{ connected = $false }
    try {
        $raw = netsh wlan show interfaces 2>$null | Out-String
        if ($raw -match 'State\s*:\s*connected') {
            $info.connected = $true
            if ($raw -match 'SSID\s*:\s*(.+)')        { $info.ssid = $Matches[1].Trim() }
            if ($raw -match 'Band\s*:\s*(.+)')        { $info.band = $Matches[1].Trim() }
            if ($raw -match 'Channel\s*:\s*(\d+)')    { $info.channel = [int]$Matches[1] }
            if ($raw -match 'Signal\s*:\s*(\d+)%')    { $info.signal_pct = [int]$Matches[1] }
            if ($raw -match 'Radio type\s*:\s*(.+)')  { $info.radio = $Matches[1].Trim() }
            if ($raw -match 'Receive rate \(Mbps\)\s*:\s*([\d.]+)') {
                $info.receive_rate_mbps = [double]$Matches[1] }
            if ($raw -match 'Transmit rate \(Mbps\)\s*:\s*([\d.]+)') {
                $info.transmit_rate_mbps = [double]$Matches[1] }
        }
    } catch { }
    [pscustomobject]$info
}

function Get-WTDnsBenchmark {
    <# .SYNOPSIS Time resolution via current + candidate resolvers.
       DNS speed affects menus/logins/browsing, NOT in-game ping.
       Reported honestly as such everywhere it is shown. #>
    param([string[]]$Servers = @('1.1.1.1', '8.8.8.8', '9.9.9.9'),
          [string]$Name = 'one.one.one.one', [int]$Rounds = 5)
    $results = @()
    foreach ($server in $Servers) {
        $times = @()
        for ($i = 0; $i -lt $Rounds; $i++) {
            try {
                $sw = [System.Diagnostics.Stopwatch]::StartNew()
                Resolve-DnsName -Name $Name -Server $server -Type A `
                    -DnsOnly -ErrorAction Stop | Out-Null
                $sw.Stop(); $times += $sw.Elapsed.TotalMilliseconds
            } catch { }
        }
        $results += [pscustomobject]@{
            Server = $server
            MedianMs = if ($times.Count) {
                [math]::Round((Get-WTMedian ([double[]]$times)), 1) } else { $null }
            Failures = $Rounds - $times.Count
        }
    }
    @($results)
}

function Get-WTBackgroundConnections {
    <# .SYNOPSIS Per-process established connections (bandwidth hog hints).
       Windows has no cheap per-process bandwidth counter without ETW;
       connection counts + interface throughput + your own knowledge of
       updaters/backups identify hogs honestly. For exact per-process
       rates use Resource Monitor's Network tab during a match. #>
    $byProcess = @{}
    try {
        foreach ($c in Get-NetTCPConnection -State Established -ErrorAction Stop) {
            try { $name = (Get-Process -Id $c.OwningProcess -ErrorAction Stop).ProcessName }
            catch { $name = "pid $($c.OwningProcess)" }
            if (-not $byProcess.ContainsKey($name)) { $byProcess[$name] = 0 }
            $byProcess[$name]++
        }
    } catch { }
    @($byProcess.GetEnumerator() | Sort-Object Value -Descending |
      ForEach-Object { [pscustomobject]@{ Process = $_.Key; Connections = $_.Value } })
}

function Get-WTNetworkAudit {
    <# .SYNOPSIS Read-only network audit in the shape the Python
       analytics expect (wintune_next/network.py recommend_network). #>
    param($Config, [switch]$BenchmarkDns)
    if (-not $Config) { $Config = Get-WTConfig -Optional }

    $adapters = @()
    $gateway = $null; $dnsServers = @(); $mtu = $null
    $ipv6Global = $false; $profile = $null
    try {
        foreach ($a in Get-NetAdapter -ErrorAction Stop) {
            $adapters += [ordered]@{
                name = $a.Name; media_type = [string]$a.MediaType
                status = [string]$a.Status
                link_speed_mbps = if ($a.LinkSpeed -match '([\d.]+)\s*(\w+)') {
                    $v = [double]$Matches[1]
                    if ($Matches[2] -like 'G*') { $v * 1000 } else { $v }
                } else { $null }
                duplex = [string]$a.FullDuplex
            }
        }
    } catch { }
    try {
        $cfg = Get-NetIPConfiguration -ErrorAction Stop |
               Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1
        if ($cfg) {
            $gateway = [string]$cfg.IPv4DefaultGateway.NextHop
            $dnsServers = @($cfg.DNSServer.ServerAddresses)
            $iface = Get-NetIPInterface -InterfaceIndex $cfg.InterfaceIndex `
                        -AddressFamily IPv4 -ErrorAction SilentlyContinue
            if ($iface) { $mtu = [int]$iface.NlMtu }
            $ipv6Global = [bool]($cfg.IPv6Address |
                Where-Object { $_.IPAddress -notlike 'fe80*' })
        }
    } catch { }
    try {
        $profile = [string](Get-NetConnectionProfile -ErrorAction Stop |
                    Select-Object -First 1).NetworkCategory
    } catch { }

    $wifi = Get-WTWifiInfo

    # NIC power management + advanced properties: REPORTED, not changed.
    # Interrupt moderation / EEE / flow control are A/B-test candidates
    # only with measured evidence; blind toggling is placebo territory.
    $allowTurnOff = $null; $advanced = [ordered]@{}
    try {
        $active = Get-NetAdapter -ErrorAction Stop |
                  Where-Object Status -eq 'Up' | Select-Object -First 1
        if ($active) {
            $pm = Get-NetAdapterPowerManagement -Name $active.Name `
                      -ErrorAction SilentlyContinue
            if ($pm) { $allowTurnOff = ConvertTo-WTNicAllowTurnOff $pm.AllowComputerToTurnOffDevice }
            foreach ($prop in Get-NetAdapterAdvancedProperty -Name $active.Name `
                                  -ErrorAction SilentlyContinue) {
                $key = switch -Regex ($prop.DisplayName) {
                    'Interrupt Moderation'      { 'interrupt_moderation' }
                    'Energy Efficient|EEE'      { 'energy_efficient_ethernet' }
                    'Flow Control'              { 'flow_control' }
                    'Receive Side Scaling|RSS'  { 'rss' }
                    default { $null }
                }
                if ($key) { $advanced[$key] = [string]$prop.DisplayValue }
            }
        }
    } catch { }

    # Delivery Optimisation: report peer sharing; the fix offered is
    # bandwidth limits in Settings, never disabling Windows Update.
    # Missing key/value = Windows default, not an error. Guard with
    # Test-Path + SilentlyContinue: -ErrorAction Stop inside try/catch
    # still lands in transcripts as a TerminatingError (v1.0.2 noise).
    $doPeer = $null; $doNote = 'default (key absent)'
    $doKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\DeliveryOptimization\Config'
    if (Test-Path $doKey) {
        $doProps = Get-ItemProperty -Path $doKey -ErrorAction SilentlyContinue
        if ($doProps -and $null -ne $doProps.DODownloadMode) {
            # 0 = HTTP only, 1/2/3 = peering modes.
            $doPeer = ($doProps.DODownloadMode -in 1, 2, 3)
            $doNote = "DODownloadMode=$($doProps.DODownloadMode)"
        }
    }

    # Game Mode / HAGS are already reported by lib/Gaming.ps1; repeated
    # here so the network audit JSON is self-contained for Python.
    $gameMode = $null; $hags = $null
    try {
        $gm = Get-ItemProperty 'HKCU:\Software\Microsoft\GameBar' `
                  -Name AutoGameModeEnabled -ErrorAction SilentlyContinue
        $gameMode = if ($gm) { $gm.AutoGameModeEnabled -ne 0 } else { $true }
    } catch { $gameMode = $true }  # Windows default is on
    try {
        $gd = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' `
                  -Name HwSchMode -ErrorAction SilentlyContinue
        $hags = ($gd -and $gd.HwSchMode -eq 2)
    } catch { $hags = $false }

    $dnsMedian = $null; $dnsBench = @(); $dnsBenchNote = $null
    if ($BenchmarkDns -and -not $gateway) {
        # No default gateway = no active connection; a benchmark
        # would just report failures and imply a DNS problem.
        $dnsBenchNote = 'skipped (no active connection / no default gateway)'
    } elseif ($BenchmarkDns) {
        $dnsBench = @(Get-WTDnsBenchmark)
        $current = $dnsBench | Where-Object { $dnsServers -contains $_.Server } |
                   Select-Object -First 1
        if ($current) { $dnsMedian = $current.MedianMs }
    }

    [pscustomobject][ordered]@{
        adapters = $adapters
        wifi = $wifi
        dns = [ordered]@{ servers = $dnsServers
                          median_resolution_ms = $dnsMedian
                          benchmark = $dnsBench
                          benchmark_note = $dnsBenchNote }
        mtu = $mtu
        ipv6 = [ordered]@{ enabled = $true; has_global_address = $ipv6Global }
        network_profile = $profile
        nic = [ordered]@{ allow_turn_off = $allowTurnOff }
        advanced = $advanced
        delivery_optimisation = [ordered]@{ peer_sharing = $doPeer; note = $doNote }
        game_mode = $gameMode
        hags = $hags
        gateway = $gateway
        background_connections = @(Get-WTBackgroundConnections)
    }
}

function Export-WTNetworkAudit {
    param([string]$Path = (Join-Path (Get-WTPath 'data') 'network-audit.json'),
          [switch]$BenchmarkDns)
    Get-WTNetworkAudit -BenchmarkDns:$BenchmarkDns |
        ConvertTo-Json -Depth 6 | Set-Content -Path $Path -Encoding UTF8
    $Path
}

# ---------------------------------------------------------------------------
# Probes (read-only measurement)
# ---------------------------------------------------------------------------

function Invoke-WTNetworkProbe {
    <# .SYNOPSIS Probe endpoints interleaved, append samples to CSV.
    .DESCRIPTION
      Interleaving endpoints round-robin avoids time-of-test bias (all
      gateway probes first, all game probes during a spike). ICMP echo
      is a proxy: game traffic is UDP and some routers deprioritise
      ICMP, so treat absolute values as approximate and *comparisons*
      (idle vs loaded, evening vs day, A vs B) as the real signal.
    .EXAMPLE
      Invoke-WTNetworkProbe -Count 100 -Load idle
      Invoke-WTNetworkProbe -Count 100 -Load up   # while upload saturates
    #>
    param(
        [int]$Count = 60,
        [ValidateSet('idle', 'down', 'up', 'both', 'unknown')]
        [string]$Load = 'idle',
        [int]$IntervalMs = 200,
        [int]$TimeoutMs = 1000,
        [string]$OutCsv = (Join-Path (Get-WTPath 'data') 'network-probes.csv'),
        $Config
    )
    if (-not $Config) { $Config = Get-WTConfig -Optional }
    $audit = Get-WTNetworkAudit -Config $Config
    $endpoints = Get-WTNetworkEndpoints -Config $Config -Gateway $audit.gateway
    $medium = if ($audit.wifi.connected) { 'wifi' } else { 'ethernet' }
    $ping = New-Object System.Net.NetworkInformation.Ping
    $rows = @()
    for ($i = 0; $i -lt $Count; $i++) {
        foreach ($ep in $endpoints) {
            $rtt = $null
            try {
                $reply = $ping.Send($ep.Host, $TimeoutMs)
                if ($reply.Status -eq 'Success') { $rtt = [double]$reply.RoundtripTime }
            } catch { $rtt = $null }
            $rows += [pscustomobject][ordered]@{
                Time = (Get-Date).ToString('o'); Endpoint = $ep.Name
                RttMs = $rtt; Load = $Load; Medium = $medium
            }
        }
        if ($IntervalMs -gt 0) { Start-Sleep -Milliseconds $IntervalMs }
    }
    $exists = Test-Path $OutCsv
    $rows | Export-Csv -Path $OutCsv -NoTypeInformation -Append:$exists -Encoding UTF8
    foreach ($ep in $endpoints) {
        $s = Get-WTProbeSummary @($rows | Where-Object Endpoint -eq $ep.Name)
        Write-Host ("{0,-22} median {1} ms  p95 {2} ms  jitter {3} ms  loss {4}%" -f `
            $ep.Name, $s.MedianMs, $s.P95Ms, $s.JitterMs, $s.LossPct)
    }
    Write-Host "Samples appended to $OutCsv (load=$Load, medium=$medium)"
    @($rows)
}

function Invoke-WTBufferbloatTest {
    <# .SYNOPSIS Idle vs loaded latency -- the gaming test that matters.
    .DESCRIPTION
      Probes idle, then asks you to saturate the link (start a game
      update / cloud backup upload / speed test in another window --
      upload first, it's the usual killer on Indian home plans), probes
      again, and reports the p95 delta. Grade: A <5ms, B <15, C <30,
      D <60, F >=60. D/F means SQM (CAKE/fq_codel) on the router is
      worth more than any PC tweak. See NETWORK.md.
    #>
    param([int]$Count = 60, $Config)
    Write-Host 'Phase 1/2: idle probes (keep the link quiet)...'
    $idle = Invoke-WTNetworkProbe -Count $Count -Load idle -Config $Config
    Write-Host ''
    Write-Host 'Phase 2/2: saturate the link now -- start a big upload'
    Write-Host '(cloud backup, game update, or a speed test), wait for it'
    Write-Host 'to ramp, then press Enter.'
    [void](Read-Host)
    $loaded = Invoke-WTNetworkProbe -Count $Count -Load up -Config $Config
    foreach ($name in @($idle.Endpoint | Select-Object -Unique)) {
        $i = Get-WTProbeSummary @($idle   | Where-Object Endpoint -eq $name)
        $l = Get-WTProbeSummary @($loaded | Where-Object Endpoint -eq $name)
        if ($null -eq $i.P95Ms -or $null -eq $l.P95Ms) { continue }
        $delta = [math]::Round($l.P95Ms - $i.P95Ms, 1)
        $grade = if ($delta -lt 5) { 'A' } elseif ($delta -lt 15) { 'B' }
                 elseif ($delta -lt 30) { 'C' } elseif ($delta -lt 60) { 'D' }
                 else { 'F' }
        $sign = if ($delta -ge 0) { '+' } else { '' }
        Write-Host ("{0,-22} idle p95 {1} ms -> loaded p95 {2} ms  ({3}{4} ms, bufferbloat grade {5})" -f `
            $name, $i.P95Ms, $l.P95Ms, $sign, $delta, $grade)
    }
}

function Test-WTTracerouteTarget {
    <# .SYNOPSIS A tracert target must be a plain IP literal or
       hostname. Option-shaped ('-h', '--help'), whitespace, and
       shell metacharacters are refused: the value is handed to a
       native exe, where a leading dash would be parsed as a flag. #>
    param([AllowEmptyString()][string]$Target)
    if (-not $Target -or $Target.StartsWith('-')) { return $false }
    if (Test-WTIPAddressText $Target) { return $true }
    if ($Target.Length -gt 253) { return $false }
    return ($Target -match '^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$')
}

function Invoke-WTTraceroute {
    <# .SYNOPSIS Traceroute to an endpoint, parsed + honestly annotated. #>
    param([Parameter(Mandatory)][string]$Target)
    if (-not (Test-WTTracerouteTarget $Target)) {
        throw "Refusing traceroute target '$Target': give a plain IP address or hostname (no options, spaces, or symbols)."
    }
    $raw = & tracert.exe -d -w 1000 $Target 2>$null | Out-String
    if ($LASTEXITCODE -ne 0 -and -not $raw) {
        throw "tracert to $Target failed (exit $LASTEXITCODE)."
    }
    $hops = ConvertFrom-WTTracertText $raw
    foreach ($h in $hops) {
        $times = if ($h.Timeout) { '* * * (ICMP filtered/rate-limited; ' +
                     'not proof of a fault)' }
                 else { ($h.TimesMs -join ' ms, ') + ' ms' }
        Write-Host ("{0,3}  {1,-18} {2}" -f $h.Hop, $h.Ip, $times)
    }
    Write-Host 'Look for: where latency jumps and stays jumped (that hop'
    Write-Host 'onward), and whether the route trombones via a far city.'
    @($hops)
}

# ---------------------------------------------------------------------------
# Suggestions (dry-run) + journalled apply/undo for three safe changes
# ---------------------------------------------------------------------------

function Get-WTNetworkSuggestions {
    <# .SYNOPSIS Dry-run suggestions from an audit (+ optional summaries).
       Mirrors the top Python rules; Python is the deep version. Every
       suggestion passes the myth filter before it can be shown. #>
    param([Parameter(Mandatory)]$Audit, [object[]]$ProbeRows = @())
    $suggestions = @()
    $gw = Get-WTProbeSummary @($ProbeRows | Where-Object Endpoint -eq 'gateway')
    if ($Audit.wifi.connected -and ($gw.JitterMs -gt 5 -or $gw.P95Ms -gt 25)) {
        $suggestions += [pscustomobject]@{
            Title = 'Ethernet for ranked, or 5/6 GHz Wi-Fi close to the AP'
            Evidence = "Gateway over Wi-Fi: jitter $($gw.JitterMs) ms, p95 $($gw.P95Ms) ms."
            Impact = 'Removes retransmission jitter spikes in CS2/Valorant.'
            Risk = 'low - cable or settings, fully reversible' }
    }
    if ($Audit.dns.median_resolution_ms -gt 60) {
        $suggestions += [pscustomobject]@{
            Title = 'Benchmark DNS resolvers (menus/logins, not match ping)'
            Evidence = "Median resolution $($Audit.dns.median_resolution_ms) ms."
            Impact = 'Snappier menus/browsing; zero in-game ping change.'
            Risk = 'low - journalled apply/undo available' }
    }
    if ($Audit.network_profile -eq 'Public') {
        $suggestions += [pscustomobject]@{
            Title = 'Set home network profile to Private (home only)'
            Evidence = 'Profile is Public on this connection.'
            Impact = 'No ping change; restores home discovery/sharing.'
            Risk = 'low - reversible; keep Public on untrusted Wi-Fi' }
    }
    if ($Audit.nic.allow_turn_off -and $gw.JitterMs -gt 3) {
        $suggestions += [pscustomobject]@{
            Title = 'A/B test NIC power saving off'
            Evidence = "Power saving on; gateway jitter $($gw.JitterMs) ms."
            Impact = 'Possibly removes wake-up spikes; unproven until A/B.'
            Risk = 'low - journalled apply/undo available' }
    }
    @($suggestions | Where-Object {
        -not (Test-WTForbiddenNetworkSuggestion ($_.Title + '. ' + $_.Evidence)) })
}


function Wait-WTAdapterReconnect {
    <# .SYNOPSIS Poll briefly for an adapter to come back after a
       power-management change reset it. Changing NIC power settings
       can bounce the adapter: Wi-Fi drops and may take seconds to
       reconnect (or need a manual reconnect). Returns $true only
       when the adapter is Up AND a default gateway is present --
       connectivity is never claimed on the setting change alone. #>
    param([Parameter(Mandatory)][string]$Name,
          [int]$TimeoutSeconds = 15)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $adapter = Get-NetAdapter -Name $Name -ErrorAction SilentlyContinue
        if ($adapter -and $adapter.Status -eq 'Up') {
            $cfg = Get-NetIPConfiguration -InterfaceAlias $Name `
                       -ErrorAction SilentlyContinue
            if ($cfg -and $cfg.IPv4DefaultGateway) { return $true }
        }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Invoke-WTNetworkApply {
    <# .SYNOPSIS Apply ONE reversible network change, journal-first.
    .DESCRIPTION
      Dry-run by default: prints exactly what would change. With -Apply,
      writes the journal (before-state) BEFORE touching anything -- the
      lesson from IDEAS.md critique #1 -- then changes, then verifies.
      Undo-WTNetworkApply restores from the journal. Admin required for
      DNS/NIC changes. Supported changes are deliberately few and safe:
      DnsServers, NetworkProfilePrivate, NicPowerSavingOff.
    .EXAMPLE
      Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9
      Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9 -Apply
    #>
    param(
        [Parameter(Mandatory)]
        [ValidateSet('DnsServers', 'NetworkProfilePrivate', 'NicPowerSavingOff')]
        [string]$Change,
        [string[]]$DnsServers = @('1.1.1.1', '9.9.9.9'),
        [switch]$Apply
    )
    if ($Change -eq 'DnsServers') {
        if (@($DnsServers).Count -lt 1 -or @($DnsServers).Count -gt 4) {
            throw 'Give 1-4 DNS server IP addresses; nothing changed.'
        }
        foreach ($server in @($DnsServers)) {
            if (-not (Test-WTIPAddressText ([string]$server))) {
                throw "DNS server '$server' is not a valid IP address; nothing changed."
            }
        }
    }
    $active = Get-NetAdapter | Where-Object Status -eq 'Up' |
              Select-Object -First 1
    if (-not $active) { throw 'No active network adapter found; nothing changed.' }
    # Before-state is read from THIS adapter only. The audit picks
    # DNS/profile/NIC from possibly different adapters (first with
    # a gateway / first profile / first Up), so journalling audit
    # values against $active could restore another adapter's
    # settings onto this one.
    $before = switch ($Change) {
        'DnsServers' {
            $dnsNow = Get-DnsClientServerAddress `
                -InterfaceAlias $active.Name -AddressFamily IPv4 `
                -ErrorAction Stop
            $servers = @($dnsNow.ServerAddresses |
                Where-Object { $_ } | ForEach-Object { [string]$_ })
            # DHCP vs static: a non-empty NameServer in the
            # interface's Tcpip registry key means static. Undo
            # must ResetServerAddresses for DHCP, not pin the
            # DHCP-leased addresses as static forever.
            $isDhcp = $true
            try {
                $guid = [string]$active.InterfaceGuid
                $key = "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\$guid"
                $props = Get-ItemProperty -Path $key `
                    -ErrorAction SilentlyContinue
                if ($props -and $props.NameServer -and
                        ([string]$props.NameServer).Trim()) {
                    $isDhcp = $false
                }
            } catch { }
            @{ servers = $servers; dhcp = $isDhcp
               interface = $active.Name }
        }
        'NetworkProfilePrivate' {
            $profileNow = Get-NetConnectionProfile `
                -InterfaceAlias $active.Name -ErrorAction Stop |
                Select-Object -First 1
            if (-not $profileNow) {
                throw "No connection profile on $($active.Name); nothing changed."
            }
            @{ profile = [string]$profileNow.NetworkCategory
               interface = $active.Name }
        }
        'NicPowerSavingOff' {
            $pm = Get-NetAdapterPowerManagement -Name $active.Name `
                -ErrorAction Stop
            $allow = ConvertTo-WTNicAllowTurnOff `
                $pm.AllowComputerToTurnOffDevice
            if ($null -eq $allow) {
                throw "Adapter $($active.Name) does not report a NIC power-saving state; refusing to guess. Nothing changed."
            }
            @{ allow_turn_off = $allow; interface = $active.Name }
        }
    }
    $plan = switch ($Change) {
        'DnsServers'            { "Set DNS on $($active.Name) to $($DnsServers -join ', ') (was: $(if ($before.dhcp) { 'automatic/DHCP' } else { $before.servers -join ', ' })). Affects resolution speed/privacy/filtering only; in-game ping unchanged." }
        'NetworkProfilePrivate' { "Set $($active.Name) profile $($before.profile) -> Private. Home network only." }
        'NicPowerSavingOff'     { "Untick 'allow computer to turn off this device' on $($active.Name). WARNING: changing NIC power management can briefly disconnect/reset the adapter -- Wi-Fi may drop and need a moment (or a manual reconnect) before it returns. A/B test it; undo if within noise." }
    }
    if (-not $Apply) {
        Write-Host "[dry-run] $plan"
        Write-Host '[dry-run] Re-run with -Apply (admin) to journal + apply.'
        return
    }
    # Journal FIRST, before any mutation. Millisecond filename avoids
    # the one-second collision noted in IDEAS.md critique #1.
    $journalDir = Join-Path (Get-WTPath 'backups') 'network'
    if (-not (Test-Path $journalDir)) {
        New-Item -ItemType Directory -Path $journalDir -Force | Out-Null }
    $journalPath = Get-WTUniqueJournalPath -Directory $journalDir `
        -Prefix 'network'
    $journal = [ordered]@{
        change = $Change; before = $before; applied = $false
        time = (Get-Date).ToString('o'); plan = $plan
    }
    Write-WTAtomicJson -Object $journal -Path $journalPath `
        -Depth 5 | Out-Null
    try {
        switch ($Change) {
            'DnsServers' {
                Set-DnsClientServerAddress -InterfaceAlias $active.Name `
                    -ServerAddresses $DnsServers -ErrorAction Stop
                $dnsCheck = @((Get-DnsClientServerAddress `
                    -InterfaceAlias $active.Name -AddressFamily IPv4 `
                    -ErrorAction Stop).ServerAddresses)
                foreach ($server in @($DnsServers)) {
                    if ($dnsCheck -notcontains $server) {
                        throw "DNS on $($active.Name) did not verify: $server not in re-read list ($($dnsCheck -join ', '))."
                    }
                }
                Clear-DnsClientCache -ErrorAction SilentlyContinue
            }
            'NetworkProfilePrivate' {
                Set-NetConnectionProfile -InterfaceAlias $active.Name `
                    -NetworkCategory Private -ErrorAction Stop
                $profileCheck = [string](Get-NetConnectionProfile `
                    -InterfaceAlias $active.Name -ErrorAction Stop |
                    Select-Object -First 1).NetworkCategory
                if ($profileCheck -ne 'Private') {
                    throw "Network profile on $($active.Name) did not verify (re-read $profileCheck)."
                }
            }
            'NicPowerSavingOff' {
                # Enum Enabled/Disabled, not Boolean (v1.0.3 cast error);
                # helper sets via the enum and re-reads to verify.
                Set-WTNicAllowTurnOff -Name $active.Name -Allow $false
            }
        }
        $journal.applied = $true
        Write-WTAtomicJson -Object $journal -Path $journalPath `
            -Depth 5 | Out-Null
        Write-Host "Applied. Journal: $journalPath"
        if ($Change -eq 'NicPowerSavingOff') {
            # The setting change verified above, but the adapter may
            # have reset: check connectivity separately, never assume.
            Write-Host "Waiting up to 15s for $($active.Name) to reconnect after the adapter reset..."
            if (Wait-WTAdapterReconnect -Name $active.Name -TimeoutSeconds 15) {
                Write-Host "Reconnected: $($active.Name) is Up with a default gateway."
            } else {
                Write-Host "Setting applied and verified, but $($active.Name) has not reconnected yet. Reconnect Wi-Fi manually (taskbar network icon -> your network -> Connect), then re-run Invoke-WTNetwork to confirm."
            }
        }
        Write-Host 'Verify with probes, A/B the change, undo if within noise:'
        Write-Host "  Undo-WTNetworkApply -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    } catch {
        Write-Host "FAILED mid-apply: $($_.Exception.Message)"
        Write-Host "Journal (before-state) is safe at $journalPath; undo from it."
        throw
    }
}

function Undo-WTNetworkApply {
    <# .SYNOPSIS Restore the before-state recorded in a network journal.
       Validates the journal first: a missing/unparseable journal or an
       unknown change is a clear error, never a fake "Restored" message.
       A journal with applied=false (apply failed mid-way, before-state
       journalled but change never landed) is a safe no-op: nothing was
       changed, so there is nothing to restore. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath -PathType Leaf)) {
        throw "Journal not found: $JournalPath -- nothing restored. Pass the exact path printed by Invoke-WTNetworkApply -Apply (in backups\network\)."
    }
    try {
        $journal = Get-Content -LiteralPath $JournalPath -Raw `
            -Encoding UTF8 -ErrorAction Stop |
            ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "Journal at $JournalPath could not be read/parsed ($($_.Exception.Message)) -- nothing restored."
    }
    if ($journal.change -notin @('DnsServers', 'NetworkProfilePrivate', 'NicPowerSavingOff')) {
        throw "Journal at $JournalPath has unknown change '$($journal.change)' -- nothing restored."
    }
    if (-not $journal.before -or -not $journal.before.interface) {
        throw "Journal at $JournalPath is missing before.interface -- nothing restored."
    }
    if ($journal.applied -eq $false) {
        Write-Host "Journal $($journal.change) on $($journal.before.interface) was never applied (apply failed before landing); nothing to undo."
        return
    }
    $iface = $journal.before.interface
    if ($journal.change -eq 'DnsServers' -and
            -not ($journal.before.PSObject.Properties['dhcp'] -and
                  $journal.before.dhcp -eq $true)) {
        foreach ($server in @($journal.before.servers)) {
            if ($server -and
                    -not (Test-WTIPAddressText ([string]$server))) {
                throw "Journal DNS server '$server' is not a valid IP address -- nothing restored."
            }
        }
    }
    if ($journal.change -eq 'NetworkProfilePrivate' -and
            [string]$journal.before.profile -notin
                @('Private', 'Public', 'DomainAuthenticated')) {
        throw "Journal network profile '$($journal.before.profile)' is not recognised -- nothing restored."
    }
    switch ($journal.change) {
        'DnsServers' {
            if ($journal.before.PSObject.Properties['dhcp'] -and
                    $journal.before.dhcp -eq $true) {
                # Was DHCP-assigned: reset to automatic instead of
                # pinning the old leased addresses as static.
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ResetServerAddresses -ErrorAction Stop
            } elseif (@($journal.before.servers).Count -and
                $journal.before.servers[0]) {
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ServerAddresses @($journal.before.servers) -ErrorAction Stop
            } else {
                # Was DHCP-assigned: reset to automatic.
                Set-DnsClientServerAddress -InterfaceAlias $iface `
                    -ResetServerAddresses -ErrorAction Stop
            }
            Clear-DnsClientCache -ErrorAction SilentlyContinue
        }
        'NetworkProfilePrivate' {
            Set-NetConnectionProfile -InterfaceAlias $iface `
                -NetworkCategory $journal.before.profile -ErrorAction Stop
        }
        'NicPowerSavingOff' {
            # Journal stores a bool; the property is an Enabled/Disabled
            # enum. Map true->Enabled, false->Disabled via the helper,
            # which also re-reads and verifies.
            $allow = ConvertTo-WTNicAllowTurnOff $journal.before.allow_turn_off
            if ($null -eq $allow) {
                throw "Journal before.allow_turn_off '$($journal.before.allow_turn_off)' is not a recognised state -- nothing restored."
            }
            Write-Host "WARNING: restoring NIC power management can briefly disconnect/reset $iface -- Wi-Fi may drop and need a moment (or a manual reconnect)."
            Set-WTNicAllowTurnOff -Name $iface -Allow $allow
            Write-Host "Waiting up to 15s for $iface to reconnect after the adapter reset..."
            if (Wait-WTAdapterReconnect -Name $iface -TimeoutSeconds 15) {
                Write-Host "Reconnected: $iface is Up with a default gateway."
            } else {
                Write-Host "Setting restored and verified, but $iface has not reconnected yet. Reconnect Wi-Fi manually (taskbar network icon -> your network -> Connect), then re-run Invoke-WTNetwork to confirm."
            }
        }
        default {
            throw "Unknown change '$($journal.change)' -- nothing restored."
        }
    }
    Write-Host "Restored $($journal.change) on $iface from $JournalPath"
}

function Invoke-WTNetwork {
    <# .SYNOPSIS `network` command: audit + suggestions (read-only).
       Probes/bufferbloat/apply are explicit separate calls so a status
       check never generates traffic or changes anything. #>
    param([switch]$BenchmarkDns)
    $audit = Get-WTNetworkAudit -BenchmarkDns:$BenchmarkDns
    Write-Host '=== Network audit (read-only) ==='
    foreach ($a in $audit.adapters) {
        Write-Host ("Adapter: {0} [{1}] {2}, link {3} Mbps" -f `
            $a.name, $a.media_type, $a.status, $a.link_speed_mbps)
    }
    $upAdapters = @($audit.adapters | Where-Object {
        $_.status -eq 'Up' -and $_.name -notmatch 'Bluetooth' })
    $wiredUp = @($upAdapters | Where-Object {
        $_.media_type -notmatch '802\.11' }).Count -gt 0
    if ($audit.wifi.connected) {
        Write-Host ("Wi-Fi: {0}, channel {1}, signal {2}% -- Ethernet still wins for ranked" -f `
            $audit.wifi.band, $audit.wifi.channel, $audit.wifi.signal_pct)
    } elseif ($wiredUp) {
        Write-Host 'Wi-Fi: not connected; Ethernet is up (wired) -- good for gaming'
    } elseif ($upAdapters.Count -eq 0) {
        Write-Host 'WARNING: No active connection -- check Wi-Fi/Ethernet. (An adapter reset, e.g. after a NIC power change, can leave Wi-Fi disconnected until it reconnects.)'
    } else {
        Write-Host 'Wi-Fi: not connected'
    }
    Write-Host "Gateway: $($audit.gateway)  DNS: $($audit.dns.servers -join ', ')  MTU: $($audit.mtu)  Profile: $($audit.network_profile)"
    Write-Host "Game Mode: $($audit.game_mode)  HAGS: $($audit.hags)  (see also: gaming)"
    Write-Host "NIC power saving (allow turn off): $($audit.nic.allow_turn_off)"
    Write-Host "Advanced (reported only): $($audit.advanced | ConvertTo-Json -Compress)"
    $doText = if ($null -ne $audit.delivery_optimisation.peer_sharing) {
        $audit.delivery_optimisation.peer_sharing
    } else { $audit.delivery_optimisation.note }
    Write-Host "Delivery Optimisation peer sharing: $doText"
    if ($BenchmarkDns -and $audit.dns.benchmark_note) {
        Write-Host "DNS benchmark $($audit.dns.benchmark_note)."
    } elseif ($audit.dns.benchmark -and @($audit.dns.benchmark).Count -gt 0) {
        Write-Host 'DNS benchmark (menus/logins/browsing speed, NOT in-game ping):'
        foreach ($b in $audit.dns.benchmark) {
            $ms = if ($null -ne $b.MedianMs) { "$($b.MedianMs) ms" } else { 'no reply' }
            Write-Host ("  {0,-10} median {1}  failures {2}" -f $b.Server, $ms, $b.Failures)
        }
    }
    Write-Host ''
    Write-Host 'Next steps:'
    Write-Host '  Invoke-WTNetworkProbe -Count 100 -Load idle     # baseline'
    Write-Host '  Invoke-WTBufferbloatTest                        # idle vs loaded'
    Write-Host '  Export-WTNetworkAudit -BenchmarkDns             # JSON for Python analytics'
    Write-Host '  python -m wintune_next network-analyze --probes data\network-probes.csv --audit data\network-audit.json'
    $audit
}
