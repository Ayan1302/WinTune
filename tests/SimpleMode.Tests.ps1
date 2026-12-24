# Pester tests for v1.26 simple helpers (measure/drift/entry).
BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\Measure.ps1')
    . (Join-Path $PSScriptRoot '..\lib\DriftWatch.ps1')
    $script:Root = Split-Path $PSScriptRoot -Parent
}

Describe 'Measure sample is read-only numbers' {
    It 'returns only allowlisted numeric fields' {
        $sample = Get-WTMeasureSample
        $names = @($sample.PSObject.Properties.Name)
        $names | Should -Be @('boot_time', 'boot_seconds',
            'available_ram_mb', 'process_count')
    }
    It 'system info carries no identity fields' {
        $info = Get-WTSystemInfo
        $names = @($info.PSObject.Properties.Name)
        $names | Should -Not -Contain 'computer_name'
        $names | Should -Not -Contain 'username'
        $names | Should -Not -Contain 'ssid'
    }
}

Describe 'Drift watch is opt-in and dry-run first' {
    It 'status reports plainly without scheduling anything' {
        $status = Get-WTDriftWatchStatus
        $status.message | Should -Match 'Drift watch is'
    }
    It 'install preview registers nothing' {
        $before = (Get-WTDriftWatchStatus).installed
        Install-WTDriftWatch | Out-Null
        (Get-WTDriftWatchStatus).installed | Should -Be $before
    }
}

Describe 'Single entry point' {
    It 'exists beside the launcher with a distinct Windows name' {
        Test-Path (Join-Path $script:Root 'wintune-cli.ps1') |
            Should -BeTrue
        Test-Path (Join-Path $script:Root 'WinTune.ps1') |
            Should -BeTrue
    }
    It 'contains no forbidden disable cmdlets' {
        $text = Get-Content (Join-Path $script:Root `
            'wintune-cli.ps1') -Raw
        $text | Should -Not -Match 'Disable-NetFirewallRule'
        $text | Should -Not -Match 'Set-MpPreference'
        $text | Should -Not -Match 'Stop-Service|Set-Service'
    }
}
