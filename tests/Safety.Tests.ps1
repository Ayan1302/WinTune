# Pester 5 tests for Phase 1 safety: lib/Journal.ps1, lib/ApplyGate.ps1,
# lib/GameMode.ps1, lib/Maintain.ps1.
# Run on Windows:  Invoke-Pester .\tests\Safety.Tests.ps1
# (Mirrors tests/test_journal.py; the Python suite runs cross-platform,
# this one guards the PowerShell ports. Live process/powercfg paths are
# not exercised -- pure planning, dry-run and journal file behaviour are.)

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
    function Get-WTStartupEntries { @() }

    . (Join-Path $PSScriptRoot '..\lib\Next.ps1')
    . (Join-Path $PSScriptRoot '..\lib\Journal.ps1')
    . (Join-Path $PSScriptRoot '..\lib\ApplyGate.ps1')
    . (Join-Path $PSScriptRoot '..\lib\GameMode.ps1')
    . (Join-Path $PSScriptRoot '..\lib\Maintain.ps1')

    $script:FakeState = @{}
    $script:FakeGetter = {
        param($Path)
        if ($script:FakeState.ContainsKey($Path)) {
            return @{ Exists = $true; Value = $script:FakeState[$Path] }
        }
        return @{ Exists = $false; Value = $null }
    }
    $script:FakeSetter = {
        param($Path, $Value, $Exists)
        if ($Exists) { $script:FakeState[$Path] = $Value }
        else { $script:FakeState.Remove($Path) }
    }
}

Describe 'Journal entry construction (pure)' {
    It 'records intent, prior state and undo action' {
        $entry = New-WTJournalEntry -Path 'power.plan' `
            -Before 'balanced' -After 'high-performance'
        $entry.kind | Should -Be 'update'
        $entry.before | Should -Be 'balanced'
        $entry.after | Should -Be 'high-performance'
        $entry.undo.value | Should -Be 'balanced'
        $entry.undo.exists | Should -BeTrue
        $entry.state | Should -Be 'pending'
        $entry.landed | Should -BeFalse
    }
    It 'create entries undo by deleting' {
        $entry = New-WTJournalEntry -Path 'dns.servers' -Before $null `
            -After @('1.1.1.1') -BeforeExists $false
        $entry.kind | Should -Be 'create'
        $entry.undo.exists | Should -BeFalse
    }
    It 'refuses protected paths at journal construction' {
        { New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'defender.realtime'; After = $false }
        ) } | Should -Throw '*protected*'
        { New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'services.wuauserv.startmode'; After = 'disabled' }
        ) } | Should -Throw '*protected*'
    }
    It 'refuses duplicate change paths' {
        { New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'a' },
            [pscustomobject]@{ Path = 'power.plan'; After = 'b' }
        ) } | Should -Throw '*duplicate*'
    }
    It 'enforces the entry lifecycle' {
        $journal = New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'x' })
        { Set-WTJournalEntryState $journal 0 'verified' } |
            Should -Throw '*illegal transition*'
        Set-WTJournalEntryState $journal 0 'landed' | Out-Null
        Set-WTJournalEntryState $journal 0 'verified' | Out-Null
        $journal.entries[0].verified | Should -BeTrue
    }
    It 'value equality is strict about bools, numeric about numbers' {
        Test-WTJournalValueEqual $true 'True' | Should -BeFalse
        Test-WTJournalValueEqual 1 1.0 | Should -BeTrue
        Test-WTJournalValueEqual 'balanced' 'BALANCED' | Should -BeTrue
        Test-WTJournalValueEqual $null $null | Should -BeTrue
        Test-WTJournalValueEqual @('a', 'b') @('a', 'b') | Should -BeTrue
    }
    It 'detects incomplete journals' {
        $journal = New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'x' })
        Test-WTJournalIncomplete $journal | Should -BeTrue  # planned
        $journal.status = 'applied'
        Test-WTJournalIncomplete $journal | Should -BeFalse
        $journal.status = 'rolled-back'
        $journal.entries[0].state = 'landed'
        $journal.entries[0].landed = $true
        Test-WTJournalIncomplete $journal | Should -BeTrue
    }
}

Describe 'Journal apply / undo / recovery' {
    BeforeEach {
        $script:FakeState = @{ 'power.plan' = 'balanced' }
    }
    It 'dry-run mutates nothing and writes no journal' {
        $journalPath = Join-Path $TestDrive 'dry.json'
        $result = Invoke-WTJournalApply -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'high-performance' }
        ) -Getter $script:FakeGetter -Setter $script:FakeSetter `
            -JournalPath $journalPath
        $result.DryRun | Should -BeTrue
        $script:FakeState['power.plan'] | Should -Be 'balanced'
        Test-Path $journalPath | Should -BeFalse
        $result.Journal.entries[0].before | Should -Be 'balanced'
    }
    It 'writes the journal BEFORE the first mutation, then verifies' {
        $journalPath = Join-Path $TestDrive 'apply.json'
        $script:SeenAtMutation = $null
        $setter = {
            param($Path, $Value, $Exists)
            $onDisk = Get-Content $journalPath -Raw | ConvertFrom-Json
            $script:SeenAtMutation = $onDisk
            if ($Exists) { $script:FakeState[$Path] = $Value }
            else { $script:FakeState.Remove($Path) }
        }
        $result = Invoke-WTJournalApply -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'high-performance' }
        ) -Getter $script:FakeGetter -Setter $setter `
            -JournalPath $journalPath -Apply
        $script:SeenAtMutation.status | Should -Be 'applying'
        $script:SeenAtMutation.entries[0].before | Should -Be 'balanced'
        $result.Journal.status | Should -Be 'applied'
        $result.Journal.entries[0].state | Should -Be 'verified'
        $script:FakeState['power.plan'] | Should -Be 'high-performance'
    }
    It 're-apply is an idempotent noop' {
        $changes = @([pscustomobject]@{
            Path = 'power.plan'; After = 'high-performance' })
        Invoke-WTJournalApply -Changes $changes -Getter $script:FakeGetter `
            -Setter $script:FakeSetter `
            -JournalPath (Join-Path $TestDrive 'one.json') -Apply | Out-Null
        $script:SetterCalls = 0
        $countingSetter = {
            param($Path, $Value, $Exists)
            $script:SetterCalls++
            if ($Exists) { $script:FakeState[$Path] = $Value }
        }
        $again = Invoke-WTJournalApply -Changes $changes `
            -Getter $script:FakeGetter -Setter $countingSetter `
            -JournalPath (Join-Path $TestDrive 'two.json') -Apply
        $script:SetterCalls | Should -Be 0
        $again.Journal.entries[0].state | Should -Be 'skipped-noop'
    }
    It 'undo restores and verifies; dry-run undo changes nothing' {
        $journalPath = Join-Path $TestDrive 'undo.json'
        Invoke-WTJournalApply -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'power-saver' }
        ) -Getter $script:FakeGetter -Setter $script:FakeSetter `
            -JournalPath $journalPath -Apply | Out-Null
        $preview = Undo-WTJournal -JournalPath $journalPath `
            -Getter $script:FakeGetter -Setter $script:FakeSetter
        $preview.DryRun | Should -BeTrue
        $preview.WouldRestore | Should -Contain 'power.plan'
        $script:FakeState['power.plan'] | Should -Be 'power-saver'
        $undone = Undo-WTJournal -JournalPath $journalPath `
            -Getter $script:FakeGetter -Setter $script:FakeSetter -Apply
        $undone.Journal.status | Should -Be 'undone'
        $script:FakeState['power.plan'] | Should -Be 'balanced'
        # Second undo: verified no-op, not an error.
        Undo-WTJournal -JournalPath $journalPath `
            -Getter $script:FakeGetter -Setter $script:FakeSetter `
            -Apply | Out-Null
        $script:FakeState['power.plan'] | Should -Be 'balanced'
    }
    It 'recovers a crashed apply from the journal alone' {
        $journalPath = Join-Path $TestDrive 'crash.json'
        $journal = New-WTJournal -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'high-performance' })
        $journal.entries[0].before = 'balanced'
        $journal.entries[0].undo.value = 'balanced'
        $journal.entries[0].state = 'verified'
        $journal.entries[0].landed = $true
        $journal.status = 'applying'
        Write-WTJournal $journal $journalPath | Out-Null
        $script:FakeState['power.plan'] = 'high-performance'
        $preview = Invoke-WTJournalRecovery -JournalPath $journalPath `
            -Getter $script:FakeGetter -Setter $script:FakeSetter
        $preview.Action | Should -Be 'would-roll-back'
        $script:FakeState['power.plan'] | Should -Be 'high-performance'
        $recovered = Invoke-WTJournalRecovery -JournalPath $journalPath `
            -Getter $script:FakeGetter -Setter $script:FakeSetter -Apply
        $recovered.Action | Should -Be 'rolled-back'
        $script:FakeState['power.plan'] | Should -Be 'balanced'
        (Read-WTJournal $journalPath).status | Should -Be 'rolled-back'
    }
    It 'reads legacy Declarative.ps1 journals and corrupt ones loudly' {
        $legacyPath = Join-Path $TestDrive 'legacy.json'
        @{
            status = 'applied'; time = '2026-12-19T00:00:00'
            entries = @(@{
                path = 'power.plan'; kind = 'update'
                before = 'balanced'; after = 'high-performance'
                landed = $true })
        } | ConvertTo-Json -Depth 4 | Set-Content $legacyPath -Encoding UTF8
        $journal = Read-WTJournal $legacyPath
        $journal.entries[0].state | Should -Be 'landed'
        $journal.entries[0].undo.value | Should -Be 'balanced'
        $badPath = Join-Path $TestDrive 'bad.json'
        '{not json' | Set-Content $badPath -Encoding UTF8
        { Read-WTJournal $badPath } | Should -Throw '*Unreadable journal*'
        $found = @(Find-WTIncompleteJournal -Directory $TestDrive)
        @($found | Where-Object Status -eq 'corrupt').Count |
            Should -BeGreaterOrEqual 1
    }
}

Describe 'Apply gate' {
    It 'opens for a valid config and safe changes' {
        $cfg = [pscustomobject]@{
            power = [pscustomobject]@{ plan = 'balanced' }
            gameMode = [pscustomobject]@{ closeApps = @('Spotify') }
        }
        Assert-WTApplyGate -Config $cfg -Changes @(
            [pscustomobject]@{ Path = 'power.plan'; After = 'balanced' }
        ) | Should -BeTrue
    }
    It 'refuses typo config before any mutation' {
        $cfg = [pscustomobject]@{ stratup = [pscustomobject]@{} }
        { Assert-WTApplyGate -Config $cfg } | Should -Throw '*Apply gate refused*'
    }
    It 'refuses protected changes and refused plan actions' {
        { Assert-WTApplyGate -Changes @(
            [pscustomobject]@{ Path = 'firewall.enabled'; After = $false }
        ) } | Should -Throw '*protected*'
        $plan = [pscustomobject]@{
            Actions = @([pscustomobject]@{
                Path = 'defender.realtime'; Kind = 'refused-protected' })
            Refused = @()
        }
        { Assert-WTApplyGate -Plan $plan } | Should -Throw '*protected*'
    }
    It 'refuses config asking to close protected processes, even by wildcard' {
        foreach ($app in @('MsMpEng', 'ms*', 'explorer.exe')) {
            $cfg = [pscustomobject]@{
                gameMode = [pscustomobject]@{ closeApps = @($app) } }
            { Assert-WTApplyGate -Config $cfg } |
                Should -Throw '*protected process*'
        }
    }
    It 'refuses startup.disable patterns targeting protected items' {
        $cfg = [pscustomobject]@{
            startup = [pscustomobject]@{
                disable = @('*Defender*'); keep = @() } }
        { Assert-WTApplyGate -Config $cfg } | Should -Throw '*protected*'
    }
}

Describe 'Game Mode planning (pure + dry-run)' {
    It 'protects system and Defender processes' {
        Test-WTProtectedProcess 'MsMpEng' | Should -BeTrue
        Test-WTProtectedProcess 'msmpeng.exe' | Should -BeTrue
        Test-WTProtectedProcess 'csrss' | Should -BeTrue
        Test-WTProtectedProcess 'ms*' | Should -BeTrue
        Test-WTProtectedProcess 'Spotify' | Should -BeFalse
    }
    It 'classifies close vs refused-protected' {
        $running = @(
            [pscustomobject]@{ Name = 'Spotify'; Id = 1; Path = 'C:\x\Spotify.exe' },
            [pscustomobject]@{ Name = 'MsMpEng'; Id = 2; Path = 'C:\x\MsMpEng.exe' },
            [pscustomobject]@{ Name = 'Code'; Id = 3; Path = 'C:\x\Code.exe' }
        )
        $plan = @(Get-WTGameModeClosePlan -RunningApps $running `
            -CloseApps @('Spotify', 'MsMpEng'))
        $plan.Count | Should -Be 2
        ($plan | Where-Object Name -eq 'Spotify').Action | Should -Be 'close'
        ($plan | Where-Object Name -eq 'MsMpEng').Action |
            Should -Be 'refused-protected'
    }
    It 'state records every app before anything closes' {
        $plan = @(Get-WTGameModeClosePlan -RunningApps @(
            [pscustomobject]@{ Name = 'Spotify'; Id = 1; Path = 'C:\x\S.exe' },
            [pscustomobject]@{ Name = 'Discord'; Id = 2; Path = 'C:\x\D.exe' }
        ) -CloseApps @('Spotify', 'Discord'))
        $state = New-WTGameModeState -Plan $plan `
            -PowerPlanGuid '381b4222-f694-41f0-9685-ff5bb260df2e'
        $state.apps.Count | Should -Be 2
        $state.apps[1].path | Should -Be 'C:\x\D.exe'
        $state.powerPlanGuid | Should -Be '381b4222-f694-41f0-9685-ff5bb260df2e'
        $state.status | Should -Be 'planned'
    }
    It 'parses powercfg active scheme GUID locale-tolerantly' {
        ConvertFrom-WTPowerCfgActiveScheme `
            'Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)' |
            Should -Be '381b4222-f694-41f0-9685-ff5bb260df2e'
        ConvertFrom-WTPowerCfgActiveScheme 'no guid here' | Should -BeNullOrEmpty
    }
    It 'dry-run start closes nothing and writes no state' {
        $statePath = Join-Path $TestDrive 'game-mode-state.json'
        $result = Start-WTGameMode -CloseApps @('Spotify', 'MsMpEng') `
            -StatePath $statePath -RunningApps @(
                [pscustomobject]@{ Name = 'Spotify'; Id = 1; Path = 'C:\x\S.exe' },
                [pscustomobject]@{ Name = 'MsMpEng'; Id = 2; Path = 'C:\x\M.exe' }
            )
        $result.DryRun | Should -BeTrue
        $result.WouldClose | Should -Contain 'Spotify'
        $result.RefusedProtected | Should -Contain 'MsMpEng'
        Test-Path $statePath | Should -BeFalse
    }
}

Describe 'Maintenance planning (pure + dry-run)' {
    It 'protects system, known-folder and root paths' {
        Test-WTMaintainProtectedPath 'C:\Windows\System32\drivers\x.tmp' |
            Should -BeTrue
        Test-WTMaintainProtectedPath 'C:\Program Files\App\x.tmp' |
            Should -BeTrue
        Test-WTMaintainProtectedPath 'C:\Users\user\Documents\notes.tmp' |
            Should -BeTrue
        Test-WTMaintainProtectedPath 'C:\' | Should -BeTrue
        Test-WTMaintainProtectedPath 'C:\Users\user' | Should -BeTrue
    }
    It 'allowlist: only under explicit temp roots is deletable' {
        $roots = @('C:\Users\user\AppData\Local\Temp')
        Test-WTMaintainProtectedPath `
            'C:\Users\user\AppData\Local\Temp\old.tmp' -AllowedRoots $roots |
            Should -BeFalse
        Test-WTMaintainProtectedPath `
            'C:\Users\user\AppData\Local\Other\old.tmp' -AllowedRoots $roots |
            Should -BeTrue
        # Prefix trick must not escape the allowlist.
        Test-WTMaintainProtectedPath `
            'C:\Users\user\AppData\Local\TempEvil\old.tmp' -AllowedRoots $roots |
            Should -BeTrue
    }
    It 'classifies by age, size, reparse and protection; dedupes' {
        $now = [datetime]'2026-12-19T12:00:00'
        $target = 'C:\Users\user\AppData\Local\Temp'
        $files = @(
            [pscustomobject]@{ FullName = "$target\old.tmp"; Length = 2048
                LastWriteTime = $now.AddDays(-30); Attributes = 'Archive' },
            [pscustomobject]@{ FullName = "$target\old.tmp"; Length = 2048
                LastWriteTime = $now.AddDays(-30); Attributes = 'Archive' },
            [pscustomobject]@{ FullName = "$target\young.tmp"; Length = 2048
                LastWriteTime = $now.AddDays(-1); Attributes = 'Archive' },
            [pscustomobject]@{ FullName = "$target\tiny.tmp"; Length = 10
                LastWriteTime = $now.AddDays(-30); Attributes = 'Archive' },
            [pscustomobject]@{ FullName = "$target\link.tmp"; Length = 2048
                LastWriteTime = $now.AddDays(-30)
                Attributes = 'ReparsePoint' },
            [pscustomobject]@{ FullName = 'C:\Windows\System32\old.tmp'
                Length = 2048; LastWriteTime = $now.AddDays(-30)
                Attributes = 'Archive' }
        )
        $plan = New-WTMaintenancePlan -Files $files -Targets @($target) `
            -OlderThanDays 7 -MinSizeBytes 1024 -Now $now
        $plan.DeleteCount | Should -Be 1
        $plan.DeleteBytes | Should -Be 2048
        @($plan.Items | Where-Object Action -eq 'skip-young').Count |
            Should -Be 1
        @($plan.Items | Where-Object Action -eq 'skip-reparse').Count |
            Should -Be 1
        @($plan.Items | Where-Object Action -eq 'skip-protected').Count |
            Should -Be 1
    }
    It 'guards refuse oversized plans and same-day deletion' {
        $now = [datetime]'2026-12-19T12:00:00'
        $target = 'C:\Users\user\AppData\Local\Temp'
        $files = @([pscustomobject]@{
            FullName = "$target\big.tmp"; Length = 5000000
            LastWriteTime = $now.AddDays(-30); Attributes = 'Archive' })
        $plan = New-WTMaintenancePlan -Files $files -Targets @($target) `
            -OlderThanDays 7 -MaxDeleteBytes 1000000 -Now $now
        $plan.WithinGuards | Should -BeFalse
        { New-WTMaintenancePlan -Files $files -Targets @($target) `
            -OlderThanDays 0 -Now $now } | Should -Throw '*1..365*'
    }
    It 'formats byte sizes' {
        Format-WTByteSize 512 | Should -Be '512 B'
        Format-WTByteSize 2048 | Should -Be '2.0 KB'
        Format-WTByteSize 1610612736 | Should -Be '1.50 GB'
    }
    It 'dry-run deletes nothing; -Apply deletes old, keeps young, journals' {
        $target = Join-Path $TestDrive 'Temp'
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        $old = Join-Path $target 'old.tmp'
        $young = Join-Path $target 'young.tmp'
        'x' * 100 | Set-Content $old
        'x' * 100 | Set-Content $young
        (Get-Item $old).LastWriteTime = (Get-Date).AddDays(-30)
        $preview = Invoke-WTMaintenance -Targets @($target) -OlderThanDays 7
        $preview.DryRun | Should -BeTrue
        $preview.Plan.DeleteCount | Should -Be 1
        Test-Path $old | Should -BeTrue
        $journalPath = Join-Path $TestDrive 'maintenance.json'
        $result = Invoke-WTMaintenance -Targets @($target) `
            -OlderThanDays 7 -JournalPath $journalPath -Apply
        $result.Deleted.Count | Should -Be 1
        Test-Path $old | Should -BeFalse
        Test-Path $young | Should -BeTrue
        $journal = Read-WTJournal $journalPath
        $journal.kind | Should -Be 'maintenance'
        $journal.entries[0].kind | Should -Be 'delete-irreversible'
        $journal.entries[0].state | Should -Be 'verified'
    }
}
