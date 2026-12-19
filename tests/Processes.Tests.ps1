# Pester 5 tests for lib/Processes.ps1 pure functions.
# Run on Windows:  Invoke-Pester .\tests\Processes.Tests.ps1
# (The live census touches real processes/registry and is not
# unit-tested here; grouping, categorisation, plan generation,
# apply refusal and undo validation are tested with synthetic
# input. Nothing in these tests changes a real Run value: the
# only -Apply case is a protected target, refused before any
# registry access, and undo cases are validation/no-op only.)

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
        if ($null -eq $Object) { return $Default }
        if ($Object -is [System.Collections.IDictionary]) {
            if ($Object.Contains($Name) -and $null -ne $Object[$Name]) {
                return $Object[$Name]
            }
            return $Default
        }
        if (($Object.PSObject.Properties.Name -contains $Name) `
                -and $null -ne $Object.$Name) { return $Object.$Name }
        return $Default
    }
    function Write-WTLog { param([string]$Message, [string]$Level = 'INFO', [switch]$NoConsole) }
    function Get-WTPath([string]$Name) { Join-Path $script:WTRoot $Name }
    function Get-WTConfig { throw 'not used in these tests' }
    function Get-WTStartupEntries { @() }

    . (Join-Path $PSScriptRoot '..\lib\Processes.ps1')

    # Synthetic census used by plan/estimate tests: a bit of
    # everything, including traps (protected + driver + service
    # autostart entries that must never be planned).
    $script:Rows = @(
        @{ name = 'svchost'; working_set_mb = 20; private_mb = 10; cpu_seconds = 5; publisher = 'Microsoft Corporation'; path = 'C:\Windows\System32\svchost.exe' }
        @{ name = 'svchost'; working_set_mb = 30; private_mb = 12; cpu_seconds = 7; publisher = 'Microsoft Corporation'; path = 'C:\Windows\System32\svchost.exe' }
        @{ name = 'svchost'; working_set_mb = 10; private_mb = 4;  cpu_seconds = 1; publisher = 'Microsoft Corporation'; path = 'C:\Windows\System32\svchost.exe' }
        @{ name = 'explorer'; working_set_mb = 200; private_mb = 150; cpu_seconds = 60; publisher = 'Microsoft Corporation' }
        @{ name = 'MsMpEng'; working_set_mb = 300; private_mb = 250; cpu_seconds = 90; publisher = 'Microsoft Corporation' }
        @{ name = 'SearchIndexer'; working_set_mb = 80; private_mb = 60; cpu_seconds = 20; publisher = 'Microsoft Corporation' }
        @{ name = 'LenovoVantage'; working_set_mb = 120; private_mb = 90; cpu_seconds = 3; publisher = 'Lenovo' }
        @{ name = 'NVContainer'; working_set_mb = 60; private_mb = 40; cpu_seconds = 2; publisher = 'NVIDIA Corporation' }
        @{ name = 'Discord'; working_set_mb = 250; private_mb = 200; cpu_seconds = 30; publisher = 'Discord Inc.' }
        @{ name = 'Discord'; working_set_mb = 150; private_mb = 120; cpu_seconds = 10; publisher = 'Discord Inc.' }
        @{ name = 'Spotify'; working_set_mb = 400; private_mb = 350; cpu_seconds = 40; publisher = 'Spotify AB' }
        @{ name = 'chrome'; working_set_mb = 500; private_mb = 450; cpu_seconds = 80; publisher = 'Google LLC' }
        @{ name = 'chrome'; working_set_mb = 200; private_mb = 180; cpu_seconds = 20; publisher = 'Google LLC' }
        @{ name = 'GoogleUpdate'; working_set_mb = 15; private_mb = 10; cpu_seconds = 1; publisher = 'Google LLC' }
        @{ name = 'OfficeClickToRun'; working_set_mb = 90; private_mb = 70; cpu_seconds = 4; publisher = 'Microsoft Corporation' }
        @{ name = 'AdobeUpdateService'; working_set_mb = 25; private_mb = 15; cpu_seconds = 1; publisher = 'Adobe Inc.' }
        @{ name = 'Widgets'; working_set_mb = 110; private_mb = 90; cpu_seconds = 2; publisher = 'Microsoft Corporation' }
        @{ name = 'MysteryThing'; working_set_mb = 600; private_mb = 550; cpu_seconds = 5 }
    )
    $script:Startup = @(
        [pscustomobject]@{ Name = 'Discord'; Command = '"C:\Users\test\AppData\Local\Discord\Update.exe" --processStart Discord.exe'; Enabled = $true; Source = 'Registry (user)' }
        [pscustomobject]@{ Name = 'GoogleUpdate'; Command = '"C:\Program Files\Google\GoogleUpdate.exe" /ua'; Enabled = $true; Source = 'Registry (user)' }
        [pscustomobject]@{ Name = 'Widgets'; Command = '"C:\Windows\Widgets.exe"'; Enabled = $true; Source = 'Registry (user)' }
        [pscustomobject]@{ Name = 'LenovoVantage'; Command = '"C:\Program Files\Lenovo\Vantage\LenovoVantage.exe"'; Enabled = $true; Source = 'Registry (machine)' }
        [pscustomobject]@{ Name = 'SearchIndexer'; Command = '"C:\Windows\System32\SearchIndexer.exe"'; Enabled = $true; Source = 'Registry (machine)' }
        [pscustomobject]@{ Name = 'AdobeUpdateService'; Command = '"C:\Program Files\Adobe\AdobeUpdateService.exe"'; Enabled = $true; Source = 'Registry (machine)' }
        [pscustomobject]@{ Name = 'Spotify'; Command = '"C:\Users\test\AppData\Roaming\Spotify\Spotify.exe"'; Enabled = $false; Source = 'Registry (user)' }
    )
    $script:Census = Get-WTProcessCensusFromRows `
        -Rows $script:Rows -StartupEntries $script:Startup
}

Describe 'Get-WTProcessCategory' {
    It 'classifies protected/system processes as essential' {
        Get-WTProcessCategory -Name 'svchost' | Should -Be 'essential'
        Get-WTProcessCategory -Name 'MsMpEng.exe' | Should -Be 'essential'
        Get-WTProcessCategory -Name 'explorer' | Should -Be 'essential'
        Get-WTProcessCategory -Name 'Memory Compression' | Should -Be 'essential'
        Get-WTProcessCategory -Name 'SearchIndexer' | Should -Be 'essential'
        Get-WTProcessCategory -Name 'dwm' | Should -Be 'essential'
    }
    It 'protected wins over any publisher/path hint' {
        Get-WTProcessCategory -Name 'svchost' -Publisher 'Lenovo' |
            Should -Be 'essential'
        Get-WTProcessCategory -Name 'explorer' -Publisher 'Discord Inc.' |
            Should -Be 'essential'
    }
    It 'classifies driver/hardware vendors' {
        Get-WTProcessCategory -Name 'LenovoVantage' -Publisher 'Lenovo' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'NVContainer' -Publisher 'NVIDIA Corporation' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'RtkAudUService64' -Publisher 'Realtek Semiconductor' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'igfxCUIService' -Publisher 'Intel Corporation' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'RadeonSoftware' -Publisher 'Advanced Micro Devices, Inc.' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'lghub' -Publisher 'Logitech' |
            Should -Be 'driver-hardware'
        Get-WTProcessCategory -Name 'SomeVendorTray' -Publisher 'Logitech' |
            Should -Be 'background-helper'  # tray pattern beats publisher
    }
    It 'classifies helpers, bloat, user-chosen and unknown' {
        Get-WTProcessCategory -Name 'GoogleUpdate' | Should -Be 'background-helper'
        Get-WTProcessCategory -Name 'LenovoUpdater' -Publisher 'Lenovo' |
            Should -Be 'background-helper'
        Get-WTProcessCategory -Name 'SteamWebHelper' | Should -Be 'background-helper'
        Get-WTProcessCategory -Name 'msedgewebview2' | Should -Be 'background-helper'
        Get-WTProcessCategory -Name 'OfficeClickToRun' -Publisher 'Microsoft Corporation' |
            Should -Be 'bloat-candidate'
        Get-WTProcessCategory -Name 'Widgets' -Publisher 'Microsoft Corporation' |
            Should -Be 'bloat-candidate'
        Get-WTProcessCategory -Name 'SuperOptimizer' | Should -Be 'bloat-candidate'
        Get-WTProcessCategory -Name 'Discord' | Should -Be 'user-chosen'
        Get-WTProcessCategory -Name 'Spotify' | Should -Be 'user-chosen'
        Get-WTProcessCategory -Name 'msedge' | Should -Be 'user-chosen'
        Get-WTProcessCategory -Name 'chrome' | Should -Be 'user-chosen'
        Get-WTProcessCategory -Name 'OneDrive' | Should -Be 'user-chosen'
        Get-WTProcessCategory -Name 'MysteryThing' | Should -Be 'unknown'
    }
    It 'unrecognised Microsoft/Windows processes are essential, not bloat' {
        Get-WTProcessCategory -Name 'SomeOsThing' -Publisher 'Microsoft Corporation' |
            Should -Be 'essential'
        Get-WTProcessCategory -Name 'SomeOsThing' -Path 'C:\Windows\System32\SomeOsThing.exe' |
            Should -Be 'essential'
    }
    It 'every protected process categorises essential' {
        foreach ($name in $script:WTProtectedProcesses) {
            Get-WTProcessCategory -Name $name | Should -Be 'essential'
        }
    }
}

Describe 'Test-WTProcessProtected / Test-WTProcessServiceLike' {
    It 'matches case-insensitively and tolerates .exe' {
        Test-WTProcessProtected 'SVCHOST.EXE' | Should -Be $true
        Test-WTProcessProtected 'Memory Compression' | Should -Be $true
        Test-WTProcessProtected 'Discord' | Should -Be $false
    }
    It 'flags service-like names' {
        Test-WTProcessServiceLike 'AdobeUpdateService' | Should -Be $true
        Test-WTProcessServiceLike 'RtkAudUService64' | Should -Be $true
        Test-WTProcessServiceLike 'OfficeClickToRun' | Should -Be $true
        Test-WTProcessServiceLike 'Discord' | Should -Be $false
    }
}

Describe 'Group-WTProcessRows maths' {
    It 'groups, sums, sorts by memory and flags protected' {
        $groups = @(Group-WTProcessRows -Rows $script:Rows)
        $svchost = $groups | Where-Object { $_.name -eq 'svchost' }
        $svchost.instances | Should -Be 3
        $svchost.working_set_mb | Should -Be 60
        $svchost.private_mb | Should -Be 26
        $svchost.cpu_seconds | Should -Be 13
        $svchost.protected | Should -Be $true
        $svchost.category | Should -Be 'essential'
        $chrome = $groups | Where-Object { $_.name -eq 'chrome' }
        $chrome.instances | Should -Be 2
        $chrome.working_set_mb | Should -Be 700
        $groups[0].working_set_mb |
            Should -BeGreaterOrEqual $groups[-1].working_set_mb
        ($groups | ForEach-Object { $_.instances } |
            Measure-Object -Sum).Sum | Should -Be $script:Rows.Count
    }
    It 'handles empty input' {
        @(Group-WTProcessRows -Rows @()).Count | Should -Be 0
    }
}

Describe 'Get-WTProcessCensusFromRows schema' {
    It 'totals, category buckets and svchost count add up' {
        $script:Census.total_processes | Should -Be $script:Rows.Count
        $script:Census.svchost_instances | Should -Be 3
        $bucketInstances = 0
        foreach ($category in @($script:Census.by_category.Keys)) {
            $bucket = $script:Census.by_category[$category]
            $bucket.category | Should -Be $category
            $bucketInstances += $bucket.instances
        }
        $bucketInstances | Should -Be $script:Census.total_processes
        $script:Census.by_category['essential'].instances |
            Should -BeGreaterThan 0
        $script:Census.by_category['driver-hardware'].instances |
            Should -Be 2
    }
    It 'links autostart groups, honouring disabled entries and processStart' {
        $script:Census.autostart_groups | Should -Contain 'Discord'
        $script:Census.autostart_groups | Should -Contain 'GoogleUpdate'
        $script:Census.autostart_groups | Should -Contain 'Widgets'
        # Disabled entry: Spotify is running but does not autostart.
        $script:Census.autostart_groups | Should -Not -Contain 'Spotify'
    }
}

Describe 'Get-WTProcessReductionEstimate' {
    It 'floor is essential+driver, reducible is bloat+autostart only' {
        $estimate = Get-WTProcessReductionEstimate -Census $script:Census
        # essential: svchost x3, explorer, MsMpEng, SearchIndexer = 6
        # driver: LenovoVantage, NVContainer = 2
        $estimate.floor_instances | Should -Be 8
        # reducible: Discord x2 + GoogleUpdate + Widgets = 4.
        # Spotify/chrome (not autostart), unknown, service-like
        # (OfficeClickToRun/AdobeUpdateService) and the
        # protected/driver autostart traps are not counted.
        $estimate.reducible_instances | Should -Be 4
        $estimate.absolute_floor_total |
            Should -Be ($script:Census.total_processes - 4)
        $estimate.realistic_total |
            Should -BeLessThan $script:Census.total_processes
        $estimate.realistic_total |
            Should -BeGreaterThan $estimate.absolute_floor_total
    }
}

Describe 'Get-WTProcessReductionPlan' {
    BeforeAll {
        $script:Plan = @(Get-WTProcessReductionPlan `
            -Census $script:Census -StartupEntries $script:Startup)
    }
    It 'never plans protected, driver, essential, service-like or unknown groups' {
        $targets = @($script:Plan | ForEach-Object { $_.target })
        foreach ($never in @('svchost', 'explorer', 'MsMpEng',
                'SearchIndexer', 'LenovoVantage', 'NVContainer',
                'AdobeUpdateService', 'OfficeClickToRun',
                'MysteryThing')) {
            $targets | Should -Not -Contain $never
        }
        foreach ($item in $script:Plan) {
            Test-WTProcessProtected $item.target | Should -Be $false
            Test-WTProcessServiceLike $item.target | Should -Be $false
            @('disable-autostart', 'delay-autostart', 'app-setting',
                'game-mode-close') | Should -Contain $item.action
            $item.evidence | Should -Not -BeNullOrEmpty
            $item.expected_saving | Should -Not -BeNullOrEmpty
            $item.reversibility | Should -Not -BeNullOrEmpty
        }
    }
    It 'chooses app-setting for Discord, delay for updater, disable for bloat' {
        ($script:Plan | Where-Object target -eq 'Discord').action |
            Should -Be 'app-setting'
        ($script:Plan | Where-Object target -eq 'Discord').evidence |
            Should -Match 'Windows Settings'
        ($script:Plan | Where-Object target -eq 'GoogleUpdate').action |
            Should -Be 'delay-autostart'
        ($script:Plan | Where-Object target -eq 'Widgets').action |
            Should -Be 'disable-autostart'
    }
    It 'gives browsers background-mode guidance and heavy apps game-mode-close' {
        ($script:Plan | Where-Object target -eq 'chrome').action |
            Should -Be 'app-setting'
        ($script:Plan | Where-Object target -eq 'chrome').evidence |
            Should -Match 'background apps'
        # Spotify: autostart disabled already, heavy resident app.
        ($script:Plan | Where-Object target -eq 'Spotify').action |
            Should -Be 'game-mode-close'
    }
    It 'per-app guidance strings exist for the named apps' {
        Get-WTProcessAppGuidance -Name 'Discord' | Should -Match 'Open Discord'
        Get-WTProcessAppGuidance -Name 'Spotify' | Should -Match 'automatically'
        Get-WTProcessAppGuidance -Name 'Steam' | Should -Match 'Run Steam'
        Get-WTProcessAppGuidance -Name 'msedge' | Should -Match 'Startup boost'
        Get-WTProcessAppGuidance -Name 'MysteryThing' |
            Should -BeNullOrEmpty
    }
}

Describe 'Invoke-WTProcessReductionPlan refusal (no registry touched)' {
    It 'refuses a hand-made protected disable item even with -Apply' {
        $bad = @([pscustomobject]@{
            action = 'disable-autostart'; target = 'svchost'
            startup_name = 'svchost'; startup_source = 'Registry (machine)'
            evidence = 'trap'
        })
        $out = Invoke-WTProcessReductionPlan -Plan $bad -Apply 6>&1 |
            Out-String
        $out | Should -Match 'REFUSED'
        $out | Should -Match 'Nothing executable'
    }
    It 'refuses service-like and unknown-action items in dry-run' {
        $bad = @(
            [pscustomobject]@{ action = 'disable-autostart'
                target = 'AdobeUpdateService'; startup_name = 'AdobeUpdateService'
                startup_source = 'Registry (machine)'; evidence = 'trap' }
            [pscustomobject]@{ action = 'uninstall-everything'
                target = 'Discord'; evidence = 'trap' }
        )
        $out = Invoke-WTProcessReductionPlan -Plan $bad 6>&1 | Out-String
        ([regex]::Matches($out, 'REFUSED')).Count | Should -Be 2
        $out | Should -Match 'dry-run'
    }
    It 'prints guidance items without executing them' {
        $plan = @([pscustomobject]@{
            action = 'app-setting'; target = 'Discord'
            evidence = 'Use the app setting.'
        })
        $out = Invoke-WTProcessReductionPlan -Plan $plan -Apply 6>&1 |
            Out-String
        $out | Should -Match '\[guidance\] Discord'
        $out | Should -Match 'Nothing executable'
    }
}

Describe 'Undo-WTProcessReduction validation' {
    It 'throws for a missing journal' {
        { Undo-WTProcessReduction -JournalPath `
            (Join-Path $TestDrive 'nope.json') } |
            Should -Throw '*Journal not found*'
    }
    It 'throws for unparseable JSON' {
        $path = Join-Path $TestDrive 'bad.json'
        Set-Content -Path $path -Value 'not json {' -Encoding UTF8
        { Undo-WTProcessReduction -JournalPath $path } |
            Should -Throw '*could not be read/parsed*'
    }
    It 'throws for a journal of the wrong kind' {
        $path = Join-Path $TestDrive 'wrong.json'
        @{ kind = 'network'; applied = $true; entries = @() } |
            ConvertTo-Json | Set-Content -Path $path -Encoding UTF8
        { Undo-WTProcessReduction -JournalPath $path } |
            Should -Throw '*not a process-reduction journal*'
    }
    It 'throws for a journal pointing outside the Run-key allowlist' {
        $path = Join-Path $TestDrive 'evil.json'
        @{ kind = 'process-reduction'; applied = $true; entries = @(
            @{ action = 'disable-autostart'; target = 'Discord'
               key_path = 'HKLM:\SYSTEM\CurrentControlSet\Services\Foo'
               value_name = 'Discord'; value_data = 'x'; removed = $true }
        ) } | ConvertTo-Json -Depth 5 |
            Set-Content -Path $path -Encoding UTF8
        { Undo-WTProcessReduction -JournalPath $path } |
            Should -Throw '*allowlisted Run key*'
    }
    It 'throws for a journal targeting a protected process' {
        $path = Join-Path $TestDrive 'protected.json'
        @{ kind = 'process-reduction'; applied = $true; entries = @(
            @{ action = 'disable-autostart'; target = 'svchost'
               key_path = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
               value_name = 'svchost'; value_data = 'x'; removed = $true }
        ) } | ConvertTo-Json -Depth 5 |
            Set-Content -Path $path -Encoding UTF8
        { Undo-WTProcessReduction -JournalPath $path } |
            Should -Throw '*protected*'
    }
    It 'applied=false is a safe no-op' {
        $path = Join-Path $TestDrive 'noop.json'
        @{ kind = 'process-reduction'; applied = $false; entries = @(
            @{ action = 'disable-autostart'; target = 'Discord'
               key_path = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
               value_name = 'Discord'; value_data = 'x'; removed = $false }
        ) } | ConvertTo-Json -Depth 5 |
            Set-Content -Path $path -Encoding UTF8
        $out = Undo-WTProcessReduction -JournalPath $path 6>&1 |
            Out-String
        $out | Should -Match 'nothing to undo'
        $out | Should -Not -Match 'Restored'
    }
}

Describe 'Module safety surface (static)' {
    It 'contains no process-terminating or service-changing cmdlet' {
        $text = Get-Content (Join-Path $PSScriptRoot `
            '..\lib\Processes.ps1') -Raw
        $text | Should -Not -Match ('Stop' + '-Process')
        $text | Should -Not -Match ('Set' + '-Service')
        $text | Should -Not -Match ('Stop' + '-Service')
        $text | Should -Not -Match ('Disable' + '-WindowsOptionalFeature')
    }
    It 'auto-loads Common standalone like the other modules' {
        $text = Get-Content (Join-Path $PSScriptRoot `
            '..\lib\Processes.ps1') -Raw
        $text | Should -Match 'Get-Command Get-WTMedian'
        $text | Should -Match "Join-Path \`$PSScriptRoot 'Common\.ps1'"
    }
}
