# Pester 5 tests for lib/Network.ps1 pure functions.
# Run on Windows:  Invoke-Pester .\tests\Network.Tests.ps1
# (Mirrors tests/test_network.py; Python is the cross-platform suite,
# this guards the PowerShell port. Audit/probe/apply functions touch
# real Windows networking and are intentionally not unit-tested here --
# dry-run them manually: Invoke-WTNetwork, Invoke-WTNetworkApply.)

BeforeAll {
    $script:WTRoot = $PSScriptRoot
    function Get-WTMedian([double[]]$Values) {
        if (-not $Values -or $Values.Count -eq 0) { return $null }
        $s = $Values | Sort-Object
        $n = $s.Count
        if ($n % 2) { return [double]$s[[int][math]::Floor($n / 2)] }
        return ([double]$s[$n / 2 - 1] + [double]$s[$n / 2]) / 2
    }
    function Get-WTOpt($Object, [string]$Name, $Default) {
        if ($null -ne $Object -and ($Object.PSObject.Properties.Name -contains $Name) `
                -and $null -ne $Object.$Name) { return $Object.$Name }
        return $Default
    }
    function Write-WTLog { param([string]$Message, [string]$Level = 'INFO', [switch]$NoConsole) }
    function Get-WTPath([string]$Name) { Join-Path $script:WTRoot $Name }
    function Get-WTConfig { throw 'not used in these tests' }

    . (Join-Path $PSScriptRoot '..\lib\Network.ps1')
}

Describe 'Get-WTPercentile / Get-WTJitter' {
    It 'interpolates percentiles' {
        Get-WTPercentile @(10, 20, 30, 40) 50 | Should -Be 25
    }
    It 'measures successive-difference jitter' {
        Get-WTJitter @(10, 12, 10, 20) | Should -BeGreaterThan 4
        Get-WTJitter @(10) | Should -BeNullOrEmpty
    }
}

Describe 'Get-WTProbeSummary' {
    It 'counts loss and spikes' {
        $samples = 1..4 | ForEach-Object {
            @([pscustomobject]@{ RttMs = 4 }, [pscustomobject]@{ RttMs = 5 },
              [pscustomobject]@{ RttMs = $null }, [pscustomobject]@{ RttMs = 90 })
        }
        $s = Get-WTProbeSummary $samples
        $s.Samples | Should -Be 16
        $s.LossPct | Should -Be 25
        $s.P95Ms | Should -BeGreaterThan $s.MedianMs
    }
}

Describe 'ConvertFrom-WTPingText' {
    It 'parses replies, sub-ms, timeouts; ignores summary' {
        $text = @"
Reply from 1.1.1.1: bytes=32 time=14ms TTL=55
Reply from 1.1.1.1: bytes=32 time<1ms TTL=55
Request timed out.
Ping statistics for 1.1.1.1:
    Packets: Sent = 3, Received = 2, Lost = 1 (33% loss)
"@
        $got = @(ConvertFrom-WTPingText $text 'cloudflare-dns')
        $got.Count | Should -Be 3
        $got[0].RttMs | Should -Be 14
        $got[1].RttMs | Should -Be 0.5
        $got[2].RttMs | Should -BeNullOrEmpty
    }
    It 'parses Linux replies and unreachable as loss' {
        $text = @"
64 bytes from 1.1.1.1: icmp_seq=1 ttl=55 time=0.045 ms
Reply from 192.168.1.1: Destination host unreachable.
"@
        $got = @(ConvertFrom-WTPingText $text 'cloudflare-dns')
        $got.Count | Should -Be 2
        $got[0].RttMs | Should -Be 0.045
        $got[1].RttMs | Should -BeNullOrEmpty
    }
}

Describe 'ConvertFrom-WTTracertText' {
    It 'parses hops and marks ICMP-silent hops as timeout' {
        $text = @"
Tracing route to 1.1.1.1 over a maximum of 30 hops
  1     2 ms     2 ms     3 ms  192.168.1.1
  2     *        *        *     Request timed out.
  3    14 ms    13 ms    15 ms  203.0.113.1
"@
        $hops = @(ConvertFrom-WTTracertText $text)
        $hops.Count | Should -Be 3
        $hops[1].Timeout | Should -BeTrue
        $hops[2].Ip | Should -Be '203.0.113.1'
    }
}

Describe 'Test-WTForbiddenNetworkSuggestion (myth filter)' {
    It 'forbids placebo and security-cut suggestions' {
        Test-WTForbiddenNetworkSuggestion 'Set TcpAckFrequency to disable Nagle' |
            Should -BeTrue
        Test-WTForbiddenNetworkSuggestion 'Disable firewall while gaming' |
            Should -BeTrue
        Test-WTForbiddenNetworkSuggestion 'Install a TCP optimizer' |
            Should -BeTrue
    }
    It 'allows negated warnings' {
        Test-WTForbiddenNetworkSuggestion `
            'Cap the updater. Do not disable Defender for this.' |
            Should -BeFalse
    }
}

Describe 'Get-WTNetworkEndpoints' {
    It 'includes gateway + anycast, and configured game endpoints only' {
        $cfg = [pscustomobject]@{
            network = [pscustomobject]@{
                endpoints = @('valorant-mumbai=203.0.113.10') } }
        $eps = @(Get-WTNetworkEndpoints -Config $cfg -Gateway '192.168.1.1')
        $eps[0].Name | Should -Be 'gateway'
        @($eps | Where-Object Name -eq 'valorant-mumbai').Count | Should -Be 1
        @($eps | Where-Object Kind -eq 'game').Count | Should -Be 1
    }
    It 'never hardcodes a game server' {
        $eps = @(Get-WTNetworkEndpoints -Config $null -Gateway '192.168.1.1')
        @($eps | Where-Object Kind -eq 'game').Count | Should -Be 0
    }
}

Describe 'ConvertTo-WTNicAllowTurnOff (enum, not Boolean)' {
    It 'maps enum/string/bool forms' {
        ConvertTo-WTNicAllowTurnOff 'Enabled'  | Should -BeTrue
        ConvertTo-WTNicAllowTurnOff 'Disabled' | Should -BeFalse
        ConvertTo-WTNicAllowTurnOff $true      | Should -BeTrue
        ConvertTo-WTNicAllowTurnOff $false     | Should -BeFalse
        ConvertTo-WTNicAllowTurnOff 'True'     | Should -BeTrue
        ConvertTo-WTNicAllowTurnOff 'False'    | Should -BeFalse
    }
    It 'returns null for unsupported/unknown instead of guessing' {
        ConvertTo-WTNicAllowTurnOff 'Unsupported' | Should -BeNullOrEmpty
        ConvertTo-WTNicAllowTurnOff $null         | Should -BeNullOrEmpty
    }
}

Describe 'Undo-WTNetworkApply validation' {
    It 'throws a clear error for a missing journal' {
        { Undo-WTNetworkApply -JournalPath '.\no-such-journal.json' } |
            Should -Throw '*Journal not found*'
    }
    It 'throws for an unknown change in the journal' {
        $path = Join-Path $TestDrive 'bad.json'
        '{"change":"Nope","applied":true,"before":{"interface":"Wi-Fi"}}' |
            Set-Content $path
        { Undo-WTNetworkApply -JournalPath $path } |
            Should -Throw '*unknown change*'
    }
    It 'is a safe no-op for a journal that was never applied' {
        $path = Join-Path $TestDrive 'failed.json'
        '{"change":"NicPowerSavingOff","applied":false,"before":{"interface":"Wi-Fi","allow_turn_off":true}}' |
            Set-Content $path
        { Undo-WTNetworkApply -JournalPath $path } | Should -Not -Throw
    }
}
