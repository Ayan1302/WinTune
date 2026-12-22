# Pester tests for lib/MergeFolders.ps1 (v1.23.0).
BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\MergeFolders.ps1')
    . (Join-Path $PSScriptRoot 'TestRoot.ps1')
    function Write-TestFile {
        param([string]$Path, [string]$Text)
        $parent = Split-Path $Path -Parent
        if (-not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force |
                Out-Null
        }
        Set-Content -LiteralPath $Path -Value $Text -NoNewline
    }
}

Describe 'Get-WTMergePlan' {
    BeforeEach { $script:TestRoot = New-WTTestRoot }
    AfterEach { Remove-WTTestRoot $script:TestRoot }
    It 'renames same-name different files, keeps both' {
        $p2 = Join-Path $script:TestRoot 'Photos 2'
        $p3 = Join-Path $script:TestRoot 'Photos 3'
        $dest = Join-Path $script:TestRoot 'Photos'
        Write-TestFile (Join-Path $p2 'img.jpg') 'aaaa'
        Write-TestFile (Join-Path $p3 'img.jpg') 'bbbb'
        Write-TestFile (Join-Path $p3 '2024\trip.jpg') 'trip!'
        $plan = Get-WTMergePlan -Sources @($p2, $p3) `
            -Destination $dest
        $plan.ok | Should -BeTrue
        $plan.summary.move_count | Should -Be 3
        $plan.summary.renamed_count | Should -Be 1
        @($plan.entries | Where-Object {
            $_.to -like '*img (2).jpg' }).Count | Should -Be 1
    }

    It 'quarantines exact duplicates, never deletes' {
        $p2 = Join-Path $script:TestRoot 'A 2'
        $p3 = Join-Path $script:TestRoot 'A 3'
        $dest = Join-Path $script:TestRoot 'A'
        Write-TestFile (Join-Path $dest 'img.jpg') 'same-bytes'
        Write-TestFile (Join-Path $p2 'img.jpg') 'same-bytes'
        Write-TestFile (Join-Path $p3 'unique.jpg') 'unique!!'
        $plan = Get-WTMergePlan -Sources @($p2, $p3) `
            -Destination $dest
        $plan.ok | Should -BeTrue
        $plan.summary.duplicate_count | Should -Be 1
        $dup = @($plan.entries |
            Where-Object { $_.action -eq 'duplicate' })[0]
        $dup.to | Should -Match 'WinTune-Quarantine'
        $dup.reason | Should -Match 'never deleted'
    }

    It 'skips shortcuts and system files' {
        $p2 = Join-Path $script:TestRoot 'B 2'
        $dest = Join-Path $script:TestRoot 'B'
        Write-TestFile (Join-Path $p2 'real.jpg') 'real'
        Write-TestFile (Join-Path $p2 'link.lnk') 'shortcut'
        Write-TestFile (Join-Path $p2 'desktop.ini') 'ini'
        $plan = Get-WTMergePlan -Sources @($p2) -Destination $dest
        $plan.summary.skipped_count | Should -Be 2
        $plan.summary.move_count | Should -Be 1
    }

    It 'refuses overlap, destination inside source, missing' {
        $p2 = Join-Path $script:TestRoot 'C 2'
        New-Item -ItemType Directory -Path (Join-Path $p2 'inner') `
            -Force | Out-Null
        $overlap = Get-WTMergePlan `
            -Sources @($p2, (Join-Path $p2 'inner')) `
            -Destination (Join-Path $script:TestRoot 'C')
        $overlap.ok | Should -BeFalse
        $inside = Get-WTMergePlan -Sources @($p2) `
            -Destination (Join-Path $p2 'merged')
        $inside.ok | Should -BeFalse
        $missing = Get-WTMergePlan `
            -Sources @((Join-Path $script:TestRoot 'nope')) `
            -Destination (Join-Path $script:TestRoot 'C')
        $missing.ok | Should -BeFalse
        @($missing.refusal_details |
            Where-Object { $_.code -eq 'source_missing' }).Count |
            Should -Be 1
    }
}

Describe 'Merge-WTFolders apply + Undo-WTMergeFolders' {
    BeforeEach { $script:TestRoot = New-WTTestRoot }
    AfterEach { Remove-WTTestRoot $script:TestRoot }
    It 'merges, removes empty sources, undo restores originals' {
        $p2 = Join-Path $script:TestRoot 'Photos 2'
        $p3 = Join-Path $script:TestRoot 'Photos 3'
        $dest = Join-Path $script:TestRoot 'Photos'
        $journalDir = Join-Path $script:TestRoot 'backups\merge'
        Write-TestFile (Join-Path $p2 'img.jpg') 'aaaa'
        Write-TestFile (Join-Path $p3 'img.jpg') 'bbbb'
        Write-TestFile (Join-Path $p3 'img2.jpg') 'aaaa'
        New-Item -ItemType Directory `
            -Path (Join-Path $p2 'empty-sub') -Force | Out-Null
        $result = Merge-WTFolders -Sources @($p2, $p3) `
            -Destination $dest -Apply -JournalDir $journalDir `
            -QuarantineRoot (Join-Path $script:TestRoot 'WinTune-Quarantine')
        Test-Path (Join-Path $dest 'img.jpg') | Should -BeTrue
        Test-Path (Join-Path $dest 'img (2).jpg') | Should -BeTrue
        # img2.jpg is an exact duplicate of img.jpg: quarantined.
        Test-Path (Join-Path $dest 'img2.jpg') | Should -BeFalse
        Test-Path $p2 | Should -BeFalse
        Test-Path $p3 | Should -BeFalse
        Test-Path $result.journal_path | Should -BeTrue

        $undone = Undo-WTMergeFolders `
            -JournalPath $result.journal_path
        $undone.undone | Should -BeTrue
        (Get-Content (Join-Path $p2 'img.jpg') -Raw) |
            Should -Be 'aaaa'
        (Get-Content (Join-Path $p3 'img.jpg') -Raw) |
            Should -Be 'bbbb'
        (Get-Content (Join-Path $p3 'img2.jpg') -Raw) |
            Should -Be 'aaaa'
        Test-Path (Join-Path $p2 'empty-sub') | Should -BeTrue
        Test-Path $dest | Should -BeFalse
    }

    It 'dry-run moves nothing' {
        $p2 = Join-Path $script:TestRoot 'D 2'
        $dest = Join-Path $script:TestRoot 'D'
        Write-TestFile (Join-Path $p2 'img.jpg') 'aaaa'
        $dry = Merge-WTFolders -Sources @($p2) -Destination $dest
        $dry.dry_run | Should -BeTrue
        Test-Path (Join-Path $p2 'img.jpg') | Should -BeTrue
        Test-Path $dest | Should -BeFalse
    }
}
