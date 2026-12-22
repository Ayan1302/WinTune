# Shared Pester fixture root (v1.24.1).
#
# Pester's $TestDrive lives under AppData\Local\Temp, which the
# v1.24.0 audit correctly made a protected location: relocate,
# merge and duplicate-quarantine refuse AppData sources and
# destinations, so every move round-trip test failed in CI
# (156 passed / 10 failed) even though the product rule is right.
#
# The fix is in the fixtures, not the protection: move tests plant
# files in a unique folder inside the repo checkout
# (.wintune-pester-tmp\<guid>, gitignored), which is an ordinary
# personal folder on the same drive. If the checkout itself sits
# under a protected location (AppData, Program Files, Windows),
# fall back to the Public profile, which is user-writable and not
# protected. AppData\Local\Temp stays refused for real users:
# temp is scratch Windows may clean, never a move target.

function Test-WTTestRootProtected {
    param([string]$Path)
    return ($Path -match
        '(?i)\\(appdata|program files( \(x86\))?|windows|' +
        'programdata|\.ssh)(\\|$)')
}

function New-WTTestRoot {
    $repoRoot = Split-Path $PSScriptRoot -Parent
    $bases = @((Join-Path $repoRoot '.wintune-pester-tmp'))
    if ($env:PUBLIC) {
        $bases += (Join-Path $env:PUBLIC 'WinTunePesterTmp')
    }
    foreach ($base in $bases) {
        if (Test-WTTestRootProtected $base) { continue }
        $root = Join-Path $base ([guid]::NewGuid().ToString('N'))
        try {
            New-Item -ItemType Directory -Path $root -Force `
                -ErrorAction Stop | Out-Null
            return $root
        } catch {
            continue
        }
    }
    throw 'Could not create a Pester test root outside AppData.'
}

function Remove-WTTestRoot {
    param([string]$Path)
    if (-not $Path) { return }
    # Only ever delete a guid folder this helper created.
    $leaf = Split-Path $Path -Leaf
    $parent = Split-Path (Split-Path $Path -Parent) -Leaf
    if ($parent -notin @('.wintune-pester-tmp',
                         'WinTunePesterTmp')) { return }
    if ($leaf -notmatch '^[0-9a-f]{32}$') { return }
    Remove-Item -LiteralPath $Path -Recurse -Force `
        -ErrorAction SilentlyContinue
}
