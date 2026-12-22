# Pester 5 tests for lib/Next.ps1 pure functions.
# Run on Windows:  Invoke-Pester .\tests\Next.Tests.ps1
# (These mirror tests/test_wintune_next.py; the Python suite is the one
# that runs in cross-platform CI, this one guards the PowerShell port.)

BeforeAll {
    # Minimal stubs for the WinTune helpers Next.ps1 depends on, so the
    # tests run without a full WinTune install.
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
    function Get-WTStartupEntries { @() }

    . (Join-Path $PSScriptRoot '..\lib\Next.ps1')
}

Describe 'Get-WTMad / Get-WTRobustSigma' {
    It 'ignores outliers' {
        Get-WTMad @(50, 51, 52, 53, 200) | Should -BeLessThan 3
    }
    It 'floors sigma so consistent machines do not false-alarm' {
        Get-WTRobustSigma @(50, 50, 50, 50, 50) | Should -BeGreaterOrEqual 2
    }
}

Describe 'Get-WTBootDurationVerdict' {
    It 'needs history before judging' {
        (Get-WTBootDurationVerdict -TotalSec 90 -PriorTotals @(50, 51)).Label |
            Should -Be 'insufficient-data'
    }
    It 'flags a clear regression' {
        (Get-WTBootDurationVerdict -TotalSec 95 -PriorTotals @(50, 51, 49, 52, 50, 51, 50)).Label |
            Should -Be 'regression'
    }
    It 'does not flag a trivially slower boot' {
        (Get-WTBootDurationVerdict -TotalSec 54 -PriorTotals @(50, 51, 49, 52, 50, 51, 50)).Label |
            Should -Not -Be 'regression'
    }
    It 'explains itself' {
        (Get-WTBootDurationVerdict -TotalSec 95 -PriorTotals @(50, 51, 49, 52, 50, 51, 50)).Reason |
            Should -Match 'robust sigmas'
    }
}

Describe 'Test-WTConfig' {
    It 'accepts a minimal valid config' {
        $cfg = [pscustomobject]@{ power = [pscustomobject]@{ plan = 'balanced' } }
        @(Test-WTConfig $cfg).Count | Should -Be 0
    }
    It 'catches typo sections and keys' {
        $cfg = [pscustomobject]@{
            stratup = [pscustomobject]@{}
            power   = [pscustomobject]@{ paln = 'balanced' }
        }
        $problems = @(Test-WTConfig $cfg)
        $problems.Count | Should -Be 2
    }
    It 'catches an unknown power plan' {
        $cfg = [pscustomobject]@{ power = [pscustomobject]@{ plan = 'turbo' } }
        @(Test-WTConfig $cfg)[0] | Should -Match 'turbo'
    }
    It 'catches disable/keep overlap' {
        $cfg = [pscustomobject]@{
            startup = [pscustomobject]@{ disable = @('*X*'); keep = @('*X*') }
        }
        @(Test-WTConfig $cfg)[0] | Should -Match 'both'
    }
}
