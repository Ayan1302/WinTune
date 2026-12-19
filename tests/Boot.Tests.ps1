# Pester tests for lib/Boot.ps1 (v1.6.0).
BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\Boot.ps1')

    function New-TestEntry {
        param($Name, $Source = 'Registry (user)', $Enabled = $true)
        [pscustomobject]@{
            Name = $Name
            Command = "`"C:\Apps\$Name.exe`" --autostart"
            Enabled = $Enabled
            Source = $Source
        }
    }
}

Describe 'Get-WTBootVerdict classification' {
    It 'marks launchers/chat/music as disable-candidates' {
        foreach ($name in @('Steam', 'Discord', 'Spotify',
                'RiotClient', 'Medal', 'WallpaperEngine')) {
            (Get-WTBootVerdict -Name $name).verdict |
                Should -Be 'disable-candidate'
        }
    }
    It 'marks OneDrive and vendor panels as caution' {
        (Get-WTBootVerdict -Name 'OneDrive').verdict |
            Should -Be 'caution'
        (Get-WTBootVerdict -Name 'LenovoVantage').verdict |
            Should -Be 'caution'
    }
    It 'marks security components protected' {
        (Get-WTBootVerdict -Name 'SecurityHealthSystray').verdict |
            Should -Be 'protected'
        (Get-WTBootVerdict -Name 'MsMpEng').verdict |
            Should -Be 'protected'
    }
    It 'marks updaters as delay-candidates' {
        (Get-WTBootVerdict -Name 'FooUpdater').verdict |
            Should -Be 'delay-candidate'
    }
    It 'marks unknown entries investigate, not bloat' {
        (Get-WTBootVerdict -Name 'ZqxwThing').verdict |
            Should -Be 'investigate'
    }
}

Describe 'ConvertFrom-WTBootEventXml' {
    It 'parses event 100 boot duration' {
        $xml = '<Event><EventData>' +
            '<Data Name="BootTime">23456</Data>' +
            '<Data Name="MainPathBootTime">15000</Data>' +
            '<Data Name="BootPostBootTime">8456</Data>' +
            '</EventData></Event>'
        $parsed = ConvertFrom-WTBootEventXml -EventId 100 -Xml $xml `
            -TimeCreated '2026-12-19T08:00:00'
        $parsed.boot_time_ms | Should -Be 23456
        $parsed.main_path_ms | Should -Be 15000
    }
    It 'parses degradation culprit events' {
        $xml = '<Event><EventData>' +
            '<Data Name="FriendlyName">Some App</Data>' +
            '<Data Name="DegradationTime">3200</Data>' +
            '</EventData></Event>'
        $parsed = ConvertFrom-WTBootEventXml -EventId 101 -Xml $xml
        $parsed.name | Should -Be 'Some App'
        $parsed.degradation_ms | Should -Be 3200
    }
    It 'returns null for garbage XML' {
        ConvertFrom-WTBootEventXml -EventId 100 -Xml 'not xml' |
            Should -BeNullOrEmpty
    }
}

Describe 'Get-WTBootAudit + Get-WTBootPlan with planted entries' {
    BeforeAll {
        $script:audit = Get-WTBootAudit -SkipEventLog `
            -StartupEntries @(
                (New-TestEntry 'Steam'),
                (New-TestEntry 'Discord'),
                (New-TestEntry 'OneDrive'),
                (New-TestEntry 'SecurityHealthSystray'),
                (New-TestEntry 'FooUpdater'),
                (New-TestEntry 'Spotify' -Enabled $false),
                (New-TestEntry 'Medal' `
                    -Source 'Startup folder (user)')
            ) -RunningGroups @(
                [pscustomobject]@{ name = 'Discord'
                    working_set_mb = 420.0; publisher = $null
                    path = $null },
                [pscustomobject]@{ name = 'Steam'
                    working_set_mb = 150.0; publisher = $null
                    path = $null }
            )
        $script:plan = @(Get-WTBootPlan -Audit $script:audit)
    }
    It 'classifies every planted entry' {
        $byName = @{}
        foreach ($e in $script:audit.startup_entries) {
            $byName[$e.name] = $e
        }
        $byName['Steam'].verdict | Should -Be 'disable-candidate'
        $byName['OneDrive'].verdict | Should -Be 'caution'
        $byName['SecurityHealthSystray'].verdict |
            Should -Be 'protected'
        $byName['FooUpdater'].verdict | Should -Be 'delay-candidate'
        $byName['Discord'].running | Should -BeTrue
        $byName['Discord'].ram_mb | Should -Be 420
    }
    It 'plans only enabled disable/delay candidates' {
        $targets = @($script:plan | ForEach-Object { $_.target })
        $targets | Should -Contain 'Steam'
        $targets | Should -Contain 'Discord'
        $targets | Should -Not -Contain 'OneDrive'
        $targets | Should -Not -Contain 'SecurityHealthSystray'
        $targets | Should -Not -Contain 'Spotify'
    }
    It 'startup-folder entries become guidance, not execution' {
        $medal = $script:plan | Where-Object {
            $_.target -eq 'Medal' }
        $medal.action | Should -Be 'app-setting'
    }
    It 'dry-run apply changes nothing and refuses protected' {
        $result = Invoke-WTProcessReductionPlan -Plan $script:plan
        $result | Should -BeNullOrEmpty
    }
    It 'report states estimate honesty and left-alone list' {
        $report = Format-WTBootAudit -Audit $script:audit
        $report | Should -Match 'estimate'
        $report | Should -Match 'Left alone on purpose'
        $report | Should -Match 'OneDrive'
    }
}

Describe 'Boot module static safety' {
    It 'contains no service-changing or kill cmdlets' {
        $src = Get-Content (Join-Path $PSScriptRoot `
            '..\lib\Boot.ps1') -Raw
        foreach ($forbidden in @('Set-Service', 'Stop-Service',
                'Start-Service', 'Stop-Process', 'sc.exe')) {
            $src | Should -Not -Match [regex]::Escape($forbidden)
        }
    }
}
