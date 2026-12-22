# Pester tests for lib/Relocate.ps1 (v1.5.0).
BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\Relocate.ps1')
    . (Join-Path $PSScriptRoot 'TestRoot.ps1')
}

Describe 'Get-WTRelocatePlan validation' {
    It 'accepts a same-drive archive move' {
        $plan = Get-WTRelocatePlan -Source 'D:\Desktop\2025\archive' `
            -DestinationParent 'D:\Archive\2025' -LeaveShortcut `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false `
            -ShortcutExistsOverride $false
        $plan.ok | Should -BeTrue
        $plan.destination | Should -Be 'D:\Archive\2025\archive'
        $plan.shortcut_path | Should -Be 'D:\Desktop\2025\archive.lnk'
        $plan.same_drive | Should -BeTrue
    }
    It 'refuses cross-drive without -AllowCrossDrive' {
        $plan = Get-WTRelocatePlan -Source 'D:\Desktop\archive' `
            -DestinationParent 'E:\Archive' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $plan.ok | Should -BeFalse
        ($plan.refusals -join ' ') | Should -Match 'Cross-drive'
        $allowed = Get-WTRelocatePlan -Source 'D:\Desktop\archive' `
            -DestinationParent 'E:\Archive' -AllowCrossDrive `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $allowed.ok | Should -BeTrue
    }
    It 'refuses existing destination and nested moves' {
        $exists = Get-WTRelocatePlan -Source 'D:\Desktop\archive' `
            -DestinationParent 'D:\Archive' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $true
        $exists.ok | Should -BeFalse
        $nested = Get-WTRelocatePlan -Source 'D:\Desktop\archive' `
            -DestinationParent 'D:\Desktop\archive\sub' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $nested.ok | Should -BeFalse
    }
    It 'refuses system/game folders on either side' {
        $game = Get-WTRelocatePlan -Source 'D:\SteamLibrary\game' `
            -DestinationParent 'D:\Archive' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $game.ok | Should -BeFalse
        $into = Get-WTRelocatePlan -Source 'D:\Desktop\archive' `
            -DestinationParent 'D:\node_modules' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $into.ok | Should -BeFalse
    }

    It 'refuses AppData\Local\Temp on either side (v1.24.1)' {
        # Temp is scratch Windows may clean; the v1.24.0 audit
        # protection stands. CI fixtures moved out of TestDrive
        # (which lives there) instead of weakening this rule.
        $temp = 'C:\Users\runneradmin\AppData\Local\Temp\Pester_x\archive'
        $fromTemp = Get-WTRelocatePlan -Source $temp `
            -DestinationParent 'D:\Archive' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $fromTemp.ok | Should -BeFalse
        @($fromTemp.refusal_details |
            Where-Object { $_.code -eq 'source_protected' }).Count |
            Should -Be 1
        $intoTemp = Get-WTRelocatePlan `
            -Source 'D:\Desktop\archive' `
            -DestinationParent 'C:\Users\runneradmin\AppData\Local\Temp\Pester_x' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $intoTemp.ok | Should -BeFalse
        @($intoTemp.refusal_details |
            Where-Object {
                $_.code -eq 'destination_protected' }).Count |
            Should -Be 1
    }
    It 'refusal details carry calm code and suggestion (v1.12.2)' {
        $plan = Get-WTRelocatePlan -Source 'C:\games' `
            -DestinationParent 'D:\games' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        $plan.ok | Should -BeFalse
        $cross = @($plan.refusal_details |
            Where-Object { $_.code -eq 'cross_drive' })
        $cross.Count | Should -Be 1
        $cross[0].calm | Should -Match 'different drives'
        $cross[0].suggestion | Should -Match 'Steam/Epic'
        $game = Get-WTRelocatePlan -Source 'D:\SteamLibrary\game' `
            -DestinationParent 'D:\Archive' `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false
        @($game.refusal_details |
            Where-Object { $_.code -eq 'source_protected' }).Count |
            Should -Be 1
    }

    It 'cross-drive allowed plan flags acknowledgement + free space (v1.15.0)' {
        $plan = Get-WTRelocatePlan -Source 'C:\games\ELDEN.RING' `
            -DestinationParent 'D:\games' -AllowCrossDrive `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false `
            -SourceBytesOverride 66240000000 `
            -DestinationFreeBytesOverride 200000000000
        $plan.ok | Should -BeTrue
        $plan.cross_drive | Should -BeTrue
        $plan.requires_acknowledgement | Should -BeTrue
        ($plan.warnings -join ' ') | Should -Match 'games folder'
        $short = Get-WTRelocatePlan -Source 'C:\games\ELDEN.RING' `
            -DestinationParent 'D:\games' -AllowCrossDrive `
            -SourceExistsOverride $true `
            -DestinationExistsOverride $false `
            -SourceBytesOverride 1000 `
            -DestinationFreeBytesOverride 999
        $short.ok | Should -BeFalse
        @($short.refusal_details |
            Where-Object { $_.code -eq 'insufficient_space' }).Count |
            Should -Be 1
    }
    It 'same-drive logic is pure and conservative' {
        Test-WTSameDrive 'D:\a' 'd:\b' | Should -BeTrue
        Test-WTSameDrive 'D:\a' 'E:\b' | Should -BeFalse
        Test-WTSameDrive 'relative\a' 'D:\b' | Should -BeFalse
    }
}

Describe 'Move-WTFolder dry-run / apply / undo round-trip' {
    BeforeEach {
        $script:TestRoot = New-WTTestRoot
        $script:srcParent = Join-Path $script:TestRoot 'Desktop\2025'
        $script:src = Join-Path $script:srcParent 'archive'
        $script:destParent = Join-Path $script:TestRoot 'Archive\2025'
        $script:journalDir = Join-Path $script:TestRoot 'backups\relocate'
        New-Item -ItemType Directory -Path (Join-Path $script:src 'sub') `
            -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $script:src 'a.txt') 'hello'
        Set-Content -LiteralPath (Join-Path $script:src 'sub\b.txt') 'world'
    }
    AfterEach {
        Remove-WTTestRoot $script:TestRoot
    }
    It 'dry-run moves nothing' {
        $result = Move-WTFolder -Source $script:src `
            -DestinationParent $script:destParent `
            -JournalDir $script:journalDir
        $result.dry_run | Should -BeTrue
        Test-Path -LiteralPath $script:src | Should -BeTrue
        Test-Path -LiteralPath (Join-Path $script:destParent 'archive') |
            Should -BeFalse
    }
    It 'apply moves whole folder, journals, undo restores' {
        $result = Move-WTFolder -Source $script:src `
            -DestinationParent $script:destParent -Apply `
            -JournalDir $script:journalDir
        $result.dry_run | Should -BeFalse
        Test-Path -LiteralPath $script:src | Should -BeFalse
        $moved = Join-Path $script:destParent 'archive\sub\b.txt'
        Test-Path -LiteralPath $moved | Should -BeTrue
        Test-Path -LiteralPath $result.journal_path | Should -BeTrue
        $journal = Get-Content -LiteralPath $result.journal_path -Raw |
            ConvertFrom-Json
        $journal.status | Should -Be 'applied'
        $journal.file_count | Should -Be 2

        Undo-WTFolderMove -JournalPath $result.journal_path | Out-Null
        Test-Path -LiteralPath (Join-Path $script:src 'a.txt') |
            Should -BeTrue
        Test-Path -LiteralPath (Join-Path $script:destParent 'archive') |
            Should -BeFalse
        { Undo-WTFolderMove -JournalPath $result.journal_path } |
            Should -Throw
    }
    It 'apply with -LeaveShortcut creates and undo removes shortcut' {
        $result = Move-WTFolder -Source $script:src `
            -DestinationParent $script:destParent -Apply -LeaveShortcut `
            -JournalDir $script:journalDir
        $shortcut = "$($script:src).lnk"
        Test-Path -LiteralPath $shortcut | Should -BeTrue
        Undo-WTFolderMove -JournalPath $result.journal_path | Out-Null
        Test-Path -LiteralPath $shortcut | Should -BeFalse
        Test-Path -LiteralPath $script:src | Should -BeTrue
    }
    It 'refuses when destination already exists' {
        New-Item -ItemType Directory `
            -Path (Join-Path $script:destParent 'archive') -Force |
            Out-Null
        { Move-WTFolder -Source $script:src `
            -DestinationParent $script:destParent -Apply `
            -JournalDir $script:journalDir } | Should -Throw
        Test-Path -LiteralPath (Join-Path $script:src 'a.txt') |
            Should -BeTrue
    }
}
