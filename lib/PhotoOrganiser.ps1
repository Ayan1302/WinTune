# WinTune: photo organiser by date taken (v1.25.0).
# PS 5.1 + PS 7 compatible.
#
# iPhone imports (IMG_1234.HEIC / .MOV) are renamed to
# YYYY-MM-DD_HHmmss_IMG_1234.heic and filed under YYYY\MM using the
# date INSIDE the file -- EXIF DateTimeOriginal for HEIC/JPEG,
# QuickTime creationdate / mvhd creation_time for MOV/MP4 -- never
# the file modified date. Files with no date inside are labelled
# and skipped, unless -FallbackModified is explicitly given (then
# every such entry is marked modified-fallback in plan + journal).
# Nothing is converted or re-encoded: HEIC stays HEIC, byte for byte.
# Live Photo pairs (same stem photo + video) and .aae/.xmp sidecars
# move together under the photo's date. Exact duplicates (size +
# SHA256) are kept aside in WinTune-Quarantine, never deleted;
# same-name different files are kept both, renamed 'name (2)'.
# Preview first (dry-run default), journal BEFORE anything moves,
# verified after, Undo restores original names/locations.
# Mirror of wintune_next/photos.py.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}
if (-not (Get-Command Test-WTPathInSystemOrAppFolder `
        -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Storage.ps1')
}
if (-not (Get-Command Get-WTDriveLetter -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Relocate.ps1')
}
if (-not (Get-Command Get-WTPreflightSkip -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Hardening.ps1')
}

function ConvertFrom-WTExifDateText {
    param([string]$Text)
    if (-not $Text) { return $null }
    $clean = $Text.Trim([char]0).Trim()
    foreach ($fmt in @('yyyy:MM:dd HH:mm:ss', 'yyyy-MM-dd HH:mm:ss')) {
        $dt = [datetime]::MinValue
        if ([datetime]::TryParseExact($clean, $fmt,
                [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]::None, [ref]$dt)) {
            if ($dt.Year -ge 1990 -and $dt.Year -le 2100) {
                return $dt
            }
        }
    }
    return $null
}

function Get-WTTiffDates {
    <# EXIF dates from a TIFF block in $Bytes at $Base. Defensive:
       structural surprises yield fewer dates, never a throw. #>
    param([byte[]]$Bytes, [int]$Base)
    $out = @{}
    try {
        if ($Base + 8 -gt $Bytes.Length) { return $out }
        $little = $null
        if ($Bytes[$Base] -eq 0x49 -and $Bytes[$Base + 1] -eq 0x49) {
            $little = $true
        } elseif ($Bytes[$Base] -eq 0x4D -and
                $Bytes[$Base + 1] -eq 0x4D) {
            $little = $false
        } else { return $out }
        $u16 = {
            param($Off)
            if ($little) {
                return [int]$Bytes[$Off] -bor
                    ([int]$Bytes[$Off + 1] -shl 8)
            }
            return ([int]$Bytes[$Off] -shl 8) -bor
                [int]$Bytes[$Off + 1]
        }
        $u32 = {
            param($Off)
            if ($little) {
                return [long]$Bytes[$Off] -bor
                    ([long]$Bytes[$Off + 1] -shl 8) -bor
                    ([long]$Bytes[$Off + 2] -shl 16) -bor
                    ([long]$Bytes[$Off + 3] -shl 24)
            }
            return ([long]$Bytes[$Off] -shl 24) -bor
                ([long]$Bytes[$Off + 1] -shl 16) -bor
                ([long]$Bytes[$Off + 2] -shl 8) -bor
                [long]$Bytes[$Off + 3]
        }
        if ((& $u16 ($Base + 2)) -ne 42) { return $out }
        $typeSizes = @{ 1 = 1; 2 = 1; 3 = 2; 4 = 4; 5 = 8; 7 = 1;
                        9 = 4; 10 = 8 }
        $readIfd = {
            param($Offset)
            $tags = @{}
            if ($Offset -le 0 -or $Base + $Offset + 2 -gt $Bytes.Length) {
                return $tags
            }
            $count = & $u16 ($Base + $Offset)
            if ($count -gt 512) { return $tags }
            for ($i = 0; $i -lt $count; $i++) {
                $entry = $Base + $Offset + 2 + $i * 12
                if ($entry + 12 -gt $Bytes.Length) { break }
                $tag = & $u16 $entry
                $typ = & $u16 ($entry + 2)
                $num = & $u32 ($entry + 4)
                $unit = if ($typeSizes.ContainsKey($typ)) {
                    $typeSizes[$typ] } else { 1 }
                $size = $unit * $num
                if ($size -le 4) {
                    $raw = $Bytes[($entry + 8)..($entry + 7 + $size)]
                } else {
                    $ptr = & $u32 ($entry + 8)
                    if ($size -gt 65536 -or
                            $Base + $ptr + $size -gt $Bytes.Length) {
                        continue
                    }
                    $raw = $Bytes[($Base + $ptr)..($Base + $ptr + $size - 1)]
                }
                $tags[$tag] = $raw
            }
            return $tags
        }
        $ascii = {
            param($Tags, $Tag)
            if (-not $Tags.ContainsKey($Tag)) { return $null }
            $raw = [byte[]]$Tags[$Tag]
            $text = [Text.Encoding]::ASCII.GetString($raw)
            return ($text -split [char]0)[0]
        }
        $ifd0 = & $readIfd (& $u32 ($Base + 4))
        $dt = ConvertFrom-WTExifDateText (& $ascii $ifd0 0x0132)
        if ($dt) { $out['DateTime'] = $dt }
        if ($ifd0.ContainsKey(0x8769)) {
            $raw = [byte[]]$ifd0[0x8769]
            if ($raw.Length -ge 4) {
                $ptr = if ($little) {
                    [long]$raw[0] -bor ([long]$raw[1] -shl 8) -bor
                        ([long]$raw[2] -shl 16) -bor
                        ([long]$raw[3] -shl 24)
                } else {
                    ([long]$raw[0] -shl 24) -bor
                        ([long]$raw[1] -shl 16) -bor
                        ([long]$raw[2] -shl 8) -bor [long]$raw[3]
                }
                $exif = & $readIfd $ptr
                foreach ($pair in @(@(0x9003, 'DateTimeOriginal'),
                                    @(0x9004, 'CreateDate'))) {
                    $value = ConvertFrom-WTExifDateText `
                        (& $ascii $exif $pair[0])
                    if ($value) { $out[$pair[1]] = $value }
                }
            }
        }
    } catch { return $out }
    return $out
}

function Read-WTPhotoBytes {
    param([string]$Path, [int]$MaxBytes)
    $stream = $null
    try {
        $stream = [IO.File]::OpenRead($Path)
        $count = [int][Math]::Min($stream.Length, $MaxBytes)
        $buffer = New-Object byte[] $count
        $read = 0
        while ($read -lt $count) {
            $n = $stream.Read($buffer, $read, $count - $read)
            if ($n -le 0) { break }
            $read += $n
        }
        if ($read -lt $count) { $buffer = $buffer[0..($read - 1)] }
        return , $buffer
    } catch { return , ([byte[]]@()) }
    finally { if ($stream) { $stream.Dispose() } }
}

function Find-WTBytes {
    # ASCII needle search via Latin-1 string view: a PowerShell
    # byte loop over a 16 MB HEIC head would take minutes.
    param([byte[]]$Haystack, [byte[]]$Needle, [int]$Start = 0)
    if ($Needle.Length -eq 0 -or $Haystack.Length -lt $Needle.Length) {
        return -1
    }
    $latin1 = [Text.Encoding]::GetEncoding(28591)
    $text = $latin1.GetString($Haystack)
    $needleText = $latin1.GetString($Needle)
    return $text.IndexOf($needleText, $Start,
        [StringComparison]::Ordinal)
}

function Get-WTPhotoDate {
    <# (date, source-label) from inside the file, or $null.
       HEIC: bounded scan for the Exif TIFF block. JPEG: APP1.
       Video: creationdate text, else mvhd/tkhd/mdhd UTC time. #>
    param([Parameter(Mandatory)][string]$Path)
    $ext = [IO.Path]::GetExtension($Path).ToLowerInvariant()
    if ($ext -in @('.jpg', '.jpeg')) {
        $bytes = Read-WTPhotoBytes $Path (1024 * 1024)
        if ($bytes.Length -lt 4 -or $bytes[0] -ne 0xFF -or
                $bytes[1] -ne 0xD8) { return $null }
        $pos = 2
        while ($pos + 4 -le $bytes.Length) {
            if ($bytes[$pos] -ne 0xFF) { break }
            $marker = $bytes[$pos + 1]
            if ($marker -eq 0xDA) { break }
            $length = ([int]$bytes[$pos + 2] -shl 8) -bor
                [int]$bytes[$pos + 3]
            if ($length -lt 2) { break }
            if ($marker -eq 0xE1 -and $pos + 10 -le $bytes.Length -and
                    [Text.Encoding]::ASCII.GetString(
                        $bytes, $pos + 4, 4) -eq 'Exif') {
                $dates = Get-WTTiffDates $bytes ($pos + 10)
                foreach ($name in @('DateTimeOriginal', 'CreateDate',
                                    'DateTime')) {
                    if ($dates.ContainsKey($name)) {
                        return [pscustomobject]@{
                            date = $dates[$name]
                            source = 'exif-' + $name.ToLowerInvariant()
                        }
                    }
                }
                return $null
            }
            $pos += 2 + $length
        }
        return $null
    }
    if ($ext -in @('.heic', '.heif')) {
        $bytes = Read-WTPhotoBytes $Path (16 * 1024 * 1024)
        $needle = [Text.Encoding]::ASCII.GetBytes('Exif')
        $start = 0
        $best = $null
        while ($true) {
            $idx = Find-WTBytes $bytes $needle $start
            if ($idx -lt 0) { break }
            if ($idx + 6 -le $bytes.Length -and
                    $bytes[$idx + 4] -eq 0 -and $bytes[$idx + 5] -eq 0) {
                $dates = Get-WTTiffDates $bytes ($idx + 6)
                if ($dates.ContainsKey('DateTimeOriginal')) {
                    return [pscustomobject]@{
                        date = $dates['DateTimeOriginal']
                        source = 'exif-datetimeoriginal' }
                }
                if ($dates.Count -and -not $best) { $best = $dates }
            }
            $start = $idx + 4
        }
        # Real HEIC Exif items (iloc/idat) start with a 4-byte
        # offset then the TIFF header -- no 'Exif\0\0' prefix,
        # so the scan above misses them (CI Pester v1.25.0).
        # Fall back to TIFF signatures; Get-WTTiffDates only
        # returns plausible EXIF dates, so a stray signature in
        # compressed data yields nothing.
        $sigs = [System.Collections.ArrayList]@()
        [void]$sigs.Add([byte[]](0x49, 0x49, 0x2A, 0x00))
        [void]$sigs.Add([byte[]](0x4D, 0x4D, 0x00, 0x2A))
        foreach ($sig in $sigs) {
            $start = 0
            while ($true) {
                $idx = Find-WTBytes $bytes $sig $start
                if ($idx -lt 0) { break }
                $dates = Get-WTTiffDates $bytes $idx
                if ($dates.ContainsKey('DateTimeOriginal')) {
                    return [pscustomobject]@{
                        date = $dates['DateTimeOriginal']
                        source = 'exif-datetimeoriginal' }
                }
                if ($dates.Count -and -not $best) {
                    $best = $dates
                }
                $start = $idx + 4
            }
        }
        if ($best) {
            foreach ($name in @('CreateDate', 'DateTime')) {
                if ($best.ContainsKey($name)) {
                    return [pscustomobject]@{
                        date = $best[$name]
                        source = 'exif-' + $name.ToLowerInvariant() }
                }
            }
        }
        return $null
    }
    if ($ext -in @('.mov', '.mp4', '.m4v')) {
        $info = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue
        if (-not $info) { return $null }
        $head = Read-WTPhotoBytes $Path (8 * 1024 * 1024)
        # ArrayList, not @($head): @() enumerates a byte[] into
        # single bytes, so the creationdate scan saw 1-char chunks
        # and never matched (CI Pester v1.25.0).
        $chunks = [System.Collections.ArrayList]@()
        [void]$chunks.Add($head)
        if ($info.Length -gt 16 * 1024 * 1024) {
            $stream = $null
            try {
                $stream = [IO.File]::OpenRead($Path)
                [void]$stream.Seek(-8 * 1024 * 1024, 'End')
                $tail = New-Object byte[] (8 * 1024 * 1024)
                $read = 0
                while ($read -lt $tail.Length) {
                    $n = $stream.Read($tail, $read, $tail.Length - $read)
                    if ($n -le 0) { break }
                    $read += $n
                }
                [void]$chunks.Add($tail)
            } catch { }
            finally { if ($stream) { $stream.Dispose() } }
        }
        foreach ($bytes in $chunks) {
            $text = [Text.Encoding]::GetEncoding(28591).GetString($bytes)
            $idx = $text.IndexOf('creationdate')
            if ($idx -ge 0) {
                $window = $text.Substring($idx,
                    [Math]::Min(512, $text.Length - $idx))
                if ($window -match '(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})') {
                    try {
                        $dt = [datetime]::new([int]$Matches[1],
                            [int]$Matches[2], [int]$Matches[3],
                            [int]$Matches[4], [int]$Matches[5],
                            [int]$Matches[6])
                        if ($dt.Year -ge 1990) {
                            return [pscustomobject]@{
                                date = $dt; source = 'creationdate' }
                        }
                    } catch { }
                }
            }
        }
        foreach ($box in @('mvhd', 'tkhd', 'mdhd')) {
            $needle = [Text.Encoding]::ASCII.GetBytes($box)
            foreach ($bytes in $chunks) {
                $start = 0
                while ($true) {
                    $idx = Find-WTBytes $bytes $needle $start
                    if ($idx -lt 0 -or $idx + 12 -gt $bytes.Length) {
                        break
                    }
                    $start = $idx + 4
                    $version = $bytes[$idx + 4]
                    $seconds = $null
                    if ($version -eq 0) {
                        $seconds = ([long]$bytes[$idx + 8] -shl 24) -bor
                            ([long]$bytes[$idx + 9] -shl 16) -bor
                            ([long]$bytes[$idx + 10] -shl 8) -bor
                            [long]$bytes[$idx + 11]
                    } elseif ($version -eq 1 -and
                            $idx + 16 -le $bytes.Length) {
                        $seconds = 0
                        for ($k = 0; $k -lt 8; $k++) {
                            $seconds = ($seconds -shl 8) -bor
                                [long]$bytes[$idx + 8 + $k]
                        }
                    }
                    if ($seconds -and $seconds -gt 0) {
                        try {
                            $utc = [datetime]::new(1904, 1, 1, 0, 0, 0,
                                [DateTimeKind]::Utc).AddSeconds($seconds)
                            $local = $utc.ToLocalTime()
                            if ($local.Year -ge 1990 -and
                                    $local.Year -le 2100) {
                                return [pscustomobject]@{
                                    date = $local
                                    source = 'creation_time' }
                            }
                        } catch { }
                    }
                }
            }
        }
        return $null
    }
    return $null
}

function Get-WTPhotoWalk {
    param([Parameter(Mandatory)][string]$Root, [string]$Exclude = '')
    $dirs = [System.Collections.ArrayList]@()
    $files = [System.Collections.ArrayList]@()
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
        return [pscustomobject]@{ dirs = @(); files = @() }
    }
    $excludeNormal = if ($Exclude) {
        ConvertTo-WTStorageNormalPath $Exclude } else { '' }
    $stack = [System.Collections.ArrayList]@()
    [void]$stack.Add($Root)
    while ($stack.Count -gt 0) {
        $current = [string]$stack[$stack.Count - 1]
        $stack.RemoveAt($stack.Count - 1)
        $items = @(Get-ChildItem -LiteralPath $current -Force `
            -ErrorAction SilentlyContinue | Sort-Object Name)
        foreach ($item in $items) {
            $rel = $item.FullName.Substring($Root.Length).TrimStart('\')
            $isReparse = [bool]($item.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)
            if ($item.PSIsContainer -and -not $isReparse) {
                if ($excludeNormal -and
                        (ConvertTo-WTStorageNormalPath $item.FullName).
                            ToLowerInvariant() -eq
                            $excludeNormal.ToLowerInvariant()) {
                    continue
                }
                [void]$dirs.Add($rel)
                [void]$stack.Add($item.FullName)
            } else {
                [void]$files.Add([pscustomobject]@{
                    rel = $rel; path = $item.FullName
                    length = if ($item.PSIsContainer) { [long]0 }
                             else { [long]$item.Length }
                    modified = $item.LastWriteTime
                    is_reparse = $isReparse
                    is_container = [bool]$item.PSIsContainer
                })
            }
        }
    }
    return [pscustomobject]@{
        dirs = @($dirs | Sort-Object)
        files = @($files | Sort-Object rel)
    }
}

function Get-WTPhotoCalmRefusal {
    param([string]$Code, [string]$Raw)
    $copy = switch ($Code) {
        'no_source' { @('Choose the folder your photos are in.', 'Add the import folder path, then preview again.') }
        'drive_root' { @('That is a whole drive, and WinTune never reorganises a whole drive.', 'Pick the specific photo folder inside it instead.') }
        'source_missing' { @('WinTune could not find that photo folder.', 'Check the path for typos, or pick the folder again. Nothing was moved.') }
        'source_protected' { @('That is a game, app or Windows system folder.', 'Pick a personal photo folder instead.') }
        'destination_protected' { @('That destination is inside a game, app or Windows system folder, so WinTune will not put photos there.', 'Choose a personal destination instead.') }
        'cross_drive' { @('The destination is on a different drive, so this copies every byte and can take a long time.', 'Preview the plan and tick the understanding box before Apply unlocks (advanced: -AllowCrossDrive).') }
        'insufficient_space' { @('There is not enough free space on the destination drive, so WinTune will not start a copy it cannot finish.', 'Free up space there yourself, or choose another drive, then preview again.') }
        default { @('WinTune will not organise these photos.', 'Pick a personal photo folder and destination, then preview again.') }
    }
    return [pscustomobject]@{
        code = $Code; message = $Raw
        calm = $copy[0]; suggestion = $copy[1]
    }
}

function Get-WTPhotoPlan {
    <# Build the organise plan. Read-only: reads metadata, hashes
       same-size candidates, moves nothing. Destination may be the
       source itself / inside it (organise in place). #>
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Destination,
        [switch]$AllowCrossDrive,
        [switch]$FallbackModified,
        [string]$QuarantineRoot = ''
    )
    $refusals = [System.Collections.ArrayList]@()
    $refusalDetails = [System.Collections.ArrayList]@()
    $addRefusal = {
        param($Code, $Raw)
        [void]$refusals.Add($Raw)
        [void]$refusalDetails.Add(
            (Get-WTPhotoCalmRefusal -Code $Code -Raw $Raw))
    }
    $src = ConvertTo-WTStorageNormalPath $Source
    $dest = ConvertTo-WTStorageNormalPath $Destination
    foreach ($pair in @(@('Source', $src, 'source_protected'),
                        @('Destination', $dest,
                          'destination_protected'))) {
        $leaf = @($pair[1] -split '\\' | Where-Object { $_ })[-1]
        if (-not $leaf -or $leaf -match '^[A-Za-z]:$') {
            & $addRefusal 'drive_root' `
                "$($pair[0]) '$($pair[1])' is a drive root or empty."
        } elseif ((Test-WTPathInSystemOrAppFolder `
                    "$($pair[1])\wintune-leaf-check") -or
                (Test-WTProtectedUserPath $pair[1])) {
            & $addRefusal $pair[2] `
                "$($pair[0]) is (or is inside) a system/app/game folder, AppData/.ssh, the profile root, or a known-folder root: $($pair[1])"
        }
    }
    if (-not (Test-Path -LiteralPath $src -PathType Container)) {
        & $addRefusal 'source_missing' `
            "Source folder does not exist (or is not a folder): $src"
    }
    if ((Test-Path -LiteralPath $dest) -and
            -not (Test-Path -LiteralPath $dest -PathType Container)) {
        & $addRefusal 'destination_protected' `
            "Destination exists and is not a folder: $dest"
    }
    $destDrive = Get-WTDriveLetter $dest
    $crossDrive = [bool]($destDrive -and
        (Get-WTDriveLetter $src) -ne $destDrive)
    $warnings = @(
        'Dates come from inside each file (EXIF DateTimeOriginal / video creation_time), never the modified date -- unless you tick the labelled fallback for files with no date.',
        'Nothing is converted or re-encoded; HEIC stays HEIC, byte for byte.',
        'Exact duplicates are kept aside in WinTune-Quarantine (a move, never a delete); same-name different files are kept both, renamed ''name (2)''.'
    )
    if ($crossDrive -and -not $AllowCrossDrive) {
        & $addRefusal 'cross_drive' ('Cross-drive organise ' +
            "refused by default: $src -> $dest copies every byte. " +
            'Allow it explicitly only if intended.')
    }
    if ($crossDrive -and $AllowCrossDrive) {
        $warnings += ('CROSS-DRIVE: files are copied byte for ' +
            'byte, then the originals removed by Windows. Needs ' +
            'free space on the destination drive; interruptions ' +
            'leave partial copies (journalled, never auto-deleted).')
    }
    $emptySummary = [pscustomobject]@{
        count = 0; move_count = 0; move_bytes = [long]0
        total_bytes = [long]0; total_mb = 0; renamed_count = 0
        duplicate_count = 0; duplicate_bytes = [long]0
        skipped_count = 0; missing_date_count = 0
        fallback_count = 0; already_count = 0; years = @()
        destination = $dest; cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        destination_free_bytes = $null; preview = @(); more = 0
    }
    if ($refusals.Count -gt 0) {
        return [pscustomobject]@{
            ok = $false; source = $src; destination = $dest
            destination_exists = (Test-Path -LiteralPath $dest `
                -PathType Container)
            cross_drive = $crossDrive
            requires_acknowledgement = $crossDrive
            fallback_modified = [bool]$FallbackModified
            refusals = @($refusals)
            refusal_details = @($refusalDetails)
            warnings = $warnings; entries = @()
            summary = $emptySummary
        }
    }

    $destInsideSrc = Test-WTPathUnderRoot $dest $src
    $srcInsideDest = Test-WTPathUnderRoot $src $dest
    $destWalk = Get-WTPhotoWalk -Root $dest
    $taken = @{}
    foreach ($rel in @($destWalk.dirs)) {
        $taken[$rel.ToLowerInvariant()] = $true
    }
    $sizeGroups = @{}
    $addToGroup = {
        param($Item)
        $key = [string]$Item.size
        if (-not $sizeGroups.ContainsKey($key)) {
            $sizeGroups[$key] = [System.Collections.ArrayList]@()
        }
        [void]$sizeGroups[$key].Add($Item)
    }
    foreach ($file in @($destWalk.files)) {
        $taken[$file.rel.ToLowerInvariant()] = $true
        if ($file.is_container -or $file.is_reparse) { continue }
        if ($srcInsideDest -and
                (Test-WTPathUnderRoot $file.path $src)) { continue }
        & $addToGroup ([pscustomobject]@{
            path = $file.path; size = [long]$file.length
            hash = $null; origin = 'destination' })
    }

    $srcWalk = Get-WTPhotoWalk -Root $src `
        -Exclude $(if ($destInsideSrc) { $dest } else { '' })
    $photoExts = @('.heic', '.heif', '.jpg', '.jpeg')
    $videoExts = @('.mov', '.mp4', '.m4v')
    $sidecarExts = @('.aae', '.xmp')
    $items = [System.Collections.ArrayList]@()
    foreach ($file in @($srcWalk.files)) {
        $name = (Split-Path $file.rel -Leaf).ToLowerInvariant()
        $ext = [IO.Path]::GetExtension($name)
        $skip = $null
        if ($file.is_reparse) {
            $skip = 'link/junction -- left where it is'
        } elseif ($name -in @('desktop.ini', 'thumbs.db',
                '.ds_store')) {
            $skip = 'system file -- left where it is'
        } elseif ($ext -in @('.lnk', '.url')) {
            $skip = 'shortcut -- left where it is'
        } elseif ($ext -in ($photoExts + $videoExts + $sidecarExts)) {
            $skip = Get-WTPreflightSkip $file.path
        }
        $item = [pscustomobject]@{
            from = $file.path; rel = $file.rel
            size = [long]$file.length; hash = $null; skip = $skip
            origin = 'source'; ext = $ext
            modified = $file.modified
            date = $null; date_source = $null
        }
        [void]$items.Add($item)
        if (-not $skip -and
                $ext -in ($photoExts + $videoExts + $sidecarExts)) {
            & $addToGroup $item
        }
    }
    # Dates, then Live Photo / sidecar pairing.
    $byStem = @{}
    foreach ($item in @($items)) {
        if ($item.skip) { continue }
        if ($item.ext -in ($photoExts + $videoExts)) {
            $found = Get-WTPhotoDate $item.from
            if ($found) {
                $item.date = $found.date
                $item.date_source = $found.source
            }
            $key = ([IO.Path]::Combine(
                (Split-Path $item.from -Parent),
                [IO.Path]::GetFileNameWithoutExtension(
                    $item.from))).ToLowerInvariant()
            if (-not $byStem.ContainsKey($key)) {
                $byStem[$key] = [System.Collections.ArrayList]@()
            }
            [void]$byStem[$key].Add($item)
        }
    }
    foreach ($key in @($byStem.Keys)) {
        $group = @($byStem[$key])
        $anchor = @($group | Where-Object {
            $_.ext -in $photoExts -and $_.date })[0]
        if ($anchor -and $group.Count -gt 1) {
            foreach ($item in $group) {
                if ($item -ne $anchor) {
                    $item.date = $anchor.date
                    $item.date_source = 'live-photo-pair'
                }
            }
        }
    }
    foreach ($item in @($items)) {
        if ($item.skip -or $item.ext -notin $sidecarExts) { continue }
        $key = ([IO.Path]::Combine(
            (Split-Path $item.from -Parent),
            [IO.Path]::GetFileNameWithoutExtension(
                $item.from))).ToLowerInvariant()
        if ($byStem.ContainsKey($key)) {
            $partner = @($byStem[$key] |
                Where-Object { $_.date })[0]
            if ($partner) {
                $item.date = $partner.date
                $item.date_source = 'sidecar-pair'
            }
        }
    }
    if ($FallbackModified) {
        foreach ($item in @($items)) {
            if (-not $item.skip -and -not $item.date -and
                    $item.ext -in ($photoExts + $videoExts +
                                   $sidecarExts)) {
                $item.date = $item.modified
                $item.date_source = 'modified-fallback'
            }
        }
    }
    foreach ($key in @($sizeGroups.Keys)) {
        $group = @($sizeGroups[$key])
        if ($group.Count -lt 2) { continue }
        foreach ($item in $group) {
            $path = if ($item.origin -eq 'destination') {
                $item.path } else { $item.from }
            try {
                $item.hash = (Get-FileHash -LiteralPath $path `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
            } catch { $item.hash = $null }
        }
    }
    $canonical = @{}
    foreach ($key in @($sizeGroups.Keys)) {
        foreach ($item in @($sizeGroups[$key])) {
            if ($item.origin -eq 'destination' -and $item.hash -and
                    -not $canonical.ContainsKey($item.hash)) {
                $canonical[$item.hash] = $item.path
            }
        }
    }
    $qRoot = if ($QuarantineRoot) {
        ConvertTo-WTStorageNormalPath $QuarantineRoot
    } else {
        Join-Path (Split-Path $dest -Parent) 'WinTune-Quarantine'
    }
    $qWalk = Get-WTPhotoWalk -Root $qRoot
    $asideTaken = @{}
    foreach ($rel in @($qWalk.dirs)) {
        $asideTaken[$rel.ToLowerInvariant()] = $true
    }
    foreach ($file in @($qWalk.files)) {
        $asideTaken[$file.rel.ToLowerInvariant()] = $true
    }

    $entries = [System.Collections.ArrayList]@()
    foreach ($item in @($items)) {
        $makeEntry = {
            param($Action, $To, $ToRel, $Renamed, $Reason, $Kept)
            [pscustomobject][ordered]@{
                action = $Action
                from = $item.from; to = $To; rel = $item.rel
                to_rel = $ToRel; size = [long]$item.size
                sha256 = $item.hash; renamed = [bool]$Renamed
                date_taken = if ($item.date) {
                    $item.date.ToString('yyyy-MM-dd HH:mm:ss')
                } else { $null }
                date_source = $item.date_source
                reason = $Reason; kept = $Kept
                quarantine_root = if ($Action -eq 'duplicate') {
                    $qRoot } else { $null }
                status = 'planned'
            }
        }
        if ($item.skip) {
            [void]$entries.Add((& $makeEntry 'skip' $null $null `
                $false $item.skip $null))
            continue
        }
        if ($item.ext -notin ($photoExts + $videoExts + $sidecarExts)) {
            [void]$entries.Add((& $makeEntry 'skip' $null $null `
                $false 'not a photo/video -- left where it is' $null))
            continue
        }
        if (-not $item.date) {
            [void]$entries.Add((& $makeEntry 'skip' $null $null `
                $false 'no date inside the file (no EXIF/creation_time) -- skipped, never guessed; tick the labelled modified-date fallback to include it' $null))
            continue
        }
        $groupCount = if ($sizeGroups.ContainsKey(
                [string]$item.size)) {
            @($sizeGroups[[string]$item.size]).Count } else { 1 }
        if (-not $item.hash -and $groupCount -gt 1) {
            [void]$entries.Add((& $makeEntry 'skip' $null $null `
                $false 'could not be hashed to prove it is not a duplicate -- skipped' $null))
            continue
        }
        $stem = [IO.Path]::GetFileNameWithoutExtension($item.from)
        if ($stem -match '^\d{4}-\d{2}-\d{2}_\d{6}_(.+)$') {
            $stem = $Matches[1]
        }
        $targetName = '{0}_{1}{2}' -f `
            $item.date.ToString('yyyy-MM-dd_HHmmss'), $stem, $item.ext
        $targetRel = '{0}\{1}\{2}' -f $item.date.ToString('yyyy'),
            $item.date.ToString('MM'), $targetName
        $target = Join-Path $dest $targetRel
        if ($target.ToLowerInvariant() -eq
                $item.from.ToLowerInvariant()) {
            [void]$entries.Add((& $makeEntry 'already' $null `
                $targetRel $false `
                'already organised (right folder, right name)' $null))
            if ($item.hash -and
                    -not $canonical.ContainsKey($item.hash)) {
                $canonical[$item.hash] = $item.from
            }
            continue
        }
        if ($item.hash -and $canonical.ContainsKey($item.hash)) {
            $asideRel = "photos\$targetRel"
            $guard = 0
            while (($asideTaken.ContainsKey(
                        $asideRel.ToLowerInvariant()) -or
                    (Test-Path -LiteralPath `
                        (Join-Path $qRoot $asideRel))) -and
                    $guard -lt 10000) {
                $asideTaken[$asideRel.ToLowerInvariant()] = $true
                $parent = Split-Path $asideRel -Parent
                $leaf = Split-Path $asideRel -Leaf
                $leafStem = [IO.Path]::GetFileNameWithoutExtension($leaf)
                $leafExt = [IO.Path]::GetExtension($leaf)
                $n = 2
                if ($leafStem -match '^(.*) \((\d+)\)$') {
                    $leafStem = $Matches[1]
                    $n = [int]$Matches[2] + 1
                }
                $asideRel = "$parent\$leafStem ($n)$leafExt"
                $guard++
            }
            $asideTaken[$asideRel.ToLowerInvariant()] = $true
            [void]$entries.Add((& $makeEntry 'duplicate' `
                (Join-Path $qRoot $asideRel) $asideRel $false `
                'exact duplicate (same size + SHA256) of a file already kept; kept aside in quarantine, never deleted' `
                $canonical[$item.hash]))
            continue
        }
        $renamed = $false
        $guard = 0
        while (($taken.ContainsKey($targetRel.ToLowerInvariant()) -or
                (Test-Path -LiteralPath $target)) -and
                $guard -lt 10000) {
            $taken[$targetRel.ToLowerInvariant()] = $true
            $parent = Split-Path $targetRel -Parent
            $leaf = Split-Path $targetRel -Leaf
            $leafStem = [IO.Path]::GetFileNameWithoutExtension($leaf)
            $leafExt = [IO.Path]::GetExtension($leaf)
            $n = 2
            if ($leafStem -match '^(.*) \((\d+)\)$') {
                $leafStem = $Matches[1]
                $n = [int]$Matches[2] + 1
            }
            $targetRel = "$parent\$leafStem ($n)$leafExt"
            $target = Join-Path $dest $targetRel
            $renamed = $true
            $guard++
        }
        $taken[$targetRel.ToLowerInvariant()] = $true
        $reason = if ($renamed) {
            'same name, different file -- kept both, renamed'
        } else { $null }
        [void]$entries.Add((& $makeEntry 'move' $target `
            $targetRel $renamed $reason $null))
        if ($item.hash -and -not $canonical.ContainsKey($item.hash)) {
            $canonical[$item.hash] = $target
        }
    }

    $moves = @($entries | Where-Object { $_.action -eq 'move' })
    $dups = @($entries | Where-Object { $_.action -eq 'duplicate' })
    $skips = @($entries | Where-Object { $_.action -eq 'skip' })
    $already = @($entries | Where-Object { $_.action -eq 'already' })
    $moveBytes = [long](($moves | Measure-Object size -Sum).Sum)
    $destFree = if ($crossDrive) {
        Get-WTDestinationFreeBytes $dest } else { $null }
    if ($crossDrive -and $null -ne $destFree -and
            $destFree -lt $moveBytes) {
        & $addRefusal 'insufficient_space' ('Not enough free ' +
            "space on the destination drive: $moveBytes bytes " +
            "to copy, $destFree bytes free.")
    }
    $years = @($moves + $dups | Where-Object { $_.date_taken } |
        ForEach-Object { $_.date_taken.Substring(0, 4) } |
        Select-Object -Unique | Sort-Object)
    $summary = [pscustomobject]@{
        count = $moves.Count; move_count = $moves.Count
        move_bytes = $moveBytes; total_bytes = $moveBytes
        total_mb = [math]::Round($moveBytes / 1MB, 1)
        renamed_count = @($moves |
            Where-Object { $_.renamed }).Count
        duplicate_count = $dups.Count
        duplicate_bytes = [long](($dups |
            Measure-Object size -Sum).Sum)
        skipped_count = $skips.Count
        missing_date_count = @($skips | Where-Object {
            $_.reason -like 'no date inside*' }).Count
        fallback_count = @($moves + $dups | Where-Object {
            $_.date_source -eq 'modified-fallback' }).Count
        already_count = $already.Count
        years = $years
        destination = $dest; cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        destination_free_bytes = $destFree
        destination_free_gb = if ($null -ne $destFree) {
            [math]::Round($destFree / 1GB, 2) } else { $null }
        total_gb = [math]::Round($moveBytes / 1GB, 2)
        preview = @($moves | Select-Object -First 10 |
            ForEach-Object {
                @{ from = [string]$_.from; to = [string]$_.to } })
        more = [math]::Max(0, $moves.Count - 10)
    }
    return [pscustomobject]@{
        ok = ($refusals.Count -eq 0)
        source = $src; destination = $dest
        destination_exists = (Test-Path -LiteralPath $dest `
            -PathType Container)
        cross_drive = $crossDrive
        requires_acknowledgement = $crossDrive
        fallback_modified = [bool]$FallbackModified
        refusals = @($refusals)
        refusal_details = @($refusalDetails)
        warnings = $warnings
        entries = @($entries)
        quarantine_root = $qRoot
        summary = $summary
    }
}

function Write-WTPhotoJournal {
    param([Parameter(Mandatory)]$Journal,
          [Parameter(Mandatory)][string]$Path)
    Write-WTAtomicJson -Object $Journal -Path $Path -Depth 8 | Out-Null
}

function Invoke-WTPhotoPlan {
    <# Apply a photo plan journal-first, or dry-run it. Apply
       re-validates every entry before the journal and any move. #>
    param(
        [Parameter(Mandatory)]$Plan,
        [switch]$Apply,
        [string]$JournalDir = (Join-Path `
            (Split-Path $PSScriptRoot -Parent) 'backups\photos')
    )
    if (-not $Plan.ok) {
        throw ('Photo organise refused: ' +
            (@($Plan.refusals) -join ' ') + ' Nothing moved.')
    }
    $entries = @($Plan.entries)
    $moves = @($entries | Where-Object { $_.action -eq 'move' })
    $dups = @($entries | Where-Object { $_.action -eq 'duplicate' })
    $skips = @($entries | Where-Object { $_.action -eq 'skip' })
    $already = @($entries | Where-Object { $_.action -eq 'already' })
    Write-Host ("Photos: {0} -> {1} (YYYY\MM by date taken)" -f `
        $Plan.source, $Plan.destination)
    Write-Host (("  move {0} file(s); {1} renamed to keep both; " +
        "{2} exact duplicate(s) kept aside in quarantine; " +
        "{3} already organised; {4} skipped (stay where they " +
        "are).") -f $moves.Count,
        @($moves | Where-Object { $_.renamed }).Count,
        $dups.Count, $already.Count, $skips.Count)
    $fallback = @($moves + $dups | Where-Object {
        $_.date_source -eq 'modified-fallback' }).Count
    if ($fallback) {
        Write-Host ("  NOTE: {0} file(s) use the labelled " +
            "modified-date fallback (you opted in)." -f $fallback) `
            -ForegroundColor Yellow
    }
    foreach ($entry in @($entries | Select-Object -First 20)) {
        if ($entry.action -in @('skip', 'already')) {
            Write-Host "  $($entry.action): $($entry.from) ($($entry.reason))"
        } else {
            Write-Host "  $($entry.action): $($entry.from) -> $($entry.to)  [$($entry.date_source)]"
        }
    }
    if ($entries.Count -gt 20) {
        Write-Host "  ... and $($entries.Count - 20) more"
    }
    if (-not $Apply) {
        Write-Host '[dry-run] Nothing moved. Re-run with -Apply to journal + organise (undoable).'
        return [pscustomobject]@{
            dry_run = $true; plan = $Plan; journal_path = $null
            count = $moves.Count
        }
    }
    foreach ($entry in @($entries |
            Where-Object { $_.action -in @('move', 'duplicate') })) {
        if (-not (Test-WTPathUnderRoot ([string]$entry.from) `
                ([string]$Plan.source))) {
            throw "Photo plan entry is outside the source folder: $($entry.from) -- nothing moved."
        }
        $toOk = (Test-WTPathUnderRoot ([string]$entry.to) `
                ([string]$Plan.destination)) -or
            ($entry.quarantine_root -and
             (Test-WTPathUnderRoot ([string]$entry.to) `
                ([string]$entry.quarantine_root)))
        if (-not $toOk) {
            throw "Photo plan target is outside the destination/quarantine: $($entry.to) -- nothing moved."
        }
        if (-not (Test-Path -LiteralPath $entry.from -PathType Leaf)) {
            throw "Photo vanished since preview: $($entry.from) -- nothing moved. Preview again."
        }
        if (Test-Path -LiteralPath $entry.to) {
            throw "Photo target appeared since preview: $($entry.to) -- WinTune never overwrites, nothing moved. Preview again."
        }
        $skip = Get-WTPreflightSkip ([string]$entry.from)
        if ($skip) {
            throw "Photo organise stopped before moving anything: $($entry.from) -- $skip. Preview again."
        }
    }
    if ($Plan.cross_drive) {
        $free = Get-WTDestinationFreeBytes ([string]$Plan.destination)
        $needed = [long](($moves | Measure-Object size -Sum).Sum)
        if ($null -ne $free -and $free -lt $needed) {
            throw ('Not enough free space on the destination ' +
                "drive: $needed bytes to copy, $free bytes free. " +
                'Nothing was moved.')
        }
    }
    if (-not (Test-Path -LiteralPath $JournalDir)) {
        New-Item -ItemType Directory -Path $JournalDir -Force |
            Out-Null
    }
    $journalPath = Get-WTUniqueJournalPath -Directory $JournalDir `
        -Prefix 'photos'
    $journalEntries = @($entries | ForEach-Object {
        [pscustomobject][ordered]@{
            action = [string]$_.action
            from = [string]$_.from; to = $_.to
            rel = [string]$_.rel; to_rel = $_.to_rel
            size = [long]$_.size; sha256 = $_.sha256
            renamed = [bool]$_.renamed
            date_taken = $_.date_taken
            date_source = $_.date_source
            reason = $_.reason
            quarantine_root = $_.quarantine_root
            status = if ($_.action -in @('skip', 'already')) {
                [string]$_.action } else { 'planned' }
        }
    })
    $createdDestDirs = [System.Collections.ArrayList]@()
    foreach ($entry in @($journalEntries |
            Where-Object { $_.action -in @('move', 'duplicate') })) {
        $cursor = Split-Path ([string]$entry.to) -Parent
        $stopAt = if ($entry.action -eq 'duplicate' -and
                $entry.quarantine_root) {
            [string]$entry.quarantine_root
        } else { [string]$Plan.destination }
        while ($cursor -and
                ((Test-WTPathUnderRoot $cursor $stopAt) -or
                 $cursor.ToLowerInvariant() -eq
                    $stopAt.ToLowerInvariant())) {
            if (-not (Test-Path -LiteralPath $cursor) -and
                    $createdDestDirs -notcontains $cursor) {
                [void]$createdDestDirs.Add($cursor)
            }
            if ($cursor.ToLowerInvariant() -eq
                    $stopAt.ToLowerInvariant()) { break }
            $cursor = Split-Path $cursor -Parent
        }
    }
    $journal = [pscustomobject][ordered]@{
        kind = 'photo-organise'; status = 'applying'
        time = (Get-Date).ToString('o')
        source = [string]$Plan.source
        destination = [string]$Plan.destination
        destination_existed = [bool]$Plan.destination_exists
        cross_drive = [bool]$Plan.cross_drive
        same_drive = -not [bool]$Plan.cross_drive
        fallback_modified = [bool]$Plan.fallback_modified
        total_bytes = [long](($moves |
            Measure-Object size -Sum).Sum)
        entries = $journalEntries
        created_destination_directories = @($createdDestDirs)
    }
    Write-WTPhotoJournal -Journal $journal -Path $journalPath
    $done = 0
    $progressTotal = @($journal.entries |
        Where-Object { $_.action -in @('move', 'duplicate') }).Count
    Start-WTSleepGuard
    try {
        Write-WTProgress -Done 0 -Total $progressTotal `
            -Stage 'Applying journal-first'
        foreach ($entry in @($journal.entries |
                Where-Object { $_.action -in @('move', 'duplicate') })) {
            Write-WTProgress -Done $done -Total $progressTotal `
                -Current ([string]$entry.from) -Stage 'Moving files'
            $parent = Split-Path ([string]$entry.to) -Parent
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force |
                    Out-Null
            }
            $srcItem = Get-Item -LiteralPath $entry.from -Force `
                -ErrorAction Stop
            if ($srcItem.PSIsContainer -or
                    ($srcItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Photo source is no longer a plain file: $($entry.from) -- stopped, journal kept."
            }
            if ([long]$srcItem.Length -ne [long]$entry.size) {
                throw "Photo changed size since preview: $($entry.from) -- stopped, journal kept. Preview again."
            }
            $parentItem = Get-Item -LiteralPath $parent -Force `
                -ErrorAction Stop
            if (-not $parentItem.PSIsContainer -or
                    ($parentItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Photo destination parent is not a plain folder: $parent -- stopped, journal kept."
            }
            if (Test-Path -LiteralPath $entry.to) {
                throw "Photo target appeared since preview: $($entry.to) -- WinTune never overwrites. Stopped, journal kept."
            }
            Move-Item -LiteralPath $entry.from `
                -Destination $entry.to -ErrorAction Stop
            $landed = Get-Item -LiteralPath $entry.to `
                -ErrorAction Stop
            if ([long]$landed.Length -ne [long]$entry.size) {
                throw "Photo verification failed (size): $($entry.to)"
            }
            if ($entry.sha256) {
                $hash = (Get-FileHash -LiteralPath $entry.to `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
                if ($hash -ne $entry.sha256) {
                    throw "Photo verification failed (hash): $($entry.to)"
                }
            }
            $entry.status = 'applied'
            $done++
            Write-WTProgress -Done $done -Total $progressTotal `
                -Current ([string]$entry.from) -Stage 'Moving files'
            if ($done % 25 -eq 0) {
                Write-WTPhotoJournal -Journal $journal `
                    -Path $journalPath
            }
        }
    } catch {
        $journal.status = 'partial-failed'
        $journal | Add-Member -NotePropertyName error `
            -NotePropertyValue $_.Exception.Message -Force
        Write-WTPhotoJournal -Journal $journal -Path $journalPath
        Write-Host ("FAILED part-way: {0}" -f $_.Exception.Message) `
            -ForegroundColor Red
        Write-Host "Journal: $journalPath"
        Write-Host 'Files that landed are recorded in the journal; Undo puts them back. Nothing was auto-deleted.'
        throw
    } finally { Stop-WTSleepGuard }
    $journal.status = 'applied'
    Write-WTPhotoJournal -Journal $journal -Path $journalPath
    Write-Host (("Organised and verified: {0} file(s) renamed/" +
        "filed by date taken, {1} duplicate(s) kept aside, " +
        "{2} already organised, {3} skipped.") -f $moves.Count,
        $dups.Count, $already.Count, $skips.Count) `
        -ForegroundColor Green
    Write-Host "Journal: $journalPath"
    Write-Host 'Undo everything with:'
    Write-Host "  Undo-WTPhotoOrganise -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    return [pscustomobject]@{
        dry_run = $false; plan = $Plan
        journal_path = $journalPath; count = $moves.Count
        duplicate_count = $dups.Count
        skipped_count = $skips.Count
        already_count = $already.Count
    }
}

function Organise-WTPhotos {
    <# Organise photos/videos by date taken into YYYY\MM.
       Dry-run by default; -Apply journals first, moves, verifies.
       Undo with Undo-WTPhotoOrganise -JournalPath '<printed>'. #>
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Destination,
        [switch]$Apply,
        [switch]$AllowCrossDrive,
        [switch]$FallbackModified,
        [string]$QuarantineRoot = '',
        [string]$JournalDir = (Join-Path `
            (Split-Path $PSScriptRoot -Parent) 'backups\photos')
    )
    $plan = Get-WTPhotoPlan -Source $Source `
        -Destination $Destination `
        -AllowCrossDrive:$AllowCrossDrive `
        -FallbackModified:$FallbackModified `
        -QuarantineRoot $QuarantineRoot
    foreach ($warning in @($plan.warnings)) {
        Write-Host "  note: $warning" -ForegroundColor Yellow
    }
    if (-not $plan.ok) {
        foreach ($refusal in @($plan.refusals)) {
            Write-Host "  REFUSED: $refusal" -ForegroundColor Red
        }
        throw ('Photo organise refused: ' +
            (@($plan.refusals) -join ' ') + ' Nothing moved.')
    }
    return Invoke-WTPhotoPlan -Plan $plan -Apply:$Apply `
        -JournalDir $JournalDir
}

function Undo-WTPhotoOrganise {
    <# Restore original names/locations from a photo journal.
       Validates first (undo never overwrites), moves back in
       reverse, verifies, removes only WinTune-created empty
       destination/quarantine folders. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath)) {
        throw (Get-WTUndoRecoveryMessage -JournalPath $JournalPath)
    }
    $journal = Get-Content -LiteralPath $JournalPath -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    if ($journal.kind -ne 'photo-organise') {
        throw "Not a photo-organise journal: $JournalPath"
    }
    if ($journal.status -eq 'undone') {
        throw 'This photo organise was already undone. Nothing moved.'
    }
    $movable = @($journal.entries |
        Where-Object { $_.action -in @('move', 'duplicate') })
    foreach ($entry in $movable) {
        $atTo = Test-Path -LiteralPath $entry.to -PathType Leaf
        $atFrom = Test-Path -LiteralPath $entry.from -PathType Leaf
        if ($atTo -and $atFrom) {
            throw ("Cannot undo: both '$($entry.from)' and " +
                "'$($entry.to)' exist and undo never overwrites. " +
                'Move one aside yourself, then re-run undo. ' +
                "Journal left as-is at $JournalPath.")
        }
        if (-not $atTo -and -not $atFrom) {
            throw (Get-WTUndoRecoveryMessage `
                -JournalPath $JournalPath -Target $entry.to)
        }
    }
    if ($journal.cross_drive) {
        Write-Host ('Undo is also a cross-drive copy: it can ' +
            'take a long time.')
    }
    Start-WTSleepGuard
    $restored = 0
    try {
        $reversed = @($movable)
        [array]::Reverse($reversed)
        Write-WTProgress -Done 0 -Total @($movable).Count `
            -Stage 'Undoing from the journal'
        foreach ($entry in $reversed) {
            Write-WTProgress -Done $restored `
                -Total @($movable).Count `
                -Current ([string]$entry.to) `
                -Stage 'Moving files back'
            if (Test-Path -LiteralPath $entry.from -PathType Leaf) {
                $entry.status = 'undone'
                continue
            }
            $parent = Split-Path ([string]$entry.from) -Parent
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force |
                    Out-Null
            }
            Move-Item -LiteralPath $entry.to `
                -Destination $entry.from -ErrorAction Stop
            $landed = Get-Item -LiteralPath $entry.from `
                -ErrorAction Stop
            if ([long]$landed.Length -ne [long]$entry.size) {
                throw "Undo verification failed (size): $($entry.from)"
            }
            if ($entry.sha256) {
                $hash = (Get-FileHash -LiteralPath $entry.from `
                    -Algorithm SHA256 -ErrorAction Stop).Hash
                if ($hash -ne $entry.sha256) {
                    throw "Undo verification failed (hash): $($entry.from)"
                }
            }
            $entry.status = 'undone'
            $restored++
            Write-WTProgress -Done $restored `
                -Total @($movable).Count `
                -Current ([string]$entry.to) `
                -Stage 'Moving files back'
            if ($restored % 25 -eq 0) {
                Write-WTPhotoJournal -Journal $journal `
                    -Path $JournalPath
            }
        }
    } finally { Stop-WTSleepGuard }
    $cleanup = @()
    if ($journal.PSObject.Properties[
            'created_destination_directories']) {
        $cleanup = @($journal.created_destination_directories |
            ForEach-Object { [string]$_ })
    }
    foreach ($dir in @($cleanup | Select-Object -Unique |
            Sort-Object { $_.Length } -Descending)) {
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
            continue
        }
        $dirItem = Get-Item -LiteralPath $dir -Force `
            -ErrorAction SilentlyContinue
        if (-not $dirItem -or ($dirItem.Attributes -band
                [System.IO.FileAttributes]::ReparsePoint)) {
            continue
        }
        if (@(Get-ChildItem -LiteralPath $dir -Force `
                -ErrorAction SilentlyContinue).Count -eq 0) {
            Remove-Item -LiteralPath $dir -Force `
                -ErrorAction SilentlyContinue
        }
    }
    $journal.status = 'undone'
    Write-WTPhotoJournal -Journal $journal -Path $JournalPath
    Write-Host (("Undone: {0} file(s) back with their original " +
        'names and locations.') -f $restored) -ForegroundColor Green
    return [pscustomobject]@{
        undone = $true; restored = $restored
        journal_path = $JournalPath
    }
}
