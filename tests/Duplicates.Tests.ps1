# Pester 5 tests for lib/Duplicates.ps1 (v1.4.1).
# Run on Windows:  Invoke-Pester .\tests\Duplicates.Tests.ps1
# Planted files live in a repo-local test root only (TestRoot.ps1;
# Pester's TestDrive is under AppData, a protected move location);
# outside it, and the apply/undo test restores everything.

BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\Duplicates.ps1')
    . (Join-Path $PSScriptRoot 'TestRoot.ps1')
    $script:TestRoot = New-WTTestRoot

    function New-TestFile {
        param([string]$Path, [int]$SizeBytes, [byte]$Fill = 65)
        $dir = Split-Path $Path -Parent
        if (-not (Test-Path -LiteralPath $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
        }
        $bytes = New-Object byte[] $SizeBytes
        for ($i = 0; $i -lt $SizeBytes; $i++) { $bytes[$i] = $Fill }
        [System.IO.File]::WriteAllBytes($Path, $bytes)
    }
}

Describe 'Get-WTDuplicateCopyRank' {
    It 'flags (1) and - Copy suffixes only' {
        Get-WTDuplicateCopyRank 'D:\Downloads\Photos.zip' |
            Should -Be 0
        Get-WTDuplicateCopyRank 'D:\Downloads\Photos (1).zip' |
            Should -Be 1
        Get-WTDuplicateCopyRank 'D:\Downloads\Photos (12).zip' |
            Should -Be 1
        Get-WTDuplicateCopyRank 'D:\Downloads\Photos - Copy.zip' |
            Should -Be 1
        Get-WTDuplicateCopyRank 'D:\Downloads\Copy of Photos.zip' |
            Should -Be 0
    }
}

Describe 'Test-WTDuplicateManagedPath' {
    It 'refuses app/game/system folders, allows Organised' {
        Test-WTDuplicateManagedPath `
            'D:\SteamLibrary\steamapps\common\game\data.pak' |
            Should -BeTrue
        Test-WTDuplicateManagedPath `
            'D:\Downloads\Organised\Archives\2024\Photos.zip' |
            Should -BeFalse
        Test-WTDuplicateManagedPath `
            'C:\Users\testuser\Downloads\setup.exe' |
            Should -BeFalse
    }
}

Describe 'Get-WTDuplicateKeepChoice' {
    It 'keeps the copy without a (1) suffix' {
        $choice = Get-WTDuplicateKeepChoice -Files @(
            [ordered]@{ path = 'D:\Downloads\Photos (1).zip'
                        age_days = 500 },
            [ordered]@{ path = 'D:\Downloads\Organised\Archives\2024\Photos.zip'
                        age_days = 10 })
        $choice.keep.path | Should -Match 'Photos\.zip$'
        $choice.keep.path | Should -Not -Match '\(1\)'
        $choice.reason | Should -Match '\(1\)'
        @($choice.extras).Count | Should -Be 1
    }
    It 'then prefers shortest path, then oldest' {
        $choice = Get-WTDuplicateKeepChoice -Files @(
            [ordered]@{ path = 'D:\Downloads\Organised\Archives\2024\Photos.zip'
                        age_days = 900 },
            [ordered]@{ path = 'D:\Downloads\Photos.zip'
                        age_days = 10 })
        $choice.keep.path | Should -Be 'D:\Downloads\Photos.zip'
        $choice = Get-WTDuplicateKeepChoice -Files @(
            [ordered]@{ path = 'D:\Downloads\a\Photos.zip'
                        age_days = 10 },
            [ordered]@{ path = 'D:\Downloads\b\Photos.zip'
                        age_days = 900 })
        $choice.keep.path | Should -Match '\\b\\Photos\.zip$'
        $choice.reason | Should -Match 'oldest'
    }
}

Describe 'Get-WTSampleHash' {
    It 'matches for identical large files, differs otherwise' {
        $a = Join-Path $script:TestRoot 'big-a.bin'
        $b = Join-Path $script:TestRoot 'big-b.bin'
        $c = Join-Path $script:TestRoot 'big-c.bin'
        New-TestFile $a (9MB) 65
        New-TestFile $b (9MB) 65
        New-TestFile $c (9MB) 66
        Get-WTSampleHash $a (9MB) | Should -Be (Get-WTSampleHash $b (9MB))
        Get-WTSampleHash $a (9MB) |
            Should -Not -Be (Get-WTSampleHash $c (9MB))
    }
}

Describe 'Get-WTDuplicateScan + plan on planted files' {
    BeforeAll {
        $script:ScanRoot = Join-Path $script:TestRoot 'Downloads'
        New-TestFile (Join-Path $script:ScanRoot `
            'Organised\Archives\2024\Photos.zip') (2MB) 65
        New-TestFile (Join-Path $script:ScanRoot `
            'Organised\Archives\2024\Photos (1).zip') (2MB) 65
        New-TestFile (Join-Path $script:ScanRoot 'Photos (6).zip') `
            (2MB) 65
        New-TestFile (Join-Path $script:ScanRoot 'unique.zip') `
            (2MB) 66
        New-TestFile (Join-Path $script:ScanRoot 'tiny.txt') 100 65
        New-TestFile (Join-Path $script:ScanRoot 'tiny (1).txt') 100 65
        New-TestFile (Join-Path $script:ScanRoot `
            'SteamLibrary\steamapps\common\game\data.pak') (2MB) 65
        $script:Scan = Get-WTDuplicateScan `
            -Roots @($script:ScanRoot) -Quiet
    }
    It 'finds one verified group of three, skips small + managed' {
        @($script:Scan.groups).Count | Should -Be 1
        @($script:Scan.groups[0].files).Count | Should -Be 3
        $script:Scan.groups[0].hash | Should -Not -BeNullOrEmpty
    }
    It 'plans quarantine for extras, keep has no (1) suffix' {
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine')
        $planResult.count | Should -Be 2
        $planResult.groups[0].keep | Should -Match 'Photos\.zip$'
        $planResult.groups[0].keep | Should -Not -Match '\(\d+\)'
        foreach ($move in @($planResult.plan)) {
            $move.action | Should -Be 'quarantine'
            $move.reason | Should -Match 'SHA256'
        }
    }
    It 'apply + undo round-trips through the journal machinery' {
        $quarantine = Join-Path $script:TestRoot 'quarantine'
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan `
            -QuarantineRoot $quarantine
        $result = Invoke-WTStoragePlan -Plan $planResult.plan `
            -AllowedSourceRoots @($script:ScanRoot) `
            -AllowedDestinationRoots @($quarantine) `
            -AllowOrganisedSources `
            -JournalDir (Join-Path $script:TestRoot 'journals') -Apply
        $result.count | Should -Be 2
        foreach ($move in @($planResult.plan)) {
            Test-Path -LiteralPath $move.from | Should -BeFalse
        }
        Test-Path -LiteralPath $planResult.groups[0].keep |
            Should -BeTrue
        Undo-WTStoragePlan -JournalPath $result.journal_path
        foreach ($move in @($planResult.plan)) {
            Test-Path -LiteralPath $move.from | Should -BeTrue
        }
    }
    It 'refuses organised sources without the explicit switch' {
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine')
        { Invoke-WTStoragePlan -Plan $planResult.plan `
            -AllowedSourceRoots @($script:ScanRoot) `
            -AllowedDestinationRoots `
                @((Join-Path $script:TestRoot 'quarantine')) } |
            Should -Throw '*Refusing to move*'
    }
}

Describe 'v1.4.1 regression: Organised tree actually scanned' {
    BeforeAll {
        # Own tree (Downloads2): the shared TestRoot is NOT reset
        # between Describes like Pester's TestDrive was, so reusing
        # 'Downloads' merged this scan with the planted-files scan
        # above (5-file group, v1.24.1 CI failure).
        $script:Downloads = Join-Path $script:TestRoot 'Downloads2'
        $script:Organised = Join-Path $script:Downloads 'Organised'
        New-TestFile (Join-Path $script:Organised `
            'PDFs\2023\lecture.pdf') (2MB) 65
        New-TestFile (Join-Path $script:Organised `
            'PDFs\2023\lecture (1).pdf') (2MB) 65
        New-TestFile (Join-Path $script:Downloads `
            'SteamLibrary\steamapps\common\game\data.pak') `
            (2MB) 65
        # Overlapping roots, exactly like the real default.
        $script:Scan2 = Get-WTDuplicateScan `
            -Roots @($script:Organised, $script:Downloads) -Quiet
    }
    It 'finds the planted pair inside Organised\PDFs\2023' {
        @($script:Scan2.groups).Count | Should -Be 1
        @($script:Scan2.groups[0].files).Count | Should -Be 2
        foreach ($file in @($script:Scan2.groups[0].files)) {
            $file.path | Should -Match 'Organised'
        }
    }
    It 'reports per-root stats; game folder still refused' {
        @($script:Scan2.root_stats).Count | Should -Be 2
        $script:Scan2.root_stats[0].candidate_files |
            Should -BeGreaterThan 0
        Test-WTDuplicateManagedPath `
            (Join-Path $script:Downloads `
                'SteamLibrary\steamapps\common\game\data.pak') `
            -Root $script:Downloads | Should -BeTrue
        Test-WTDuplicateManagedPath `
            (Join-Path $script:Organised 'PDFs\2023\lecture.pdf') `
            -Root $script:Organised | Should -BeFalse
    }
    It 'export header values are substituted, not literal {0}' {
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan2 `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine2')
        $out = Export-WTDuplicatePlan -Scan $script:Scan2 `
            -PlanResult $planResult `
            -OutDir (Join-Path $script:TestRoot 'dup-out')
        $text = Get-Content -LiteralPath $out.txt -Raw
        $text | Should -Not -Match '\{0\}'
        $text | Should -Match 'Scanned \d+ file\(s\); floor 1 MB; verified groups: 1'
        $text | Should -Match 'candidate\(s\)'
    }
}

Describe 'v1.4.2 regression: overlapping roots, no phantom groups' {
    BeforeAll {
        $script:Downloads3 = Join-Path $script:TestRoot 'Downloads3'
        $script:Organised3 = Join-Path $script:Downloads3 'Organised'
        New-TestFile (Join-Path $script:Organised3 `
            'Archives\2024\Photos.zip') (2MB) 65
        New-TestFile (Join-Path $script:Downloads3 'Photos (1).zip') `
            (2MB) 65
        New-TestFile (Join-Path $script:Organised3 `
            'Archives\2024\unique.zip') (2MB) 66
        $script:Scan3 = Get-WTDuplicateScan `
            -Roots @($script:Organised3, $script:Downloads3) -Quiet
    }
    It 'one group, one extra, reclaim equals one copy' {
        @($script:Scan3.groups).Count | Should -Be 1
        @($script:Scan3.groups[0].files).Count | Should -Be 2
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan3 `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine3')
        @($planResult.groups).Count | Should -Be 1
        $planResult.count | Should -Be 1
        $planResult.groups[0].copies | Should -Be 2
        @($planResult.groups[0].extras).Count | Should -Be 1
        $planResult.reclaimable_mb |
            Should -Be $planResult.groups[0].size_mb
        # Overlap is reported, not double-counted as scanned.
        $script:Scan3.root_stats[1].overlap_files |
            Should -BeGreaterThan 0
        $script:Scan3.scanned_files | Should -Be 3
    }
    It 'single file under overlapping roots is not a group' {
        $root = Join-Path $script:TestRoot 'Downloads4'
        $org = Join-Path $root 'Organised'
        New-TestFile (Join-Path $org 'PDFs\2023\only.pdf') (2MB) 65
        $scan = Get-WTDuplicateScan -Roots @($org, $root) -Quiet
        @($scan.groups).Count | Should -Be 0
        $planResult = Get-WTDuplicatePlan -Scan $scan `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine4')
        $planResult.count | Should -Be 0
        @($planResult.groups).Count | Should -Be 0
    }
    It 'plan drops a phantom group listing one path twice' {
        $phantom = [ordered]@{
            groups = @([ordered]@{
                hash = 'abc'; size_mb = 10.0
                files = @(
                    [ordered]@{ path = 'D:\Downloads\Organised\a.zip'
                                age_days = 5 },
                    [ordered]@{ path = 'D:\Downloads\Organised\a.zip'
                                age_days = 5 }) }) }
        $planResult = Get-WTDuplicatePlan -Scan $phantom `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine5')
        $planResult.count | Should -Be 0
        @($planResult.groups).Count | Should -Be 0
        $planResult.reclaimable_mb | Should -Be 0
    }
    It 'export never shows a keep-only group' {
        $planResult = Get-WTDuplicatePlan -Scan $script:Scan3 `
            -QuarantineRoot (Join-Path $script:TestRoot 'quarantine3')
        $out = Export-WTDuplicatePlan -Scan $script:Scan3 `
            -PlanResult $planResult `
            -OutDir (Join-Path $script:TestRoot 'dup-out3')
        $text = Get-Content -LiteralPath $out.txt -Raw
        ([regex]::Matches($text, 'KEEP')).Count |
            Should -Be ([regex]::Matches($text, 'QUARANTINE')).Count
        $text | Should -Not -Match 'reclaim 0 MB\)'
    }
}

AfterAll {
    Remove-WTTestRoot $script:TestRoot
}
