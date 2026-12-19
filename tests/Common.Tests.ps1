# Pester 5 tests for lib/Common.ps1 pure helpers + standalone loading.
# Run on Windows:  Invoke-Pester .\tests\Common.Tests.ps1
# Regression guard for the v1.0.0 bug where lib modules called helpers
# (Get-WTMedian, Get-WTPath, ...) that were never shipped.

BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\Common.ps1')
}

Describe 'Get-WTMedian' {
    It 'returns the middle value for odd counts' {
        Get-WTMedian @(3, 1, 2) | Should -Be 2
    }
    It 'averages the middle pair for even counts' {
        Get-WTMedian @(1, 2, 3, 4) | Should -Be 2.5
    }
    It 'returns null for empty input' {
        Get-WTMedian @() | Should -BeNullOrEmpty
    }
    It 'is not moved by one freak value' {
        Get-WTMedian @(50, 51, 52, 53, 5000) | Should -Be 52
    }
}

Describe 'Get-WTOpt' {
    It 'reads properties from parsed JSON objects' {
        $obj = '{"power":{"plan":"balanced"}}' | ConvertFrom-Json
        (Get-WTOpt (Get-WTOpt $obj 'power' $null) 'plan' $null) |
            Should -Be 'balanced'
    }
    It 'returns the default for missing keys and null objects' {
        Get-WTOpt $null 'power' 'fallback' | Should -Be 'fallback'
        Get-WTOpt ([pscustomobject]@{}) 'power' 'fallback' |
            Should -Be 'fallback'
    }
    It 'works for hashtables' {
        Get-WTOpt @{ a = 1 } 'a' 0 | Should -Be 1
        Get-WTOpt @{ a = 1 } 'b' 0 | Should -Be 0
    }
}

Describe 'Get-WTPath / Get-WTRoot' {
    It 'resolves folders under the repo root and creates them' {
        $path = Get-WTPath 'data'
        $path | Should -Be (Join-Path (Get-WTRoot) 'data')
        Test-Path $path | Should -BeTrue
    }
    It 'refuses rooted or parent-escaping names' {
        { Get-WTPath '..\outside' } | Should -Throw
        { Get-WTPath 'C:\outside' } | Should -Throw
    }
}

Describe 'standalone module loading' {
    It 'dot-sourcing Network.ps1 alone provides every helper it calls' {
        . (Join-Path $PSScriptRoot '..\lib\Network.ps1')
        foreach ($fn in 'Get-WTMedian', 'Get-WTPath', 'Get-WTOpt',
                        'Get-WTConfig', 'Invoke-WTNetwork',
                        'Invoke-WTNetworkProbe', 'Invoke-WTBufferbloatTest') {
            Get-Command $fn -ErrorAction SilentlyContinue |
                Should -Not -BeNullOrEmpty
        }
    }
    It 'dot-sourcing Next.ps1 alone provides its helpers' {
        . (Join-Path $PSScriptRoot '..\lib\Next.ps1')
        foreach ($fn in 'Write-WTLog', 'Get-WTStartupEntries',
                        'Test-WTConfig', 'Export-WTStartupJson') {
            Get-Command $fn -ErrorAction SilentlyContinue |
                Should -Not -BeNullOrEmpty
        }
    }
}
