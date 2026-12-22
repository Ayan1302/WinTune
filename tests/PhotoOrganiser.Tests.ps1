# Pester tests for lib/PhotoOrganiser.ps1 (v1.25.0).
# Fixtures are synthetic: JPEG/HEIC with EXIF DateTimeOriginal and
# a MOV with QuickTime creationdate, built byte-for-byte.
BeforeAll {
    . (Join-Path $PSScriptRoot '..\lib\PhotoOrganiser.ps1')
    . (Join-Path $PSScriptRoot 'TestRoot.ps1')
    $script:JpegB64 = '/9j/4QBoRXhpZgAASUkqAAgAAAACADIBAgAUAAAAOAAAAGmHBAABAAAAJgAAAAAAAAABAAOQAgAUAAAATAAAAAAAAAAyMDI2OjEyOjIyIDE0OjMwOjE1ADIwMjY6MTI6MjIgMTQ6MzA6MTUA/9pqcGVnZGF0YQ=='
    $script:HeicB64 = 'AAAAGGZ0eXBoZWljAAAAAGhlaWNtaWYxAAAAu21ldGEAAAAAAAAAI2lpbmYAAAAAAAEAAAAVaW5mZQIAAAAAAQAARXhpZgAAAAAgaWxvYwEAAABEAAABAAEAAQAAAAEAAAAAAAAAZAAAAGxpZGF0AAAAAE1NACoAAAAIAAIBMgACAAAAFAAAADiHaQAEAAAAAQAAACYAAAAAAAGQAwACAAAAFAAAAEwAAAAAMjAyNTowMTowMyAwOTowNTowNwAyMDI1OjAxOjAzIDA5OjA1OjA3AAAAAEhtZGF0AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=='
    $script:MovB64 = 'AAAAGFZ0eXBxdCAgAAAAAHF0ICAAAABWbW9vdgAAAE51ZHRhAAAARm1ldGEAAAAAY29tLmFwcGxlLnF1aWNrdGltZS5jcmVhdGlvbmRhdGUAMjAyNi0xMi0yMlQxNDozMDoxNSswNTMwAAAAABBtZGF0AAAAAAAAAAA='
    function Write-TestBytes {
        param([string]$Path, [string]$Base64)
        $parent = Split-Path $Path -Parent
        if (-not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force |
                Out-Null
        }
        [IO.File]::WriteAllBytes($Path,
            [Convert]::FromBase64String($Base64))
    }
}

Describe 'Get-WTPhotoDate' {
    BeforeEach { $script:TestRoot = New-WTTestRoot }
    AfterEach { Remove-WTTestRoot $script:TestRoot }
    It 'reads EXIF DateTimeOriginal from JPEG and HEIC' {
        $jpg = Join-Path $script:TestRoot 'IMG_1.JPG'
        $heic = Join-Path $script:TestRoot 'IMG_2.HEIC'
        Write-TestBytes $jpg $script:JpegB64
        Write-TestBytes $heic $script:HeicB64
        (Get-WTPhotoDate $jpg).date |
            Should -Be ([datetime]::new(2026, 12, 22, 14, 30, 15))
        (Get-WTPhotoDate $heic).date |
            Should -Be ([datetime]::new(2025, 1, 3, 9, 5, 7))
    }
    It 'reads QuickTime creationdate from MOV' {
        $mov = Join-Path $script:TestRoot 'IMG_3.MOV'
        Write-TestBytes $mov $script:MovB64
        (Get-WTPhotoDate $mov).source | Should -Be 'creationdate'
    }
}

Describe 'Organise-WTPhotos apply + Undo-WTPhotoOrganise' {
    BeforeEach { $script:TestRoot = New-WTTestRoot }
    AfterEach { Remove-WTTestRoot $script:TestRoot }
    It 'renames/files by date taken, undo restores originals' {
        $src = Join-Path $script:TestRoot 'iPhone'
        $dest = Join-Path $script:TestRoot 'Photos'
        $journalDir = Join-Path $script:TestRoot 'backups\photos'
        Write-TestBytes (Join-Path $src 'IMG_1234.HEIC') $script:HeicB64
        Write-TestBytes (Join-Path $src 'IMG_9.JPG') $script:JpegB64
        [IO.File]::WriteAllText((Join-Path $src 'IMG_X.HEIC'), 'junk')
        $plan = Get-WTPhotoPlan -Source $src -Destination $dest
        $plan.ok | Should -BeTrue
        $plan.summary.move_count | Should -Be 2
        $plan.summary.missing_date_count | Should -Be 1

        $result = Organise-WTPhotos -Source $src `
            -Destination $dest -Apply -JournalDir $journalDir `
            -QuarantineRoot (Join-Path $script:TestRoot 'WinTune-Quarantine')
        Test-Path (Join-Path $dest `
            '2025\01\2025-01-03_090507_IMG_1234.heic') |
            Should -BeTrue
        Test-Path (Join-Path $dest `
            '2026\12\2026-12-22_143015_IMG_9.jpg') | Should -BeTrue
        # No date inside: labelled and left exactly where it was.
        Test-Path (Join-Path $src 'IMG_X.HEIC') | Should -BeTrue
        Test-Path $result.journal_path | Should -BeTrue

        $undone = Undo-WTPhotoOrganise `
            -JournalPath $result.journal_path
        $undone.undone | Should -BeTrue
        Test-Path (Join-Path $src 'IMG_1234.HEIC') | Should -BeTrue
        Test-Path (Join-Path $src 'IMG_9.JPG') | Should -BeTrue
        Test-Path $dest | Should -BeFalse
    }

    It 'dry-run moves nothing; fallback is labelled opt-in' {
        $src = Join-Path $script:TestRoot 'import'
        $dest = Join-Path $script:TestRoot 'Photos'
        $path = Join-Path $src 'IMG_X.HEIC'
        New-Item -ItemType Directory -Path $src -Force | Out-Null
        [IO.File]::WriteAllText($path, 'junk')
        (Get-Item $path).LastWriteTime =
            [datetime]::new(2024, 6, 1, 10, 0, 0)
        $dry = Organise-WTPhotos -Source $src -Destination $dest
        $dry.dry_run | Should -BeTrue
        $dry.plan.summary.move_count | Should -Be 0
        Test-Path $dest | Should -BeFalse
        $plan = Get-WTPhotoPlan -Source $src -Destination $dest `
            -FallbackModified
        $plan.summary.fallback_count | Should -Be 1
        @($plan.entries)[0].date_source |
            Should -Be 'modified-fallback'
    }
}
