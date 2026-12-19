# Pester 5 tests for lib/Memory.ps1 + lib/Storage.ps1 pure functions.
# Run on Windows:  Invoke-Pester .\tests\MemoryStorage.Tests.ps1
# (Audit/scan functions touch real Windows CIM, registry and profile
# folders and are intentionally not unit-tested here -- dry-run them
# manually: Invoke-WTMemory, Invoke-WTStorage, Invoke-WTStoragePlan.
# Nothing in these tests moves or deletes a real file.)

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

    . (Join-Path $PSScriptRoot '..\lib\Memory.ps1')
    . (Join-Path $PSScriptRoot '..\lib\Storage.ps1')

    $script:Profile = 'C:\Users\testuser'
}

Describe 'ConvertTo-WTMemoryPressure thresholds' {
    It 'classifies ok / tight / critical by available share' {
        ConvertTo-WTMemoryPressure 8000 16000 | Should -Be 'ok'
        ConvertTo-WTMemoryPressure 2400 16000 | Should -Be 'ok'       # exactly 15%
        ConvertTo-WTMemoryPressure 2000 16000 | Should -Be 'tight'
        ConvertTo-WTMemoryPressure 800 16000  | Should -Be 'tight'    # exactly 5%
        ConvertTo-WTMemoryPressure 500 16000  | Should -Be 'critical'
    }
    It 'returns unknown for bad input instead of guessing' {
        ConvertTo-WTMemoryPressure 100 0   | Should -Be 'unknown'
        ConvertTo-WTMemoryPressure -1 100  | Should -Be 'unknown'
    }
}

Describe 'Get-WTMemoryVerdict' {
    It 'says no cleaner is needed when pressure is ok' {
        $audit = [ordered]@{ total_mb = 16000; available_mb = 8000
                             commit_used_mb = 9000; commit_limit_mb = 20000 }
        Get-WTMemoryVerdict $audit | Should -Match 'no cleaner needed'
    }
    It 'flags critical pressure and a near-full commit charge' {
        $audit = [ordered]@{ total_mb = 16000; available_mb = 400
                             commit_used_mb = 19500; commit_limit_mb = 20000 }
        $verdict = Get-WTMemoryVerdict $audit
        $verdict | Should -Match 'critical'
        $verdict | Should -Match 'system-managed'
    }
    It 'does not guess when totals are missing' {
        $audit = [ordered]@{ total_mb = $null; available_mb = $null }
        Get-WTMemoryVerdict $audit | Should -Match 'no verdict guessed'
    }
}

Describe 'Get-WTStartupExeName' {
    It 'extracts the exe basename from a quoted command' {
        Get-WTStartupExeName '"C:\Apps\Chat\chat.exe" --minimized' |
            Should -Be 'chat'
        Get-WTStartupExeName 'C:\Apps\Sync\sync.exe /background' |
            Should -Be 'sync'
    }
    It 'returns null when the command names no exe' {
        Get-WTStartupExeName 'C:\Users\testuser\shortcut.lnk' |
            Should -BeNullOrEmpty
        Get-WTStartupExeName '' | Should -BeNullOrEmpty
    }
}

Describe 'Get-WTFileCategory' {
    It 'maps extensions to tidy categories' {
        Get-WTFileCategory 'C:\Users\testuser\Downloads\setup.exe' |
            Should -Be 'Installers'
        Get-WTFileCategory 'disc.iso'   | Should -Be 'Installers'
        Get-WTFileCategory 'notes.pdf'  | Should -Be 'Documents'
        Get-WTFileCategory 'photo.JPG'  | Should -Be 'Images'
        Get-WTFileCategory 'clip.mkv'   | Should -Be 'Videos'
        Get-WTFileCategory 'backup.zip' | Should -Be 'Archives'
        Get-WTFileCategory 'mystery.xyz' | Should -Be 'Other'
        Get-WTFileCategory 'noextension' | Should -Be 'Other'
    }
}

Describe 'Test-WTPathAllowedForMove' {
    It 'allows files inside the user profile' {
        Test-WTPathAllowedForMove 'C:\Users\testuser\Downloads\setup.exe' `
            -UserProfileRoot $script:Profile | Should -BeTrue
        Test-WTPathAllowedForMove 'C:/Users/testuser/Documents/a.pdf' `
            -UserProfileRoot $script:Profile | Should -BeTrue
    }
    It 'denies system paths' {
        Test-WTPathAllowedForMove 'C:\Windows\System32\evil.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'C:\Program Files\App\app.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'C:\Program Files (x86)\App\app.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'D:\Windows\file.tmp' `
            -UserProfileRoot $script:Profile | Should -BeFalse
    }
    It 'denies outside-profile, root, relative and traversal paths' {
        Test-WTPathAllowedForMove 'D:\Games\setup.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        # Prefix trick: a sibling profile is not inside this profile.
        Test-WTPathAllowedForMove 'C:\Users\testuser2\Downloads\setup.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'C:\Users\testuser' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'C:\' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'Downloads\setup.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathAllowedForMove 'C:\Users\testuser\..\Windows\x.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
    }
    It 'allows an explicit quarantine root, but never a system root' {
        $quarantine = 'D:\WinTune\backups\storage\quarantine'
        Test-WTPathAllowedForMove "$quarantine\2026-12-19\Downloads\setup.exe" `
            -UserProfileRoot $script:Profile `
            -AllowedRoots @($quarantine) | Should -BeTrue
        Test-WTPathAllowedForMove 'C:\Windows\Temp\x.tmp' `
            -UserProfileRoot $script:Profile `
            -AllowedRoots @('C:\Windows') | Should -BeFalse
    }
}

Describe 'Get-WTQuarantinePath' {
    It 'builds dated quarantine paths keeping the parent folder' {
        Get-WTQuarantinePath `
            -FromPath 'C:\Users\testuser\Downloads\setup.exe' `
            -QuarantineRoot 'C:\Users\testuser\quarantine' `
            -DateStamp '2026-12-19' |
            Should -Be 'C:\Users\testuser\quarantine\2026-12-19\Downloads\setup.exe'
    }
}

Describe 'Get-WTStoragePlan (synthetic scan)' {
    BeforeAll {
        $script:Scan = [pscustomobject]@{
            old_installers = @(
                [pscustomobject]@{ path = 'C:\Users\testuser\Downloads\setup.exe'
                                   size_mb = 250.0; age_days = 200 },
                [pscustomobject]@{ path = 'C:\Windows\setup.exe'
                                   size_mb = 10.0; age_days = 200 }
            )
            large_files = @(
                # Same file as the old installer: planned once only.
                [pscustomobject]@{ path = 'C:\Users\testuser\Downloads\setup.exe'
                                   size_mb = 250.0; age_days = 200 },
                [pscustomobject]@{ path = 'C:\Users\testuser\Videos\match.mp4'
                                   size_mb = 4000.0; age_days = 700
                                   last_write_time = '2024-03-01T10:00:00' },
                [pscustomobject]@{ path = 'D:\Elsewhere\big.zip'
                                   size_mb = 900.0; age_days = 30 }
            )
        }
        $script:Plan = @(Get-WTStoragePlan -Scan $script:Scan `
            -QuarantineRoot 'C:\Users\testuser\quarantine' `
            -TidyRoot 'C:\Users\testuser\WinTune-Organised' `
            -UserProfileRoot $script:Profile -DateStamp '2026-12-19')
    }
    It 'quarantines old installers and tidies large files by type/year' {
        $script:Plan.Count | Should -Be 2
        $script:Plan[0].action | Should -Be 'quarantine'
        $script:Plan[0].to | Should -Be `
            'C:\Users\testuser\quarantine\2026-12-19\Downloads\setup.exe'
        $script:Plan[1].action | Should -Be 'move'
        $script:Plan[1].to | Should -Be `
            'C:\Users\testuser\WinTune-Organised\Videos\2024\match.mp4'
    }
    It 'never plans system or outside-profile paths, and dedupes' {
        @($script:Plan | Where-Object { $_.from -like 'C:\Windows*' }).Count |
            Should -Be 0
        @($script:Plan | Where-Object { $_.from -like 'D:\*' }).Count |
            Should -Be 0
        @($script:Plan | Where-Object {
            $_.from -eq 'C:\Users\testuser\Downloads\setup.exe' }).Count |
            Should -Be 1
    }
}

Describe 'Invoke-WTStoragePlan dry-run and refusal' {
    It 'dry-run reports the plan and moves nothing' {
        $plan = @([pscustomobject]@{
            action = 'quarantine'
            from = 'C:\Users\testuser\Downloads\setup.exe'
            to = 'C:\Users\testuser\quarantine\2026-12-19\Downloads\setup.exe'
            size_mb = 250.0; reason = 'test' })
        $result = Invoke-WTStoragePlan -Plan $plan `
            -UserProfileRoot $script:Profile
        $result.dry_run | Should -BeTrue
        $result.count | Should -Be 1
        $result.journal_path | Should -BeNullOrEmpty
    }
    It 'profile paths are not system folders (Users container)' {
        # v1.3.1 regression: 'users' is blocklisted as a top-level
        # drive folder, but C:\Users\<name>\... is the standard
        # profile shape and must remain plannable.
        Test-WTPathInSystemOrAppFolder `
            'C:\Users\testuser\Downloads\setup.exe' `
            -UserProfileRoot $script:Profile | Should -BeFalse
        Test-WTPathInSystemOrAppFolder `
            'C:\Users\testuser\Documents\a.pdf' | Should -BeFalse
        Test-WTPathInSystemOrAppFolder `
            'C:\Users\testuser\SteamLibrary\game.exe' `
            -UserProfileRoot $script:Profile | Should -BeTrue
        Test-WTPathInSystemOrAppFolder 'D:\Users\file.txt' |
            Should -BeTrue
    }
    It 'refuses a plan touching a system path' {
        $plan = @([pscustomobject]@{
            action = 'move'
            from = 'C:\Windows\System32\drivers\etc\hosts'
            to = 'C:\Users\testuser\WinTune-Organised\Other\2026\hosts'
            size_mb = 0.1; reason = 'test' })
        { Invoke-WTStoragePlan -Plan $plan `
            -UserProfileRoot $script:Profile } |
            Should -Throw '*Refusing to move*'
    }
    It 'refuses an unknown action' {
        $plan = @([pscustomobject]@{
            action = 'delete'
            from = 'C:\Users\testuser\Downloads\setup.exe'
            to = 'C:\Users\testuser\quarantine\setup.exe'
            size_mb = 1.0; reason = 'test' })
        { Invoke-WTStoragePlan -Plan $plan `
            -UserProfileRoot $script:Profile } |
            Should -Throw '*unknown action*'
    }
}

Describe 'Undo-WTStoragePlan validation' {
    It 'throws a clear error for a missing journal' {
        { Undo-WTStoragePlan -JournalPath '.\no-such-journal.json' } |
            Should -Throw '*Journal not found*'
    }
    It 'throws for an unknown journal kind' {
        $path = Join-Path $TestDrive 'bad-kind.json'
        '{"kind":"network","applied":true,"entries":[{"from":"a","to":"b"}]}' |
            Set-Content $path
        { Undo-WTStoragePlan -JournalPath $path } |
            Should -Throw '*unknown kind*'
    }
    It 'is a safe no-op for a journal that was never applied' {
        $path = Join-Path $TestDrive 'not-applied.json'
        '{"kind":"storage-plan","applied":false,"entries":[{"action":"quarantine","from":"C:\\Users\\testuser\\Downloads\\setup.exe","to":"C:\\Users\\testuser\\quarantine\\setup.exe","status":"pending"}]}' |
            Set-Content $path
        { Undo-WTStoragePlan -JournalPath $path } | Should -Not -Throw
    }
}

Describe 'Get-WTUninstallCommands (review only)' {
    It 'generates escaped winget strings and executes nothing' {
        $apps = @(
            [pscustomobject]@{ name = "Bob's App"; publisher = 'Bob'
                               size_mb = 10.0; install_date = '2025-01-01' },
            [pscustomobject]@{ name = ''; publisher = $null
                               size_mb = $null; install_date = $null }
        )
        $commands = @(Get-WTUninstallCommands -Apps $apps)
        $commands.Count | Should -Be 1
        $commands[0].command |
            Should -Be "winget uninstall --name 'Bob''s App' --exact"
        $commands[0].note | Should -Match 'not executed'
    }
}

Describe 'v1.4.3 regression: shortcuts are never organised' {
    It 'classifies shortcuts and system files, allows normal files' {
        Get-WTOrganiserSkipReason 'Game.lnk' |
            Should -Be 'shortcut -- left in place'
        Get-WTOrganiserSkipReason 'Site.URL' |
            Should -Be 'shortcut -- left in place'
        Get-WTOrganiserSkipReason 'desktop.ini' |
            Should -Be 'system file -- left in place'
        Get-WTOrganiserSkipReason 'report.pdf' |
            Should -BeNullOrEmpty
    }

    It 'drive plan excludes shortcuts, lists them skipped' {
        $inventory = [pscustomobject]@{
            root = 'D:\Desktop'
            loose_files = @(
                [pscustomobject]@{ name = 'Game.lnk'
                    path = 'D:\Desktop\Game.lnk'
                    size_mb = 0.01; age_days = 5 },
                [pscustomobject]@{ name = 'Site.url'
                    path = 'D:\Desktop\Site.url'
                    size_mb = 0.01; age_days = 5 },
                [pscustomobject]@{ name = 'desktop.ini'
                    path = 'D:\Desktop\desktop.ini'
                    size_mb = 0.0; age_days = 5 },
                [pscustomobject]@{ name = 'report.pdf'
                    path = 'D:\Desktop\report.pdf'
                    size_mb = 1.0; age_days = 5 }
            )
            folders = @()
        }
        $result = Get-WTDrivePlan -Inventory $inventory
        $result.count | Should -Be 1
        $result.plan[0].from | Should -Be 'D:\Desktop\report.pdf'
        @($result.skipped | Where-Object {
            $_.reason -eq 'shortcut -- left in place' }).Count |
            Should -Be 2
        @($result.skipped | Where-Object {
            $_.name -eq 'desktop.ini' }).Count | Should -Be 1
    }

    It 'documents plan excludes shortcuts, lists them skipped' {
        $docs = Join-Path $env:USERPROFILE 'Documents'
        $inventory = [pscustomobject]@{
            root = $docs
            loose_files = @(
                [pscustomobject]@{ name = 'Game.lnk'
                    path = (Join-Path $docs 'Game.lnk')
                    size_mb = 0.01; age_days = 5 },
                [pscustomobject]@{ name = 'cv.pdf'
                    path = (Join-Path $docs 'cv.pdf')
                    size_mb = 0.5; age_days = 5 }
            )
            subfolders = @()
        }
        $result = Get-WTDocumentsPlan -Inventory $inventory
        $result.count | Should -Be 1
        $result.plan[0].from | Should -Match 'cv\.pdf$'
        @($result.skipped | Where-Object {
            $_.name -eq 'Game.lnk' -and
            $_.reason -eq 'shortcut -- left in place' }).Count |
            Should -Be 1
    }
}
