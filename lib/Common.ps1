# WinTune: shared helpers (standalone). PS 5.1 + PS 7 compatible.
#
# Every other lib\*.ps1 module dot-sources this file automatically when
# the helpers are not already loaded, so a fresh download works with no
# setup:  . .\lib\Network.ps1   (or Next, Declarative, Bootstrap, ...)
#
# History: v1.0.0 shipped without this file. The modules were written as
# drop-ins for the original WinTune, whose Common.ps1 provided
# Get-WTMedian / Get-WTPath / Get-WTOpt / Get-WTConfig / Write-WTLog /
# Get-WTStartupEntries -- so on a clean machine the first real-hardware
# run failed with "Get-WTMedian is not recognized". v1.0.1 fixes that:
# WinTune is standalone and depends on nothing outside this repo.
# If you DO load these modules inside the original WinTune, its helpers
# win: each module only loads this file when the helpers are missing.
#
# Everything here is read-only except Get-WTPath, which creates the
# requested folder under the repo root (data\, backups\, ...).

if ($script:WTCommonLoaded) { return }
$script:WTCommonLoaded = $true

# Repo root = parent of lib\. $PSScriptRoot is this file's folder when
# dot-sourced; fall back to the current directory for odd hosts.
if ($PSScriptRoot) {
    $script:WTRoot = Split-Path $PSScriptRoot -Parent
} else {
    $script:WTRoot = (Get-Location).Path
}

function Get-WTRoot {
    # Absolute path of the WinTune folder (parent of lib\).
    if ($script:WTRoot) { return $script:WTRoot }
    if ($PSScriptRoot) { return (Split-Path $PSScriptRoot -Parent) }
    (Get-Location).Path
}

function Get-WTPath {
    # Resolve (and create) a folder under the repo root, e.g.
    # Get-WTPath 'data' -> <root>\data. Relative names only: this must
    # never become a way to write outside the repo.
    param([Parameter(Mandatory)][string]$Name)
    if ([System.IO.Path]::IsPathRooted($Name) -or $Name -match '(^|[\\/])\.\.([\\/]|$)') {
        throw "Get-WTPath: '$Name' must be a relative folder name inside the repo"
    }
    $path = Join-Path (Get-WTRoot) $Name
    if (-not (Test-Path $path)) {
        New-Item -ItemType Directory -Path $path -Force | Out-Null
    }
    $path
}

function Write-WTProgress {
    # Live dashboard progress (v1.25.1): one flushed JSON line the
    # bridge executor streams while PowerShell works. Basename only
    # -- never a full path -- so progress cannot leak folders.
    param([int]$Done = 0, [int]$Total = 0,
          [string]$Current = '', [string]$Stage = 'Working')
    try {
        $name = if ($Current) {
            [IO.Path]::GetFileName($Current) } else { '' }
        $payload = [ordered]@{ done = $Done; total = $Total
            current = $name; stage = $Stage } |
            ConvertTo-Json -Compress
        [Console]::Out.WriteLine("WINTUNE-PROGRESS:$payload")
        [Console]::Out.Flush()
    } catch { }
}

function Get-WTMedian {
    # Median of a numeric list; $null for empty input. The robust centre
    # every verdict in WinTune is built on (one freak value cannot move it).
    param([double[]]$Values)
    if (-not $Values -or $Values.Count -eq 0) { return $null }
    $s = @($Values | Sort-Object)
    $n = $s.Count
    if ($n % 2) { return [double]$s[[int][math]::Floor($n / 2)] }
    return ([double]$s[$n / 2 - 1] + [double]$s[$n / 2]) / 2
}

function Get-WTOpt {
    # Safe property/key access with a default: Get-WTOpt $Config 'power' $null.
    # Works for PSCustomObject (parsed JSON) and hashtables. A present but
    # $null value counts as missing, matching config semantics.
    param($Object, [Parameter(Mandatory)][string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    if ($Object -is [System.Collections.IDictionary]) {
        if ($Object.Contains($Name) -and $null -ne $Object[$Name]) {
            return $Object[$Name]
        }
        return $Default
    }
    if (($Object.PSObject.Properties.Name -contains $Name) -and
            $null -ne $Object.$Name) {
        return $Object.$Name
    }
    return $Default
}

function Get-WTConfigPath {
    # Where the user's config lives, in priority order:
    # $env:WINTUNE_CONFIG, <root>\wintune.json, <root>\config\wintune.json.
    # Returns $null when none exists yet (fresh download).
    $candidates = @()
    if ($env:WINTUNE_CONFIG) { $candidates += $env:WINTUNE_CONFIG }
    $candidates += (Join-Path (Get-WTRoot) 'wintune.json')
    $candidates += (Join-Path (Join-Path (Get-WTRoot) 'config') 'wintune.json')
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

function Get-WTDefaultConfig {
    # Built-in defaults used when there is no wintune.json yet, so the
    # read-only audit/probe paths work on a fresh download with zero
    # setup. Mirrors examples\balanced.json's network section; game
    # endpoints stay empty (never hardcode rotating server addresses).
    [pscustomobject]@{
        network = [pscustomobject]@{
            enabled = $true; probeCount = 100; probeIntervalSec = 0.2
            bufferbloatTest = $true; dnsBenchmark = $true
            endpoints = @()
        }
    }
}

function Get-WTConfig {
    # Load and parse the user's config.
    # Default: throws with beginner instructions when there is none --
    # right for apply paths, which must never guess. With -Optional
    # (read-only audit/probe paths) it returns built-in defaults and
    # prints ONE friendly note per session instead. No throw: even a
    # caught throw is recorded as a TerminatingError in transcripts,
    # which made a successful v1.0.2 run look broken.
    param([switch]$Optional)
    $path = Get-WTConfigPath
    if (-not $path) {
        if ($Optional) {
            if (-not $script:WTConfigNoteShown) {
                $script:WTConfigNoteShown = $true
                Write-Host ("Note: no wintune.json yet, using built-in " +
                    "defaults. To customise: Copy-Item " +
                    ".\examples\balanced.json .\wintune.json")
            }
            return Get-WTDefaultConfig
        }
        throw ("No wintune.json found. Copy an example to get started: " +
               "Copy-Item .\examples\balanced.json .\wintune.json")
    }
    Get-Content $path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Write-WTLog {
    # One-line console log: [INFO] message. -NoConsole keeps it silent
    # (for callers capturing output); the message still goes to Verbose.
    param(
        [Parameter(Mandatory)][string]$Message,
        [string]$Level = 'INFO',
        [switch]$NoConsole
    )
    Write-Verbose "[$Level] $Message"
    if (-not $NoConsole) { Write-Host "[$Level] $Message" }
}

function Get-WTStartupEntries {
    # Read-only inventory of what auto-starts at logon, in the shape the
    # Python recommender expects: Name / Command / Enabled / Source.
    # Sources: per-user and machine Run registry keys (+ 32-bit view) and
    # the Startup folders. Enabled honours Task Manager's StartupApproved
    # state when present (first byte 2 = enabled, 3 = disabled).
    $entries = New-Object System.Collections.ArrayList

    $approved = @{}
    foreach ($base in @(
            'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved',
            'HKLM:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved')) {
        foreach ($sub in @('Run', 'Run32', 'StartupFolder')) {
            $key = Join-Path $base $sub
            if (Test-Path $key) {
                $props = Get-ItemProperty $key -ErrorAction SilentlyContinue
                foreach ($prop in $props.PSObject.Properties) {
                    if ($prop.Value -is [byte[]] -and $prop.Value.Count -gt 0) {
                        $approved[$prop.Name] = ($prop.Value[0] -ne 3)
                    }
                }
            }
        }
    }

    $runKeys = @(
        @{ Path = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run';
           Source = 'Registry (user)' },
        @{ Path = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run';
           Source = 'Registry (machine)' },
        @{ Path = 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run';
           Source = 'Registry (machine, 32-bit)' }
    )
    foreach ($runKey in $runKeys) {
        if (-not (Test-Path $runKey.Path)) { continue }
        $props = Get-ItemProperty $runKey.Path -ErrorAction SilentlyContinue
        foreach ($prop in $props.PSObject.Properties) {
            if ($prop.Name -like 'PS*') { continue }
            $enabled = $true
            if ($approved.ContainsKey($prop.Name)) {
                $enabled = [bool]$approved[$prop.Name]
            }
            [void]$entries.Add([pscustomobject]@{
                Name = $prop.Name; Command = [string]$prop.Value
                Enabled = $enabled; Source = $runKey.Source
            })
        }
    }

    $folders = @(
        @{ Path = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup';
           Source = 'Startup folder (user)' },
        @{ Path = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\Startup';
           Source = 'Startup folder (machine)' }
    )
    foreach ($folder in $folders) {
        if (-not $folder.Path -or -not (Test-Path $folder.Path)) { continue }
        foreach ($file in (Get-ChildItem $folder.Path -File -ErrorAction SilentlyContinue)) {
            if ($file.Name -eq 'desktop.ini') { continue }
            $name = [System.IO.Path]::GetFileNameWithoutExtension($file.Name)
            $enabled = $true
            if ($approved.ContainsKey($file.Name)) {
                $enabled = [bool]$approved[$file.Name]
            } elseif ($approved.ContainsKey($name)) {
                $enabled = [bool]$approved[$name]
            }
            [void]$entries.Add([pscustomobject]@{
                Name = $name; Command = $file.FullName
                Enabled = $enabled; Source = $folder.Source
            })
        }
    }

    @($entries)
}

function ConvertTo-WTQuotedArgument {
    # Single-quote a value for a PRINTED PowerShell command the user
    # may copy/paste: embedded single quotes are doubled, so a path
    # like C:\Users\O'Brien\... cannot break out of the quotes.
    param([AllowEmptyString()][string]$Value)
    return "'" + ($Value -replace "'", "''") + "'"
}

function Write-WTAtomicJson {
    # Atomic JSON persist: write a GUID temp file in the SAME
    # directory, then move it over the destination. A crash/power
    # loss mid-write leaves the previous journal intact instead of
    # a torn half-file that undo cannot parse.
    param(
        [Parameter(Mandatory)]$Object,
        [Parameter(Mandatory)][string]$Path,
        [int]$Depth = 8
    )
    $directory = Split-Path $Path -Parent
    if ($directory -and -not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
    $tmp = "$Path.tmp-$([guid]::NewGuid().ToString('N'))"
    try {
        $Object | ConvertTo-Json -Depth $Depth |
            Set-Content -LiteralPath $tmp -Encoding UTF8 -ErrorAction Stop
        Move-Item -LiteralPath $tmp -Destination $Path -Force `
            -ErrorAction Stop
    } catch {
        if (Test-Path -LiteralPath $tmp) {
            Remove-Item -LiteralPath $tmp -Force `
                -ErrorAction SilentlyContinue
        }
        throw
    }
    $Path
}

function Get-WTUniqueJournalPath {
    # Journal filename with timestamp AND a GUID suffix: two applies
    # in the same millisecond must never overwrite each other's
    # undo record.
    param(
        [Parameter(Mandatory)][string]$Directory,
        [Parameter(Mandatory)][string]$Prefix
    )
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $suffix = [guid]::NewGuid().ToString('N').Substring(0, 8)
    Join-Path $Directory "$Prefix-$stamp-$suffix.json"
}

function Test-WTIPAddressText {
    # Strict IP literal check for values handed to DNS cmdlets:
    # IPAddress.TryParse alone accepts '1' (as 0.0.0.1) and other
    # shorthand, so IPv4 must be four decimal octets and IPv6 must
    # contain a colon. Leading-dash/option-shaped text is refused.
    param([AllowEmptyString()][string]$Value)
    if (-not $Value -or $Value.StartsWith('-')) { return $false }
    $parsed = $null
    if (-not [System.Net.IPAddress]::TryParse($Value, [ref]$parsed)) {
        return $false
    }
    if ($Value.Contains(':')) {
        return ($parsed.AddressFamily -eq
            [System.Net.Sockets.AddressFamily]::InterNetworkV6)
    }
    $parts = @($Value -split '\.')
    if ($parts.Count -ne 4) { return $false }
    foreach ($part in $parts) {
        if ($part -notmatch '^(0|[1-9][0-9]{0,2})$') { return $false }
        if ([int]$part -gt 255) { return $false }
    }
    return ($parsed.AddressFamily -eq
        [System.Net.Sockets.AddressFamily]::InterNetwork)
}
