# WinTune: storage scan + organisation (quarantine, never delete).
# PS 5.1 + PS 7 compatible.
#
# Philosophy, same as the rest of WinTune: measure first, dry-run by
# default, journal-first, verified undo. The scan is READ-ONLY. The only
# mutation surface in this module is moving files the user explicitly
# planned (old installers into quarantine, large files into a tidy
# tree) -- files are moved, never deleted automatically, and every
# applied plan can be undone from its journal. Temp/browser caches and
# the Recycle Bin are measured and reported only: clearing them is the
# user's call in Windows Settings / Disk Cleanup, not ours. Nothing
# here touches Defender, the firewall, Windows Update, or services.
#
# Standalone: auto-load dependencies when they are not already loaded
# (inside the original WinTune, its own helpers win). See lib/Common.ps1.
if (-not (Get-Command Get-WTMedian -ErrorAction SilentlyContinue) -or
        -not (Get-Command Write-WTAtomicJson -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

if (-not (Get-Command Get-WTPreflightSkip -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Hardening.ps1')
}

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/MemoryStorage.Tests.ps1)
# ---------------------------------------------------------------------------

function ConvertTo-WTStorageNormalPath {
    <# .SYNOPSIS Normalise a Windows path string for comparison:
       forward slashes to backslashes, duplicate separators
       collapsed, '.' segments dropped and '..' segments resolved
       lexically (never above the drive root), trailing separator
       trimmed. Pure string work (no filesystem access), so
       'C:\Users\x\Documents\..\..\Windows' canonicalises to
       'C:\Windows' and cannot sneak past protected-path checks
       that compare prefixes. #>
    param([string]$Path)
    if (-not $Path) { return '' }
    $normal = $Path.Trim() -replace '/', '\'
    $isUnc = $normal.StartsWith('\\')
    $normal = $normal -replace '\\{2,}', '\'
    $prefix = ''
    $rest = $normal
    if ($normal -match '^([A-Za-z]:)(\\.*)?$') {
        $prefix = $Matches[1] + '\'
        $rest = if ($Matches[2]) { $Matches[2].TrimStart('\') } else { '' }
    } elseif ($isUnc) {
        $prefix = '\\'
        $rest = $normal.TrimStart('\')
    } elseif ($normal.StartsWith('\')) {
        $prefix = '\'
        $rest = $normal.TrimStart('\')
    }
    $parts = New-Object System.Collections.ArrayList
    foreach ($segment in @($rest -split '\\')) {
        if (-not $segment -or $segment -eq '.') { continue }
        if ($segment -eq '..') {
            if ($parts.Count -gt 0 -and
                    $parts[$parts.Count - 1] -ne '..') {
                $parts.RemoveAt($parts.Count - 1)
            } elseif (-not $prefix) {
                # Relative path: keep leading .. (callers refuse it).
                [void]$parts.Add('..')
            }
            continue
        }
        [void]$parts.Add($segment)
    }
    $joined = ($parts -join '\')
    if ($prefix) {
        if ($joined) { return ($prefix + $joined) }
        if ($prefix -eq '\\') { return '\\' }
        return $prefix
    }
    return $joined
}

function Get-WTKnownFolderRoots {
    <# .SYNOPSIS Known-folder roots (Documents/Desktop/Downloads/
       Pictures/Music/Videos), including redirected (OneDrive)
       locations when Windows reports them. The ROOT itself is
       protected from whole-folder moves; personal subfolders
       inside it are not. #>
    param([string]$UserProfileRoot = $env:USERPROFILE)
    $roots = @()
    foreach ($special in @('MyDocuments', 'Desktop', 'MyPictures',
                           'MyMusic', 'MyVideos')) {
        try {
            $path = [Environment]::GetFolderPath($special)
            if ($path) { $roots += $path }
        } catch { }
    }
    foreach ($base in @($UserProfileRoot, $env:OneDrive,
                        $env:OneDriveConsumer, $env:OneDriveCommercial)) {
        if (-not $base) { continue }
        foreach ($name in @('Documents', 'Desktop', 'Downloads',
                            'Pictures', 'Music', 'Videos')) {
            $roots += (Join-Path $base $name)
        }
    }
    @($roots | ForEach-Object {
        ConvertTo-WTStorageNormalPath $_ } | Select-Object -Unique)
}

function Test-WTProtectedUserPath {
    <# .SYNOPSIS $true for locations a file/folder move must never
       touch as source or destination: the profile root itself, a
       known-folder root itself, and anything at/under AppData or
       .ssh (app state and keys -- moving them breaks apps and can
       strand credentials). Subfolders of known folders and of the
       profile stay allowed: organising Documents\archive is the
       point of the tool. Canonicalised first, so '..' cannot
       disguise a protected path. #>
    param(
        [string]$Path,
        [string]$UserProfileRoot = $env:USERPROFILE
    )
    if (-not $Path) { return $true }
    $normal = ConvertTo-WTStorageNormalPath $Path
    $lower = $normal.ToLowerInvariant()
    if ($UserProfileRoot) {
        $profile = (ConvertTo-WTStorageNormalPath `
            $UserProfileRoot).ToLowerInvariant()
        if ($lower -eq $profile) { return $true }
        foreach ($protected in @('appdata', '.ssh')) {
            $root = "$profile\$protected"
            if ($lower -eq $root -or
                    $lower.StartsWith($root + '\')) { return $true }
        }
    }
    foreach ($envRoot in @($env:APPDATA, $env:LOCALAPPDATA)) {
        if (-not $envRoot) { continue }
        $rootLower = (ConvertTo-WTStorageNormalPath `
            $envRoot).ToLowerInvariant()
        if ($lower -eq $rootLower -or
                $lower.StartsWith($rootLower + '\')) { return $true }
    }
    # Same shape on any drive / for another account's profile.
    if ($lower -match '^[a-z]:\\users\\[^\\]+\\(appdata|\.ssh)(\\|$)') {
        return $true
    }
    if ($lower -match '^[a-z]:\\users\\[^\\]+$') { return $true }
    if ($lower -match '^[a-z]:\\users\\[^\\]+\\(onedrive[^\\]*\\)?(documents|desktop|downloads|pictures|music|videos)$') {
        return $true
    }
    foreach ($known in (Get-WTKnownFolderRoots `
            -UserProfileRoot $UserProfileRoot)) {
        if ($lower -eq $known.ToLowerInvariant()) { return $true }
    }
    return $false
}

function Test-WTPathUnderRoot {
    <# .SYNOPSIS $true when Path is strictly under Root (not Root itself).
       Prefix-trick safe: C:\Users\user2 is not under C:\Users\user. #>
    param([string]$Path, [string]$Root)
    $normalPath = ConvertTo-WTStorageNormalPath $Path
    $normalRoot = ConvertTo-WTStorageNormalPath $Root
    if (-not $normalPath -or -not $normalRoot) { return $false }
    return $normalPath.ToLowerInvariant().StartsWith(
        $normalRoot.ToLowerInvariant() + '\')
}

function Test-WTPathAllowedForMove {
    <# .SYNOPSIS Allowlist for the organisation/quarantine moves.
       A path may move only when it sits strictly inside the user
       profile (or an explicitly allowed root, e.g. the quarantine /
       tidy destination tree). System locations are always refused,
       even if a caller passes them as an allowed root: the Windows
       folder, Program Files (both), ProgramData, drive roots, the
       profile root itself, relative paths, UNC paths, and anything
       containing a '..' segment. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [string]$UserProfileRoot = $env:USERPROFILE,
        [string[]]$AllowedRoots = @()
    )
    if (-not $Path) { return $false }
    $normal = ConvertTo-WTStorageNormalPath $Path
    if ($normal -match '(^|[\\/])\.\.([\\/]|$)') { return $false }
    if (Test-WTProtectedUserPath $normal `
            -UserProfileRoot $UserProfileRoot) { return $false }
    # Must be a drive-absolute local path (C:\...); relative and UNC
    # paths are refused outright.
    if ($normal -notmatch '^[A-Za-z]:\\') { return $false }
    if ($normal -match '^[A-Za-z]:\\?$') { return $false }
    $lower = $normal.ToLowerInvariant()
    $systemRoots = @('c:\windows', 'c:\program files',
                     'c:\program files (x86)', 'c:\programdata')
    if ($env:SystemRoot) {
        $systemRoots += (ConvertTo-WTStorageNormalPath $env:SystemRoot)
    }
    foreach ($systemRoot in $systemRoots) {
        $rootLower = (ConvertTo-WTStorageNormalPath $systemRoot).ToLowerInvariant()
        if ($lower -eq $rootLower) { return $false }
        if ($lower.StartsWith($rootLower + '\')) { return $false }
    }
    # Also refuse the same system folders on any other drive letter.
    if ($lower -match '^[a-z]:\\(windows|program files|program files \(x86\)|programdata)(\\|$)') {
        return $false
    }
    if ($UserProfileRoot -and
            (Test-WTPathUnderRoot $normal $UserProfileRoot)) {
        return $true
    }
    foreach ($root in @($AllowedRoots)) {
        if ($root -and (Test-WTPathUnderRoot $normal $root)) {
            return $true
        }
    }
    return $false
}

function Get-WTFileCategory {
    <# .SYNOPSIS Tidy category from a file path or bare extension:
       Installers / Documents / Images / Videos / Archives / Other. #>
    param([Parameter(Mandatory)][string]$Path)
    $extension = $Path.Trim().TrimStart('.')
    if ($extension -match '\.') {
        $extension = ($extension -split '\.')[-1]
    }
    switch ($extension.ToLowerInvariant()) {
        { $_ -in @('exe', 'msi', 'msix', 'appx', 'iso') } { return 'Installers' }
        { $_ -in @('doc', 'docx', 'pdf', 'txt', 'md', 'rtf', 'odt',
                   'xls', 'xlsx', 'csv', 'ppt', 'pptx') } { return 'Documents' }
        { $_ -in @('jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg',
                   'heic', 'tif', 'tiff') } { return 'Images' }
        { $_ -in @('mp4', 'mkv', 'avi', 'mov', 'webm', 'wmv') } { return 'Videos' }
        { $_ -in @('zip', '7z', 'rar', 'tar', 'gz', 'bz2', 'xz') } { return 'Archives' }
        default { return 'Other' }
    }
}

function Get-WTQuarantinePath {
    <# .SYNOPSIS Where a quarantined file would land:
       <QuarantineRoot>\<yyyy-MM-dd>\<parent folder>\<file name>.
       Keeping the parent folder name avoids most name collisions and
       makes the quarantine browsable by hand. Pure: creates nothing. #>
    param(
        [Parameter(Mandatory)][string]$FromPath,
        [Parameter(Mandatory)][string]$QuarantineRoot,
        [string]$DateStamp = (Get-Date -Format 'yyyy-MM-dd')
    )
    $normal = ConvertTo-WTStorageNormalPath $FromPath
    $parts = @($normal -split '\\' | Where-Object { $_ })
    $fileName = $parts[-1]
    $parentName = if ($parts.Count -ge 2) { $parts[-2] } else { 'root' }
    $root = (ConvertTo-WTStorageNormalPath $QuarantineRoot).TrimEnd('\')
    return "$root\$DateStamp\$parentName\$fileName"
}

function Get-WTUniqueDestinationPath {
    <# .SYNOPSIS Destination path that does not exist yet: appends
       -1, -2, ... before the extension. Moves never overwrite. #>
    param([Parameter(Mandatory)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $Path }
    $directory = Split-Path $Path -Parent
    $base = [System.IO.Path]::GetFileNameWithoutExtension($Path)
    $extension = [System.IO.Path]::GetExtension($Path)
    for ($i = 1; $i -lt 1000; $i++) {
        $candidate = Join-Path $directory ("{0}-{1}{2}" -f $base, $i, $extension)
        if (-not (Test-Path -LiteralPath $candidate)) { return $candidate }
    }
    throw "Could not find a free destination name near $Path -- nothing moved."
}

# ---------------------------------------------------------------------------
# Scan (read-only)
# ---------------------------------------------------------------------------

function Get-WTFolderMeasure {
    <# .SYNOPSIS Iterative folder walk: total bytes, file count, and
       candidate files (for duplicates / large files / old installers).
       Skips reparse points (junctions/symlinks can loop or escape the
       profile), caps depth and file count so a huge tree cannot hang
       the scan, and treats unreadable folders as empty, not fatal. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [int]$MaxFiles = 100000,
        [int]$MaxDepth = 12,
        [double]$CandidateMinBytes = 1MB,
        [switch]$IncludeInstallers,
        [switch]$NoCandidates
    )
    $result = [pscustomobject]@{
        Bytes = 0.0; Files = 0; Truncated = $false
        Candidates = (New-Object System.Collections.ArrayList)
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        return $result
    }
    $stack = New-Object System.Collections.ArrayList
    [void]$stack.Add([pscustomobject]@{ Path = $Path; Depth = 0 })
    while ($stack.Count -gt 0) {
        $current = $stack[$stack.Count - 1]
        $stack.RemoveAt($stack.Count - 1)
        $items = @(Get-ChildItem -LiteralPath $current.Path -Force `
                       -ErrorAction SilentlyContinue)
        foreach ($item in $items) {
            try {
                if ($item.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint) {
                    continue
                }
                if ($item.PSIsContainer) {
                    if ($current.Depth -lt $MaxDepth) {
                        [void]$stack.Add([pscustomobject]@{
                            Path = $item.FullName
                            Depth = $current.Depth + 1 })
                    }
                    continue
                }
                $result.Files++
                $result.Bytes += $item.Length
                if ($result.Files -ge $MaxFiles) {
                    $result.Truncated = $true
                    return $result
                }
                if (-not $NoCandidates) {
                    $isInstaller = $IncludeInstallers -and
                        ($item.Extension.ToLowerInvariant() -in
                            @('.exe', '.msi', '.zip', '.iso'))
                    if ($item.Length -ge $CandidateMinBytes -or $isInstaller) {
                        [void]$result.Candidates.Add([pscustomobject]@{
                            Path = $item.FullName
                            Length = [double]$item.Length
                            LastWriteTime = $item.LastWriteTime
                            Extension = $item.Extension.ToLowerInvariant()
                        })
                    }
                }
            } catch { continue }
        }
    }
    return $result
}

function Get-WTInstalledApps {
    <# .SYNOPSIS Installed apps from the registry uninstall keys
       (machine, 32-bit view, per-user), deduped by name+publisher.
       Read-only. Size/install-date are $null when the installer did
       not record them; bloat flagging is computed in Python, not here. #>
    $keys = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
    )
    $seen = @{}
    $apps = @()
    foreach ($key in $keys) {
        if (-not (Test-Path $key)) { continue }
        $subKeys = @(Get-ChildItem $key -ErrorAction SilentlyContinue)
        foreach ($subKey in $subKeys) {
            $props = Get-ItemProperty $subKey.PSPath `
                         -ErrorAction SilentlyContinue
            if (-not $props -or -not $props.DisplayName) { continue }
            if ($props.SystemComponent -eq 1) { continue }
            $name = ([string]$props.DisplayName).Trim()
            if (-not $name) { continue }
            $publisher = if ($props.Publisher) {
                ([string]$props.Publisher).Trim() } else { $null }
            $dedupeKey = ($name + '|' + $publisher).ToLowerInvariant()
            if ($seen.ContainsKey($dedupeKey)) { continue }
            $seen[$dedupeKey] = $true
            $sizeMB = $null
            if ($props.EstimatedSize -gt 0) {
                # EstimatedSize is recorded in kilobytes.
                $sizeMB = [math]::Round($props.EstimatedSize / 1024, 1)
            }
            $installDate = $null
            if ($props.InstallDate -match '^(\d{4})(\d{2})(\d{2})$') {
                $installDate = '{0}-{1}-{2}' -f $Matches[1], $Matches[2], $Matches[3]
            } elseif ($props.InstallDate) {
                $installDate = [string]$props.InstallDate
            }
            $apps += [ordered]@{
                name = $name; publisher = $publisher
                size_mb = $sizeMB; install_date = $installDate
            }
        }
    }
    @($apps | Sort-Object { $_.name })
}

function Get-WTRecycleBinMB {
    <# .SYNOPSIS Recycle Bin size via the Shell COM namespace.
       Reported only -- emptying it is the user's call. $null when the
       COM query is unavailable. #>
    try {
        $shell = New-Object -ComObject Shell.Application
        $bin = $shell.Namespace(0xA)
        if (-not $bin) { return $null }
        $bytes = 0.0
        foreach ($item in @($bin.Items())) {
            try { $bytes += [double]$item.Size } catch { continue }
        }
        return [math]::Round($bytes / 1MB, 1)
    } catch { return $null }
}

function Get-WTStorageScan {
    <# .SYNOPSIS Read-only storage scan in the shape the Python
       analytics expect. Deletes nothing, moves nothing. Recursion is
       capped and reparse points are skipped; every optional source is
       guarded so a missing folder/key yields empty data, not a throw. #>
    param(
        [int]$OldInstallerDays = 90,
        [double]$LargeFileMB = 500,
        [int]$MaxDuplicateHashes = 500
    )
    $now = Get-Date

    $drives = @()
    try {
        foreach ($drive in @(Get-PSDrive -PSProvider FileSystem `
                                 -ErrorAction SilentlyContinue)) {
            if ($null -eq $drive.Free -or $null -eq $drive.Used) { continue }
            $drives += [ordered]@{
                name = [string]$drive.Root
                free_gb = [math]::Round($drive.Free / 1GB, 2)
                total_gb = [math]::Round(($drive.Free + $drive.Used) / 1GB, 2)
            }
        }
    } catch { $drives = @() }

    $profileRoot = $env:USERPROFILE
    $folderNames = @('Downloads', 'Desktop', 'Documents', 'Pictures', 'Videos')
    $folders = @()
    $candidates = New-Object System.Collections.ArrayList
    $candidateMin = [math]::Min(1MB, $LargeFileMB * 1MB)
    foreach ($folderName in $folderNames) {
        $folderPath = if ($profileRoot) {
            Join-Path $profileRoot $folderName } else { $folderName }
        $measure = Get-WTFolderMeasure -Path $folderPath `
            -CandidateMinBytes $candidateMin `
            -IncludeInstallers:($folderName -eq 'Downloads')
        $folders += [ordered]@{
            path = $folderPath
            size_gb = [math]::Round($measure.Bytes / 1GB, 3)
            files = $measure.Files
        }
        foreach ($candidate in $measure.Candidates) {
            $candidate | Add-Member -NotePropertyName Folder `
                             -NotePropertyValue $folderName -Force
            [void]$candidates.Add($candidate)
        }
    }

    $oldInstallers = @($candidates | Where-Object {
        $_.Folder -eq 'Downloads' -and
        $_.Extension -in @('.exe', '.msi', '.zip', '.iso') -and
        ($now - $_.LastWriteTime).TotalDays -gt $OldInstallerDays
    } | Sort-Object Length -Descending | Select-Object -First 200 |
    ForEach-Object {
        [ordered]@{
            path = $_.Path
            size_mb = [math]::Round($_.Length / 1MB, 1)
            age_days = [int][math]::Floor(($now - $_.LastWriteTime).TotalDays)
        }
    })

    $largeFiles = @($candidates | Where-Object {
        $_.Length -ge $LargeFileMB * 1MB
    } | Sort-Object Length -Descending | Select-Object -First 100 |
    ForEach-Object {
        [ordered]@{
            path = $_.Path
            size_mb = [math]::Round($_.Length / 1MB, 1)
            age_days = [int][math]::Floor(($now - $_.LastWriteTime).TotalDays)
        }
    })

    # Duplicates: same-size groups first (cheap), then SHA256 only for
    # files in a colliding size group, capped so hashing cannot run
    # away on a huge profile. Report only -- which copy to keep is a
    # human decision, and removal is never automatic.
    $duplicates = @()
    $bySize = @{}
    foreach ($candidate in $candidates) {
        if ($candidate.Length -lt 1MB) { continue }
        $sizeKey = [string][int64]$candidate.Length
        if (-not $bySize.ContainsKey($sizeKey)) {
            $bySize[$sizeKey] = New-Object System.Collections.ArrayList
        }
        [void]$bySize[$sizeKey].Add($candidate)
    }
    $hashBudget = $MaxDuplicateHashes
    $colliding = @($bySize.Values | Where-Object { $_.Count -gt 1 } |
                   Sort-Object { $_[0].Length } -Descending)
    foreach ($group in $colliding) {
        if ($hashBudget -le 0) { break }
        $byHash = @{}
        foreach ($candidate in $group) {
            if ($hashBudget -le 0) { break }
            $hashBudget--
            try {
                $hashResult = Get-FileHash -LiteralPath $candidate.Path `
                                  -Algorithm SHA256 `
                                  -ErrorAction SilentlyContinue
                if (-not $hashResult) { continue }
                $hash = $hashResult.Hash
            } catch { continue }
            if (-not $byHash.ContainsKey($hash)) {
                $byHash[$hash] = New-Object System.Collections.ArrayList
            }
            [void]$byHash[$hash].Add($candidate)
        }
        foreach ($hash in $byHash.Keys) {
            $copies = $byHash[$hash]
            if ($copies.Count -lt 2) { continue }
            $duplicates += [ordered]@{
                hash = $hash
                size_mb = [math]::Round($copies[0].Length / 1MB, 1)
                paths = @($copies | ForEach-Object { $_.Path })
            }
        }
    }
    $duplicates = @($duplicates | Sort-Object { $_.size_mb } -Descending |
                    Select-Object -First 100)

    # Temp + browser caches: measured, reported only.
    $cacheTargets = @()
    if ($env:TEMP) {
        $cacheTargets += @{ Name = 'User Temp'; Path = $env:TEMP }
    }
    if ($env:SystemRoot) {
        $cacheTargets += @{ Name = 'Windows Temp'
                            Path = Join-Path $env:SystemRoot 'Temp' }
    }
    if ($env:LOCALAPPDATA) {
        $browsers = @(
            @{ Name = 'Chrome';  Path = 'Google\Chrome\User Data\Default' },
            @{ Name = 'Edge';    Path = 'Microsoft\Edge\User Data\Default' },
            @{ Name = 'Brave';   Path = 'BraveSoftware\Brave-Browser\User Data\Default' }
        )
        foreach ($browser in $browsers) {
            foreach ($sub in @('Cache', 'Code Cache')) {
                $cacheTargets += @{
                    Name = "$($browser.Name) $sub"
                    Path = Join-Path (Join-Path $env:LOCALAPPDATA `
                        $browser.Path) $sub
                }
            }
        }
        $firefoxProfiles = Join-Path $env:LOCALAPPDATA 'Mozilla\Firefox\Profiles'
        if (Test-Path $firefoxProfiles) {
            foreach ($profile in @(Get-ChildItem $firefoxProfiles `
                                       -Directory -ErrorAction SilentlyContinue)) {
                $cacheTargets += @{
                    Name = "Firefox cache ($($profile.Name))"
                    Path = Join-Path $profile.FullName 'cache2'
                }
            }
        }
    }
    $caches = @()
    foreach ($target in $cacheTargets) {
        if (-not (Test-Path -LiteralPath $target.Path -PathType Container)) {
            continue
        }
        $measure = Get-WTFolderMeasure -Path $target.Path -NoCandidates
        $caches += [ordered]@{
            name = $target.Name
            path = $target.Path
            size_mb = [math]::Round($measure.Bytes / 1MB, 1)
        }
    }

    [ordered]@{
        drives = $drives
        folders = $folders
        old_installers = $oldInstallers
        duplicates = $duplicates
        caches = $caches
        recycle_bin_mb = Get-WTRecycleBinMB
        large_files = $largeFiles
        apps = @(Get-WTInstalledApps)
    }
}

function Invoke-WTStorage {
    <# .SYNOPSIS `storage` command: friendly scan summary + JSON export.
       Read-only: explicitly, nothing is deleted or moved. Exports to
       data\storage-scan.json by default; -ExportJson '' prints only. #>
    param(
        [string]$ExportJson = (Join-Path (Get-WTPath 'data') 'storage-scan.json'),
        [int]$OldInstallerDays = 90,
        [double]$LargeFileMB = 500
    )
    $scan = Get-WTStorageScan -OldInstallerDays $OldInstallerDays `
                -LargeFileMB $LargeFileMB
    Write-Host '=== Storage scan (read-only -- nothing deleted, nothing moved) ==='
    foreach ($drive in $scan.drives) {
        Write-Host ("Drive {0} {1} GB free of {2} GB" -f `
            $drive.name, $drive.free_gb, $drive.total_gb)
    }
    foreach ($folder in $scan.folders) {
        Write-Host ("  {0,-40} {1,8} GB  {2} files" -f `
            $folder.path, $folder.size_gb, $folder.files)
    }
    $installerMB = 0.0
    foreach ($installer in $scan.old_installers) {
        $installerMB += [double]$installer.size_mb
    }
    Write-Host ("Old installers in Downloads (>{0} days): {1} files, {2} MB -- quarantine candidates, never auto-deleted" -f `
        $OldInstallerDays, @($scan.old_installers).Count,
        [math]::Round([double]$installerMB, 1))
    $duplicateMB = 0.0
    foreach ($group in $scan.duplicates) {
        $duplicateMB += $group.size_mb * (@($group.paths).Count - 1)
    }
    Write-Host ("Duplicate groups (>=1 MB, SHA256-verified): {0}, up to {1} MB in extra copies -- review before removing any copy yourself" -f `
        @($scan.duplicates).Count, [math]::Round($duplicateMB, 1))
    foreach ($cache in $scan.caches) {
        Write-Host ("  cache {0,-28} {1,8} MB (reported only)" -f `
            $cache.name, $cache.size_mb)
    }
    Write-Host ("Recycle Bin: {0} MB (reported only)" -f $scan.recycle_bin_mb)
    Write-Host ("Large files (>={0} MB): {1}" -f `
        $LargeFileMB, @($scan.large_files).Count)
    foreach ($file in @($scan.large_files | Select-Object -First 5)) {
        Write-Host ("  {0,8} MB  {1}" -f $file.size_mb, $file.path)
    }
    Write-Host ("Installed apps inventoried: {0}" -f @($scan.apps).Count)
    Write-Host ''
    Write-Host 'Nothing was deleted. To organise (dry-run first):'
    Write-Host '  $plan = Get-WTStoragePlan -Scan $scan'
    Write-Host '  Invoke-WTStoragePlan -Plan $plan          # dry-run'
    Write-Host '  Invoke-WTStoragePlan -Plan $plan -Apply   # journal + move, undoable'
    if ($ExportJson) {
        $parent = Split-Path $ExportJson -Parent
        if ($parent -and -not (Test-Path $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        $scan | ConvertTo-Json -Depth 6 |
            Set-Content -Path $ExportJson -Encoding UTF8
        Write-Host "Scan exported to $ExportJson"
    }
    $scan
}


function Get-WTOrganiserSkipReason {
    <# .SYNOPSIS Reason a loose file must never be organised, or
       $null. Shortcuts (.lnk/.url) are excluded entirely: a folder
       being organised may be the actual Desktop, and moving a
       shortcut breaks the icon it provides. System files such as
       desktop.ini likewise stay exactly where Windows put them. #>
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Name)
    $lower = $Name.ToLowerInvariant()
    if ($lower -match '\.(lnk|url)$') {
        return 'shortcut -- left in place'
    }
    if ($lower -in @('desktop.ini', 'thumbs.db', '.ds_store',
                      'pagefile.sys', 'hiberfil.sys',
                      'swapfile.sys')) {
        return 'system file -- left in place'
    }
    return $null
}

# ---------------------------------------------------------------------------
# Organisation / quarantine (the ONLY mutation surface; dry-run default)
# ---------------------------------------------------------------------------

function Get-WTStoragePlan {
    <# .SYNOPSIS Build an organisation plan from a scan. Pure: proposes
       moves, touches nothing. Old installers -> quarantine (dated,
       restorable); other large files -> <TidyRoot>\<Category>\<Year>\.
       Paths outside the user profile are skipped, never planned. #>
    param(
        [Parameter(Mandatory)]$Scan,
        [string]$QuarantineRoot = (Join-Path (Split-Path $PSScriptRoot -Parent) 'backups\storage\quarantine'),
        [string]$TidyRoot = (Join-Path $env:USERPROFILE 'WinTune-Organised'),
        [string]$UserProfileRoot = $env:USERPROFILE,
        [string]$DateStamp = (Get-Date -Format 'yyyy-MM-dd')
    )
    $plan = @()
    $plannedFrom = @{}
    foreach ($installer in @(Get-WTOpt $Scan 'old_installers' @())) {
        $from = [string](Get-WTOpt $installer 'path' '')
        if (-not $from) { continue }
        if (-not (Test-WTPathAllowedForMove $from `
                -UserProfileRoot $UserProfileRoot)) { continue }
        $key = $from.ToLowerInvariant()
        if ($plannedFrom.ContainsKey($key)) { continue }
        $plannedFrom[$key] = $true
        $plan += [pscustomobject][ordered]@{
            action = 'quarantine'
            from = $from
            to = Get-WTQuarantinePath -FromPath $from `
                     -QuarantineRoot $QuarantineRoot -DateStamp $DateStamp
            size_mb = Get-WTOpt $installer 'size_mb' $null
            reason = "old installer in Downloads ($([int](Get-WTOpt $installer 'age_days' 0)) days old); quarantine is a move, restorable via undo"
        }
    }
    foreach ($file in @(Get-WTOpt $Scan 'large_files' @())) {
        $from = [string](Get-WTOpt $file 'path' '')
        if (-not $from) { continue }
        $largeName = @((ConvertTo-WTStorageNormalPath $from) -split '\\')[-1]
        if (Get-WTOrganiserSkipReason $largeName) { continue }
        if (-not (Test-WTPathAllowedForMove $from `
                -UserProfileRoot $UserProfileRoot)) { continue }
        $key = $from.ToLowerInvariant()
        if ($plannedFrom.ContainsKey($key)) { continue }
        $plannedFrom[$key] = $true
        $category = Get-WTFileCategory $from
        $year = (Get-Date).Year
        $lastWrite = Get-WTOpt $file 'last_write_time' $null
        $ageDays = Get-WTOpt $file 'age_days' $null
        if ($lastWrite) {
            try { $year = ([datetime]$lastWrite).Year } catch { }
        } elseif ($null -ne $ageDays) {
            $year = (Get-Date).AddDays(-[double]$ageDays).Year
        }
        $fileName = @((ConvertTo-WTStorageNormalPath $from) -split '\\')[-1]
        $tidyRootNormal = (ConvertTo-WTStorageNormalPath $TidyRoot).TrimEnd('\')
        $plan += [pscustomobject][ordered]@{
            action = 'move'
            from = $from
            to = "$tidyRootNormal\$category\$year\$fileName"
            size_mb = Get-WTOpt $file 'size_mb' $null
            reason = "large file; tidy by type/year ($category/$year)"
        }
    }
    @($plan)
}

function Write-WTStorageJournal {
    <# .SYNOPSIS Persist a storage-plan journal (JSON, UTF-8). #>
    param([Parameter(Mandatory)]$Journal,
          [Parameter(Mandatory)][string]$Path)
    Write-WTAtomicJson -Object $Journal -Path $Path -Depth 6 | Out-Null
}

# ---------------------------------------------------------------------------
# Controlled Folder Access (Defender ransomware protection) preflight.
# CFA protects Documents/Desktop/Pictures by default and blocks apps it
# does not trust -- including powershell.exe -- from modifying files
# there. The fix is to ALLOW PowerShell through CFA, never to turn CFA
# or Defender off: the protection is doing its job.
# ---------------------------------------------------------------------------

function Get-WTProtectedFolderRoots {
    <# .SYNOPSIS Folders Controlled Folder Access protects by default. #>
    param([string]$UserProfileRoot = $env:USERPROFILE)
    $roots = @()
    foreach ($special in @('MyDocuments', 'Desktop', 'MyPictures')) {
        try {
            $path = [Environment]::GetFolderPath($special)
            if ($path) { $roots += $path }
        } catch { }
    }
    if ($UserProfileRoot) {
        foreach ($name in @('Documents', 'Desktop', 'Pictures')) {
            $roots += (Join-Path $UserProfileRoot $name)
        }
    }
    @($roots | ForEach-Object {
        ConvertTo-WTStorageNormalPath $_ } | Select-Object -Unique)
}

function Test-WTPathInProtectedFolder {
    param([string]$Path, [string]$UserProfileRoot = $env:USERPROFILE)
    if (-not $Path) { return $false }
    $normal = ConvertTo-WTStorageNormalPath $Path
    foreach ($root in (Get-WTProtectedFolderRoots `
            -UserProfileRoot $UserProfileRoot)) {
        if ($normal.ToLowerInvariant() -eq $root.ToLowerInvariant()) {
            return $true
        }
        if (Test-WTPathUnderRoot $normal $root) { return $true }
    }
    return $false
}

function Get-WTControlledFolderAccessStatus {
    <# .SYNOPSIS Read-only CFA status. enabled=$true only in block mode
       (1/Enabled); audit mode (2) does not block. Unknown when the
       Defender cmdlets are unavailable -- never guessed. #>
    $status = [pscustomobject][ordered]@{
        known = $false; enabled = $false; audit_mode = $false
        allowed_applications = @(); current_process = $null
        current_process_allowed = $false
    }
    try { $status.current_process = (Get-Process -Id $PID).Path }
    catch { }
    $pref = $null
    try {
        $pref = Get-MpPreference -ErrorAction SilentlyContinue
    } catch { }
    if (-not $pref) { return $status }
    $status.known = $true
    $value = "$($pref.EnableControlledFolderAccess)"
    $status.enabled = ($value -in @('1', 'Enabled'))
    $status.audit_mode = ($value -in @('2', 'AuditMode'))
    $allowed = @($pref.ControlledFolderAccessAllowedApplications |
        Where-Object { $_ })
    $status.allowed_applications = $allowed
    if ($status.current_process) {
        foreach ($app in $allowed) {
            if ((ConvertTo-WTStorageNormalPath $app).ToLowerInvariant() -eq
                (ConvertTo-WTStorageNormalPath `
                    $status.current_process).ToLowerInvariant()) {
                $status.current_process_allowed = $true
            }
        }
    }
    return $status
}

function Write-WTCfaGuidance {
    <# .SYNOPSIS Beginner steps to allow PowerShell through CFA.
       Deliberately never suggests turning CFA or Defender off. #>
    param([string]$ProcessPath)
    if (-not $ProcessPath) {
        $ProcessPath = 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
    }
    Write-Host 'Controlled Folder Access (Defender ransomware protection)'
    Write-Host 'is likely blocking PowerShell from modifying protected'
    Write-Host 'folders such as Documents/Desktop/Pictures. That is the'
    Write-Host 'protection doing its job -- do NOT turn it or Defender off.'
    Write-Host 'Instead, allow PowerShell through it:'
    Write-Host '  1. Open Windows Security'
    Write-Host '  2. Virus & threat protection'
    Write-Host '  3. Ransomware protection (under Virus & threat'
    Write-Host '     protection settings / Manage settings)'
    Write-Host '  4. Allow an app through Controlled folder access'
    Write-Host '  5. Add an allowed app -> Browse, and choose:'
    Write-Host "       $ProcessPath"
    Write-Host 'Then re-run the plan. Already-moved files are excluded'
    Write-Host 'when you regenerate the plan, so resuming is safe.'
}

function Get-WTStoragePlanPreflight {
    <# .SYNOPSIS Checks that predict an apply failure BEFORE the journal:
       CFA blocking this process in protected folders, and read-only
       source files. Pure reporting; changes nothing. #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Plan,
        [string]$UserProfileRoot = $env:USERPROFILE
    )
    $touchesProtected = $false
    $readOnly = @()
    foreach ($entry in $Plan) {
        foreach ($path in @([string](Get-WTOpt $entry 'from' ''),
                            [string](Get-WTOpt $entry 'to' ''))) {
            if (Test-WTPathInProtectedFolder $path `
                    -UserProfileRoot $UserProfileRoot) {
                $touchesProtected = $true
            }
        }
        $from = [string](Get-WTOpt $entry 'from' '')
        if ($from -and (Test-Path -LiteralPath $from -PathType Leaf)) {
            try {
                $item = Get-Item -LiteralPath $from -Force `
                    -ErrorAction SilentlyContinue
                if ($item -and $item.IsReadOnly) { $readOnly += $from }
            } catch { }
        }
    }
    $cfa = Get-WTControlledFolderAccessStatus
    $blocking = ($touchesProtected -and $cfa.enabled -and
                 -not $cfa.current_process_allowed)
    [pscustomobject][ordered]@{
        touches_protected_folder = $touchesProtected
        cfa = $cfa
        cfa_blocking = [bool]$blocking
        read_only_files = @($readOnly)
    }
}

function Invoke-WTStoragePlan {
    <# .SYNOPSIS Apply an organisation plan, journal-first.
       Dry-run by default: prints every proposed move and changes
       nothing. With -Apply, writes the journal under backups\storage\
       BEFORE moving anything, then moves each file (never deletes,
       never overwrites -- a taken destination name gets a -1 suffix),
       verifies each destination exists, and records progress in the
       journal after every file so a crash mid-plan is still undoable.
       Refuses any source/destination outside the user profile (plus
       the quarantine/tidy roots) and any system path. #>
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Plan,
        [switch]$Apply,
        [string]$JournalDir = (Join-Path (Split-Path $PSScriptRoot -Parent) 'backups\storage'),
        [string]$UserProfileRoot = $env:USERPROFILE,
        [string]$QuarantineRoot,
        [string]$TidyRoot,
        [string[]]$AllowedDestinationRoots = @(),
        [string[]]$AllowedSourceRoots = @(),
        [switch]$AllowOrganisedSources
    )
    $repoRoot = Split-Path $PSScriptRoot -Parent
    $destinationRoots = @(
        (Join-Path $repoRoot 'backups\storage\quarantine')
    ) + @($AllowedDestinationRoots)
    # Custom roots used to build the plan (Get-WTStoragePlan
    # -QuarantineRoot / -TidyRoot) must be named again here so the
    # allowlist stays explicit; system paths are refused regardless.
    if ($QuarantineRoot) { $destinationRoots += $QuarantineRoot }
    if ($TidyRoot) { $destinationRoots += $TidyRoot }
    if ($UserProfileRoot) {
        $destinationRoots += (Join-Path $UserProfileRoot 'WinTune-Organised')
    }
    # Validate the whole plan before anything moves.
    $seenFrom = @{}; $seenTo = @{}
    foreach ($entry in $Plan) {
        $action = [string](Get-WTOpt $entry 'action' '')
        $from = [string](Get-WTOpt $entry 'from' '')
        $to = [string](Get-WTOpt $entry 'to' '')
        if ($action -notin @('quarantine', 'move')) {
            throw "Plan entry has unknown action '$action' -- nothing moved."
        }
        $sourceAllowed = (Test-WTPathAllowedForMove $from `
            -UserProfileRoot $UserProfileRoot `
            -AllowedRoots $AllowedSourceRoots)
        # Explicit drive roots never override system/game-folder
        # refusal. -AllowOrganisedSources (duplicate quarantine,
        # v1.4.0) exempts only the organised tree itself.
        if ($sourceAllowed -and
                (Test-WTPathInSystemOrAppFolder $from `
                    -UserProfileRoot $UserProfileRoot `
                    -AllowOrganised:$AllowOrganisedSources)) {
            $sourceAllowed = $false
        }
        if (-not $sourceAllowed) {
            throw "Refusing to move '$from': outside the user profile / allowed source roots, or inside a system/app/game folder. Nothing moved."
        }
        if (-not (Test-WTPathAllowedForMove $to `
                -UserProfileRoot $UserProfileRoot `
                -AllowedRoots $destinationRoots)) {
            throw "Refusing destination '$to': outside the user profile / quarantine / tidy roots, or a system path. Nothing moved."
        }
        if ($from.ToLowerInvariant() -eq $to.ToLowerInvariant()) {
            throw "Plan entry moves '$from' onto itself -- nothing moved."
        }
        if ($seenFrom.ContainsKey($from.ToLowerInvariant())) {
            throw "Plan lists '$from' twice -- nothing moved."
        }
        if ($seenTo.ContainsKey($to.ToLowerInvariant())) {
            throw "Plan targets '$to' twice -- nothing moved."
        }
        $seenFrom[$from.ToLowerInvariant()] = $true
        $seenTo[$to.ToLowerInvariant()] = $true
    }

    $preflight = Get-WTStoragePlanPreflight -Plan $Plan `
        -UserProfileRoot $UserProfileRoot
    foreach ($readOnlyFile in @($preflight.read_only_files)) {
        Write-Host ("[preflight] Read-only file (move may still work, " +
            "but check it is not locked/open): $readOnlyFile")
    }
    if ($preflight.cfa_blocking -and -not $Apply) {
        Write-Host '[preflight] WARNING: Controlled Folder Access is on'
        Write-Host 'and PowerShell is not in its allowed-apps list, while'
        Write-Host 'this plan touches a protected folder. Dry-run is fine;'
        Write-Host '-Apply would be blocked. Fix before applying:'
        Write-WTCfaGuidance -ProcessPath $preflight.cfa.current_process
    }
    if ($preflight.cfa_blocking -and $Apply) {
        Write-Host 'STOPPED before journal/moves: Controlled Folder'
        Write-Host 'Access would block this apply. Nothing moved.'
        Write-WTCfaGuidance -ProcessPath $preflight.cfa.current_process
        throw ('Controlled Folder Access is blocking PowerShell in a ' +
            'protected folder. Allow powershell.exe through Controlled ' +
            'folder access (steps above), then re-run. Nothing moved.')
    }

    $totalMB = 0.0
    foreach ($entry in $Plan) {
        $size = Get-WTOpt $entry 'size_mb' $null
        if ($null -ne $size) { $totalMB += [double]$size }
    }
    if (-not $Apply) {
        Write-Host ("[dry-run] {0} move(s), {1} MB total. Nothing moved, nothing deleted." -f `
            @($Plan).Count, [math]::Round($totalMB, 1))
        foreach ($entry in $Plan) {
            Write-Host ("[dry-run] {0}: {1} -> {2} ({3} MB) -- {4}" -f `
                $entry.action, $entry.from, $entry.to, $entry.size_mb,
                $entry.reason)
        }
        Write-Host '[dry-run] Re-run with -Apply to journal + move (undoable).'
        return [pscustomobject]@{
            dry_run = $true; count = @($Plan).Count
            total_mb = [math]::Round($totalMB, 1); plan = @($Plan)
            journal_path = $null
        }
    }

    if (-not (Test-Path $JournalDir)) {
        New-Item -ItemType Directory -Path $JournalDir -Force | Out-Null
    }
    $journalPath = Get-WTUniqueJournalPath -Directory $JournalDir `
        -Prefix 'storage'
    $journalEntries = @($Plan | ForEach-Object {
        [pscustomobject][ordered]@{
            action = [string]$_.action; from = [string]$_.from
            to = [string]$_.to; size_mb = $_.size_mb
            size_bytes = $null
            reason = [string]$_.reason; status = 'pending'
        }
    })
    $journal = [pscustomobject][ordered]@{
        kind = 'storage-plan'; applied = $false; status = 'applying'
        time = (Get-Date).ToString('o'); entries = $journalEntries
    }
    # Journal FIRST, before any file moves.
    Write-WTStorageJournal -Journal $journal -Path $journalPath
    $appliedCount = 0
    $skippedCount = 0
    Start-WTSleepGuard
    try {
        $progressTotal = @($journalEntries).Count
        $progressDone = 0
        Write-WTProgress -Done 0 -Total $progressTotal `
            -Stage 'Applying journal-first'
        foreach ($entry in $journalEntries) {
            Write-WTProgress -Done $progressDone `
                -Total $progressTotal -Current ([string]$entry.from) `
                -Stage 'Moving files'
            if (-not (Test-Path -LiteralPath $entry.from -PathType Leaf)) {
                throw "Source no longer exists: $($entry.from)"
            }
            $skipReason = Get-WTPreflightSkip $entry.from
            if ($skipReason) {
                $entry.status = 'skipped'
                $entry | Add-Member -NotePropertyName skip_reason `
                    -NotePropertyValue $skipReason -Force
                $skippedCount++
                Write-Host ("Skipped: {0} -- {1}" -f $entry.from, $skipReason) -ForegroundColor Yellow
                Write-WTStorageJournal -Journal $journal -Path $journalPath
                continue
            }
            $destination = Get-WTUniqueDestinationPath $entry.to
            $destinationDir = Split-Path $destination -Parent
            if ($destinationDir -and -not (Test-Path $destinationDir)) {
                New-Item -ItemType Directory -Path $destinationDir `
                    -Force | Out-Null
            }
            # Journal the FINAL destination (after -1 renaming) and
            # the exact source size BEFORE the move: a crash after
            # Move-Item but before the next journal write must still
            # leave undo pointing at where the file actually landed,
            # with a size identity to prove it is the same file.
            $sourceItem = Get-Item -LiteralPath $entry.from -Force `
                -ErrorAction Stop
            if ($sourceItem.PSIsContainer -or
                    ($sourceItem.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Source is no longer a plain file: $($entry.from)"
            }
            $entry.to = $destination
            $entry.size_bytes = [long]$sourceItem.Length
            Write-WTStorageJournal -Journal $journal -Path $journalPath
            if (Test-Path -LiteralPath $destination) {
                throw "Destination appeared before the move: $destination -- nothing overwritten."
            }
            Move-Item -LiteralPath $entry.from -Destination $destination `
                -ErrorAction Stop
            if (-not (Test-Path -LiteralPath $destination -PathType Leaf)) {
                throw "Move did not verify: $destination missing after move."
            }
            if (Test-Path -LiteralPath $entry.from) {
                throw "Move did not verify: $($entry.from) still present."
            }
            $entry.status = 'applied'
            $appliedCount++
            $journal.applied = $true
            Write-WTStorageJournal -Journal $journal -Path $journalPath
            $progressDone++
            Write-WTProgress -Done $progressDone `
                -Total $progressTotal -Current ([string]$entry.from) `
                -Stage 'Moving files'
            Write-Host ("Moved ({0}): {1} -> {2}" -f `
                $entry.action, $entry.from, $destination)
        }
    } catch {
        foreach ($entry in $journalEntries) {
            if ($entry.status -eq 'pending') { $entry.status = 'failed' }
        }
        $journal.status = if ($appliedCount -gt 0) { 'partial' } else { 'failed' }
        $journal.applied = ($appliedCount -gt 0)
        Write-WTStorageJournal -Journal $journal -Path $journalPath
        Write-Host "FAILED mid-plan: $($_.Exception.Message)"
        Write-Host "Journal is safe at $journalPath ($appliedCount move(s) landed)."
        if ($_.Exception -is [System.UnauthorizedAccessException] -or
                $_.Exception.Message -match 'Access to the path is denied') {
            Write-Host 'Access denied usually means one of:'
            Write-Host '  * Controlled Folder Access blocking PowerShell'
            Write-Host '    in Documents/Desktop/Pictures (most likely)'
            Write-Host '  * the file is open/locked in another app'
            Write-Host '  * the file or folder is read-only'
            Write-WTCfaGuidance
            Write-Host 'Close any app using the file, then regenerate'
            Write-Host 'the plan and re-apply: files that already moved'
            Write-Host 'are excluded from a fresh plan, so resuming does'
            Write-Host 'not double-move anything.'
        }
        if ($appliedCount -gt 0) {
            Write-Host "Undo the landed moves with:"
            Write-Host "  Undo-WTStoragePlan -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
        }
        throw
    } finally { Stop-WTSleepGuard }
    $journal.status = 'applied'
    $journal.applied = $true
    Write-WTStorageJournal -Journal $journal -Path $journalPath
    Write-Host ("Applied {0} move(s). Journal: {1}" -f $appliedCount, $journalPath)
    Write-Host 'Undo everything with:'
    Write-Host "  Undo-WTStoragePlan -JournalPath $(ConvertTo-WTQuotedArgument $journalPath)"
    if ($skippedCount -gt 0) {
        Write-Host ("Skipped $skippedCount file(s) safely (open, cloud placeholder, or path issue) -- see journal skip_reason. Preview again after closing apps / downloading placeholders.")
    }
    [pscustomobject]@{
        dry_run = $false; count = $appliedCount; skipped = $skippedCount
        total_mb = [math]::Round($totalMB, 1); plan = @($Plan)
        journal_path = $journalPath
    }
}

function Undo-WTStoragePlan {
    <# .SYNOPSIS Move everything in a storage journal back to its
       original place, verified. Validates the journal first: missing /
       unparseable / wrong-kind is a clear error, never a fake
       "Restored". Entries still 'pending' whose file is at the
       journalled final destination with the source gone DID land
       (crash between move and journal update) and are undone too;
       ambiguous states (both present, neither present, size
       mismatch) stop undo and the journal is NOT marked undone.
       Never overwrites. #>
    param([Parameter(Mandatory)][string]$JournalPath)
    if (-not (Test-Path -LiteralPath $JournalPath -PathType Leaf)) {
        throw (Get-WTUndoRecoveryMessage -JournalPath $JournalPath)
    }
    try {
        $journal = Get-Content -LiteralPath $JournalPath -Raw `
            -Encoding UTF8 -ErrorAction Stop |
            ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw "Journal at $JournalPath could not be read/parsed ($($_.Exception.Message)) -- nothing restored."
    }
    if ($journal.kind -ne 'storage-plan') {
        throw "Journal at $JournalPath has unknown kind '$($journal.kind)' -- nothing restored."
    }
    if (-not $journal.entries) {
        throw "Journal at $JournalPath has no entries -- nothing restored."
    }
    $entries = @($journal.entries)
    # Classify every entry BEFORE moving anything. 'landed' means
    # the file is at the journalled destination (status applied, or
    # pending/failed-but-landed inferred from source-gone +
    # destination-present + size identity). Anything ambiguous
    # aborts the whole undo with the journal left as-is.
    $landed = @()
    $unresolved = @()
    foreach ($entry in $entries) {
        $status = [string](Get-WTOpt $entry 'status' '')
        if ($status -in @('skipped', 'undone')) { continue }
        $current = [string]$entry.to
        $original = [string]$entry.from
        $atDest = Test-Path -LiteralPath $current -PathType Leaf
        $atSource = Test-Path -LiteralPath $original -PathType Leaf
        $sizeBytes = Get-WTOpt $entry 'size_bytes' $null
        if ($atDest -and $atSource) {
            $unresolved += "$original (both original and destination exist)"
            continue
        }
        if (-not $atDest -and -not $atSource) {
            if ($status -eq 'applied') {
                $unresolved += "$current (journalled destination missing)"
            }
            continue
        }
        if ($atSource -and -not $atDest) {
            if ($status -eq 'applied') {
                # Already back in place; prove identity when known.
                if ($null -ne $sizeBytes -and
                        [long](Get-Item -LiteralPath $original).Length -ne
                            [long]$sizeBytes) {
                    $unresolved += "$original (size differs from journal; not the moved file?)"
                }
            }
            continue
        }
        # At destination, source gone: landed, whatever the status
        # says -- but only trust it when the size identity matches
        # (when the journal recorded one).
        if ($null -ne $sizeBytes -and
                [long](Get-Item -LiteralPath $current).Length -ne
                    [long]$sizeBytes) {
            $unresolved += "$current (size differs from journal; refusing to move a different file)"
            continue
        }
        if (Test-Path -LiteralPath $original) {
            $unresolved += "$original (occupied by something that is not a plain file)"
            continue
        }
        $landed += $entry
    }
    if ($unresolved.Count) {
        throw ("Undo stopped before moving anything; journal left " +
            "as-is at $JournalPath (NOT marked undone). Unresolved: " +
            ($unresolved -join '; ') +
            '. Inspect those paths yourself, then re-run undo.')
    }
    if ($landed.Count -eq 0) {
        Write-Host 'Nothing landed from this journal (dry-run, skipped, or already back in place); nothing to undo.'
        return
    }
    [array]::Reverse($landed)
    $restored = 0
    Write-WTProgress -Done 0 -Total @($landed).Count `
        -Stage 'Undoing from the journal'
    foreach ($entry in $landed) {
        Write-WTProgress -Done $restored -Total @($landed).Count `
            -Current ([string]$entry.to) -Stage 'Moving files back'
        $current = [string]$entry.to
        $original = [string]$entry.from
        # Re-check identity + absence immediately before the move.
        if (-not (Test-Path -LiteralPath $current -PathType Leaf)) {
            throw "Undo stopped: $current vanished during undo. Journal left as-is at $JournalPath."
        }
        $sizeBytes = Get-WTOpt $entry 'size_bytes' $null
        if ($null -ne $sizeBytes -and
                [long](Get-Item -LiteralPath $current).Length -ne
                    [long]$sizeBytes) {
            throw "Undo stopped: $current size no longer matches the journal; refusing to move a different file. Journal left as-is at $JournalPath."
        }
        if (Test-Path -LiteralPath $original) {
            throw "Cannot restore '$original': something already exists there and undo never overwrites. Move that file aside, then re-run undo. Stopped; journal left as-is at $JournalPath."
        }
        $originalDir = Split-Path $original -Parent
        if ($originalDir -and -not (Test-Path $originalDir)) {
            New-Item -ItemType Directory -Path $originalDir -Force | Out-Null
        }
        if (Test-Path -LiteralPath $original) {
            throw "Cannot restore '$original': it appeared during undo and undo never overwrites. Stopped; journal left as-is at $JournalPath."
        }
        Move-Item -LiteralPath $current -Destination $original `
            -ErrorAction Stop
        if (-not (Test-Path -LiteralPath $original -PathType Leaf)) {
            throw "Restore did not verify: $original missing after move back. Stopped; journal left as-is at $JournalPath."
        }
        if ($null -ne $sizeBytes -and
                [long](Get-Item -LiteralPath $original).Length -ne
                    [long]$sizeBytes) {
            throw "Restore did not verify (size): $original. Stopped; journal left as-is at $JournalPath."
        }
        $entry.status = 'undone'
        $restored++
        Write-WTProgress -Done $restored -Total @($landed).Count `
            -Current $current -Stage 'Moving files back'
        Write-Host "Moved back: $current -> $original"
        Write-WTStorageJournal -Journal $journal -Path $JournalPath
    }
    $journal.applied = $false
    $journal | Add-Member -NotePropertyName status `
                   -NotePropertyValue 'undone' -Force
    $journal | Add-Member -NotePropertyName undone `
                   -NotePropertyValue $true -Force
    Write-WTStorageJournal -Journal $journal -Path $JournalPath
    Write-Host "Restored $restored file(s) from $JournalPath"
}

function Get-WTUninstallCommands {
    <# .SYNOPSIS Winget uninstall command strings for HUMAN review only.
       Generated from the apps inventory; this function executes
       nothing. Review each line yourself -- winget name matching can
       pick the wrong package when names collide, so prefer
       `winget list` IDs for anything ambiguous. #>
    param([object[]]$Apps)
    if (-not $Apps) { $Apps = @(Get-WTInstalledApps) }
    $commands = @()
    foreach ($app in $Apps) {
        $name = [string](Get-WTOpt $app 'name' '')
        if (-not $name) { continue }
        $escaped = $name -replace "'", "''"
        $commands += [pscustomobject][ordered]@{
            name = $name
            command = "winget uninstall --name '$escaped' --exact"
            note = 'review only -- not executed; verify with winget list first'
        }
    }
    @($commands)
}

# ---------------------------------------------------------------------------
# Documents organiser (v1.2.0): loose files in Documents root only.
# App-managed subfolders (game saves, app data) are never touched;
# when unsure, skip and list as skipped. Plan is pure/dry-run; apply
# goes through Invoke-WTStoragePlan (journal-first, verified undo).
# ---------------------------------------------------------------------------

function Get-WTDocumentCategory {
    <# .SYNOPSIS Fine category for Documents organisation:
       PDFs / Documents / Spreadsheets / Presentations / Images /
       Videos / Audio / Archives / Code / Installers / Other. #>
    param([Parameter(Mandatory)][string]$Path)
    $extension = $Path.Trim().TrimStart('.')
    if ($extension -match '\.') {
        $extension = ($extension -split '\.')[-1]
    }
    switch ($extension.ToLowerInvariant()) {
        'pdf' { return 'PDFs' }
        { $_ -in @('doc', 'docx', 'txt', 'md', 'rtf', 'odt', 'tex',
                   'epub') } { return 'Documents' }
        { $_ -in @('xls', 'xlsx', 'csv', 'ods', 'tsv') } {
            return 'Spreadsheets' }
        { $_ -in @('ppt', 'pptx', 'odp', 'key') } {
            return 'Presentations' }
        { $_ -in @('jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg',
                   'heic', 'tif', 'tiff') } { return 'Images' }
        { $_ -in @('mp4', 'mkv', 'avi', 'mov', 'webm', 'wmv') } {
            return 'Videos' }
        { $_ -in @('mp3', 'flac', 'wav', 'm4a', 'ogg', 'aac') } {
            return 'Audio' }
        { $_ -in @('zip', '7z', 'rar', 'tar', 'gz', 'bz2', 'xz',
                   'iso') } { return 'Archives' }
        { $_ -in @('py', 'js', 'ts', 'ps1', 'bat', 'cmd', 'sh', 'c',
                   'cpp', 'h', 'java', 'cs', 'go', 'rs', 'html',
                   'css', 'json', 'xml', 'yml', 'yaml', 'ipynb',
                   'sql') } { return 'Code' }
        { $_ -in @('exe', 'msi', 'msix', 'appx') } {
            return 'Installers' }
        default { return 'Other' }
    }
}

function Test-WTAppManagedFolder {
    <# .SYNOPSIS Reason string when a Documents subfolder looks
       app-managed (game saves, app data, config) and must be left
       alone; $null when it looks like plain user files. When in
       doubt this returns a reason: skipping is always safe. #>
    param(
        [Parameter(Mandatory)][string]$Name,
        [string[]]$SampleContents = @(),
        [string[]]$SubfolderNames = @()
    )
    $patterns = @('my games', 'saved games', '\bsaves?\b',
                  'save ?data', '\bconfig\b', 'appdata', '\.git$',
                  'node_modules', 'windowspowershell',
                  'visual studio', '\badobe\b', '^organised$',
                  '^organized$')
    foreach ($pattern in $patterns) {
        if ($Name -match $pattern) {
            return "name matches app-managed pattern ($pattern)"
        }
    }
    foreach ($item in @($SampleContents)) {
        if ($item -match '\.(sav|save|dat|cfg|ini|profile)$') {
            return "contains save/config-like file ($item)"
        }
    }
    foreach ($sub in @($SubfolderNames)) {
        if ($sub.ToLowerInvariant() -in @('saves', 'savegames',
                'config', 'settings', 'profiles')) {
            return "contains $sub subfolder"
        }
    }
    return $null
}

function Get-WTDocumentsInventory {
    <# .SYNOPSIS Read-only recursive inventory of Documents:
       totals, loose root files, category/extension/age breakdowns,
       largest subfolders with app-managed flags, duplicates within
       Documents (same-size groups hashed; report only). Contains
       file names -- review before sharing. #>
    param(
        [string]$Path = [Environment]::GetFolderPath('MyDocuments'),
        [int]$MaxFiles = 100000
    )
    if (-not $Path -or -not (Test-Path -LiteralPath $Path `
            -PathType Container)) {
        throw "Documents folder not found: $Path"
    }
    $now = Get-Date
    $loose = @(); $byCategory = @{}; $byExtension = @{}
    $ageBands = [ordered]@{ 'under_30d' = 0; '30_180d' = 0
                            '180_365d' = 0; 'over_365d' = 0 }
    $subfolderStats = @{}; $sizeGroups = @{}
    $totalFiles = 0; $totalBytes = 0.0; $truncated = $false
    $stack = New-Object System.Collections.ArrayList
    [void]$stack.Add([pscustomobject]@{ Path = $Path; Depth = 0
                                        Top = $null })
    while ($stack.Count -gt 0) {
        $current = $stack[$stack.Count - 1]
        $stack.RemoveAt($stack.Count - 1)
        $items = @(Get-ChildItem -LiteralPath $current.Path -Force `
                       -ErrorAction SilentlyContinue)
        foreach ($item in $items) {
            try {
                if ($item.Attributes -band
                        [System.IO.FileAttributes]::ReparsePoint) {
                    continue
                }
                if ($item.PSIsContainer) {
                    $top = if ($current.Depth -eq 0) { $item.Name }
                           else { $current.Top }
                    if ($current.Depth -eq 0 -and
                            -not $subfolderStats.ContainsKey($item.Name)) {
                        $subfolderStats[$item.Name] = [ordered]@{
                            name = $item.Name; path = $item.FullName
                            files = 0; bytes = 0.0
                            sample_contents = @()
                            subfolder_names = @()
                        }
                    } elseif ($current.Depth -eq 1 -and $current.Top) {
                        $subfolderStats[$current.Top].subfolder_names +=
                            $item.Name
                    }
                    if ($current.Depth -lt 12) {
                        [void]$stack.Add([pscustomobject]@{
                            Path = $item.FullName
                            Depth = $current.Depth + 1; Top = $top })
                    }
                    continue
                }
                $totalFiles++; $totalBytes += $item.Length
                if ($totalFiles -ge $MaxFiles) {
                    $truncated = $true; break
                }
                $ageDays = [int]($now - $item.LastWriteTime).TotalDays
                if ($ageDays -lt 30) { $ageBands['under_30d']++ }
                elseif ($ageDays -lt 180) { $ageBands['30_180d']++ }
                elseif ($ageDays -lt 365) { $ageBands['180_365d']++ }
                else { $ageBands['over_365d']++ }
                $ext = $item.Extension.ToLowerInvariant()
                if (-not $byExtension.ContainsKey($ext)) {
                    $byExtension[$ext] = [ordered]@{ files = 0
                                                     bytes = 0.0 }
                }
                $byExtension[$ext].files++
                $byExtension[$ext].bytes += $item.Length
                if ($item.Length -gt 0) {
                    $key = [string]$item.Length
                    if (-not $sizeGroups.ContainsKey($key)) {
                        $sizeGroups[$key] = @()
                    }
                    $sizeGroups[$key] += $item.FullName
                }
                if ($current.Depth -eq 0) {
                    $category = Get-WTDocumentCategory $item.Name
                    if (-not $byCategory.ContainsKey($category)) {
                        $byCategory[$category] = [ordered]@{
                            files = 0; bytes = 0.0 }
                    }
                    $byCategory[$category].files++
                    $byCategory[$category].bytes += $item.Length
                    $loose += [ordered]@{
                        name = $item.Name; path = $item.FullName
                        size_mb = [math]::Round($item.Length / 1MB, 2)
                        category = $category; extension = $ext
                        age_days = $ageDays
                        last_write_time = $item.LastWriteTime.ToString('o')
                        skip_reason = Get-WTOrganiserSkipReason $item.Name
                    }
                } elseif ($current.Top -and
                        $subfolderStats.ContainsKey($current.Top)) {
                    $stat = $subfolderStats[$current.Top]
                    $stat.files++; $stat.bytes += $item.Length
                    if ($stat.sample_contents.Count -lt 20) {
                        $stat.sample_contents += $item.Name
                    }
                }
            } catch { continue }
        }
        if ($truncated) { break }
    }
    $subfolders = @()
    foreach ($stat in $subfolderStats.Values) {
        $reason = Test-WTAppManagedFolder -Name $stat.name `
            -SampleContents @($stat.sample_contents) `
            -SubfolderNames @($stat.subfolder_names)
        $subfolders += [ordered]@{
            name = $stat.name; path = $stat.path
            files = $stat.files
            size_mb = [math]::Round($stat.bytes / 1MB, 1)
            app_managed = [bool]$reason; skip_reason = $reason
            sample_contents = @($stat.sample_contents)
            subfolder_names = @($stat.subfolder_names)
        }
    }
    $subfolders = @($subfolders | Sort-Object { $_.size_mb } -Descending)
    # Duplicates within Documents: hash same-size groups only.
    $duplicates = @()
    foreach ($key in $sizeGroups.Keys) {
        $paths = @($sizeGroups[$key])
        if ($paths.Count -lt 2) { continue }
        $byHash = @{}
        foreach ($candidate in $paths) {
            try {
                $hash = (Get-FileHash -LiteralPath $candidate `
                             -Algorithm SHA256 -ErrorAction Stop).Hash
            } catch { continue }
            if (-not $byHash.ContainsKey($hash)) {
                $byHash[$hash] = @()
            }
            $byHash[$hash] += $candidate
        }
        foreach ($hash in $byHash.Keys) {
            if (@($byHash[$hash]).Count -ge 2) {
                $duplicates += [ordered]@{
                    hash = $hash
                    size_mb = [math]::Round([double]$key / 1MB, 2)
                    paths = @($byHash[$hash])
                }
            }
        }
    }
    $categoryOut = [ordered]@{}
    foreach ($cat in $byCategory.Keys) {
        $categoryOut[$cat] = [ordered]@{
            files = $byCategory[$cat].files
            size_mb = [math]::Round($byCategory[$cat].bytes / 1MB, 1)
        }
    }
    $extensionOut = [ordered]@{}
    foreach ($ext in ($byExtension.Keys |
            Sort-Object { $byExtension[$_].bytes } -Descending |
            Select-Object -First 20)) {
        $extensionOut[$ext] = [ordered]@{
            files = $byExtension[$ext].files
            size_mb = [math]::Round($byExtension[$ext].bytes / 1MB, 1)
        }
    }
    [ordered]@{
        root = $Path; total_files = $totalFiles
        total_mb = [math]::Round($totalBytes / 1MB, 1)
        truncated = $truncated
        loose_files = @($loose)
        skipped_loose_files = @($loose | Where-Object {
            $_.skip_reason } | ForEach-Object {
            [ordered]@{ name = $_.name; path = $_.path
                        reason = $_.skip_reason } })
        by_category = $categoryOut
        by_extension = $extensionOut
        age_bands = $ageBands
        subfolders = @($subfolders)
        largest_subfolders = @($subfolders | Select-Object -First 10)
        skipped_folders = @($subfolders |
            Where-Object { $_.app_managed })
        duplicates = @($duplicates)
        privacy_note = 'Inventory contains file names and paths. Review before sharing.'
    }
}

function Get-WTDocumentsPlan {
    <# .SYNOPSIS Pure plan: loose Documents-root files (plus,
       optionally, loose files in ONE named non-app-managed
       subfolder) -> Documents\Organised\<Category>\<Year>\.
       Never overwrites (collisions get -1/-2), never touches
       app-managed folders, system files or the Organised tree.
       Apply with Invoke-WTStoragePlan (journal-first, undoable). #>
    param(
        [Parameter(Mandatory)]$Inventory,
        [string]$IncludeSubfolder,
        [string]$OrganisedRoot
    )
    $root = [string](Get-WTOpt $Inventory 'root' '')
    if (-not $OrganisedRoot) {
        $OrganisedRoot = Join-Path $root 'Organised'
    }
    $files = @(@(Get-WTOpt $Inventory 'loose_files' @()))
    $skipped = @()
    if ($IncludeSubfolder) {
        $folder = @(Get-WTOpt $Inventory 'subfolders' @() |
            Where-Object { $_.name -eq $IncludeSubfolder } |
            Select-Object -First 1)
        if (-not $folder) {
            $skipped += [ordered]@{ name = $IncludeSubfolder
                reason = 'subfolder not in inventory' }
        } elseif ($folder.app_managed) {
            $skipped += [ordered]@{ name = $IncludeSubfolder
                reason = [string]$folder.skip_reason }
        } else {
            $subFiles = Get-WTOpt $Inventory 'subfolder_files' $null
            if ($subFiles) {
                $files += @(Get-WTOpt $subFiles $IncludeSubfolder @())
            }
        }
    }
    $plan = @(); $used = @{}
    foreach ($file in $files) {
        $from = [string](Get-WTOpt $file 'path' '')
        $name = [string](Get-WTOpt $file 'name' '')
        if (-not $name -and $from) {
            $name = @((ConvertTo-WTStorageNormalPath $from) -split '\\')[-1]
        }
        if (-not $from) { continue }
        $skipReason = Get-WTOrganiserSkipReason $name
        if ($skipReason) {
            $skipped += [ordered]@{ name = $name
                reason = $skipReason }
            continue
        }
        if ($from -match '\\Organised\\') { continue }
        if (-not (Test-WTPathAllowedForMove $from)) {
            $skipped += [ordered]@{ name = $name
                reason = 'outside user profile or system path' }
            continue
        }
        $category = [string](Get-WTOpt $file 'category' '')
        if (-not $category) {
            $category = Get-WTDocumentCategory $name
        }
        $year = (Get-Date).Year
        $lastWrite = Get-WTOpt $file 'last_write_time' $null
        $ageDays = Get-WTOpt $file 'age_days' $null
        if ($lastWrite) {
            try { $year = ([datetime]$lastWrite).Year } catch { }
        } elseif ($null -ne $ageDays) {
            $year = (Get-Date).AddDays(-[double]$ageDays).Year
        }
        $destDir = Join-Path (Join-Path $OrganisedRoot $category) `
            ([string]$year)
        $dest = Join-Path $destDir $name
        if ($used.ContainsKey($dest.ToLowerInvariant()) -or
                (Test-Path -LiteralPath $dest)) {
            $base = [System.IO.Path]::GetFileNameWithoutExtension($name)
            $ext = [System.IO.Path]::GetExtension($name)
            for ($i = 1; $i -lt 1000; $i++) {
                $candidate = Join-Path $destDir ("{0}-{1}{2}" -f `
                    $base, $i, $ext)
                if (-not $used.ContainsKey(
                        $candidate.ToLowerInvariant()) -and
                        -not (Test-Path -LiteralPath $candidate)) {
                    $dest = $candidate; break
                }
            }
        }
        $used[$dest.ToLowerInvariant()] = $true
        $plan += [pscustomobject][ordered]@{
            action = 'move'; from = $from; to = $dest
            size_mb = Get-WTOpt $file 'size_mb' $null
            reason = "loose file in Documents root; filed under $category/$year"
        }
    }
    [pscustomobject]@{
        plan = @($plan); skipped = @($skipped)
        count = @($plan).Count
    }
}

function Export-WTDocumentsPlan {
    <# .SYNOPSIS Write inventory + plan to readable review files
       (CSV + TXT + JSON) so a human can review BEFORE applying.
       Contains file names: review before sharing. #>
    param(
        [Parameter(Mandatory)]$Inventory,
        [Parameter(Mandatory)]$PlanResult,
        [string]$OutDir = (Join-Path (Get-WTPath 'data') '')
    )
    if (-not (Test-Path $OutDir)) {
        New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    }
    $plan = @($PlanResult.plan)
    $csvPath = Join-Path $OutDir 'documents-plan.csv'
    $txtPath = Join-Path $OutDir 'documents-plan.txt'
    $jsonPath = Join-Path $OutDir 'documents-inventory.json'
    $plan | Select-Object action, from, to, size_mb, reason |
        Export-Csv -LiteralPath $csvPath -NoTypeInformation `
            -Encoding UTF8
    $lines = @(
        'Documents organisation plan (DRY-RUN -- nothing moved yet)',
        'Contains file names: review before sharing.',
        ("{0} loose file(s) would move into Organised\<Category>\<Year>\" -f $plan.Count),
        ''
    )
    foreach ($entry in $plan) {
        $lines += ("{0}  ->  {1}  ({2} MB)" -f $entry.from,
                   $entry.to, $entry.size_mb)
    }
    if (@($PlanResult.skipped).Count -gt 0) {
        $lines += ''; $lines += 'Skipped (left alone):'
        foreach ($skip in @($PlanResult.skipped)) {
            $lines += ("  {0}: {1}" -f $skip.name, $skip.reason)
        }
    }
    $lines += ''
    $lines += 'Apply only after review: Invoke-WTStoragePlan -Plan $planResult.plan -Apply'
    $lines += 'Undo afterwards with the journal path it prints.'
    $lines | Set-Content -LiteralPath $txtPath -Encoding UTF8
    $Inventory | ConvertTo-Json -Depth 8 |
        Set-Content -LiteralPath $jsonPath -Encoding UTF8
    [pscustomobject]@{ csv = $csvPath; txt = $txtPath; json = $jsonPath }
}

# ---------------------------------------------------------------------------
# Drive organiser (v1.3.0): loose files in a drive/folder ROOT only.
# SAFETY: subfolders are inventoried (size/count/app-managed flags)
# and skipped -- never planned inside installed app/game folders
# (SteamLibrary, Epic, launchers), system folders ($RECYCLE.BIN,
# System Volume Information, Recovery) or any subfolder by default.
# One named plain subfolder may opt in; app-managed is refused even
# when named. Apply reuses Invoke-WTStoragePlan with explicit
# -AllowedSourceRoots/-AllowedDestinationRoots, journal-first, undo.
# ---------------------------------------------------------------------------

function Test-WTSystemOrAppFolderName {
    <# .SYNOPSIS Reason string when a folder name is system/app/game
       managed and must never be organised inside; else $null. #>
    param([Parameter(Mandatory)][string]$Name)
    $lower = $Name.ToLowerInvariant()
    $exact = @('$recycle.bin', 'system volume information',
               'recovery', 'steamlibrary', 'steam', 'epic games',
               'epicgames', 'program files', 'program files (x86)',
               'windowsapps', 'xboxgames', 'gog games', 'gog galaxy',
               'origin games', 'ea games', 'riot games', 'battle.net',
               'ubisoft', 'ubisoft game launcher', 'rockstar games',
               'organised', 'organized', '.git', 'node_modules',
               'windows', 'programdata', 'users', 'perflogs',
               'msocache', 'found.000')
    if ($lower -in $exact) {
        return "system/app/game folder name ($Name)"
    }
    foreach ($pattern in @('steam', 'epic games', 'game launcher',
                           '\\bgames? library\\b')) {
        if ($lower -match $pattern) {
            return "name matches app/game pattern ($pattern)"
        }
    }
    return $null
}

function Test-WTPathInSystemOrAppFolder {
    <# .SYNOPSIS $true when any path segment is a system/app/game
       folder. Used as a hard refusal even for explicit drive roots.
       The standard profile container (C:\Users\<name>\...) is NOT a
       system folder for this check: 'users' is in the folder-name
       blocklist for top-level drive folders, but every profile path
       contains it, so the profile prefix is stripped first (v1.3.1
       CI fix -- without this, every profile source was refused).
       -AllowOrganised exempts only the 'organised'/'organized'
       segment: the drive organiser blocks it so it never
       re-organises its own output, but the duplicate finder
       (v1.4.0) legitimately quarantines extra copies OUT of the
       organised tree. Every other managed name still refuses. #>
    param(
        [string]$Path,
        [string]$UserProfileRoot = $env:USERPROFILE,
        [switch]$AllowOrganised
    )
    if (-not $Path) { return $true }
    $normal = ConvertTo-WTStorageNormalPath $Path
    if ($UserProfileRoot -and
            (Test-WTPathUnderRoot $normal $UserProfileRoot)) {
        $profileNormal = (ConvertTo-WTStorageNormalPath `
            $UserProfileRoot).TrimEnd('\')
        $normal = $normal.Substring($profileNormal.Length).TrimStart('\')
    }
    $segments = @($normal -split '\\' |
        Where-Object { $_ -and $_ -notmatch '^[A-Za-z]:$' })
    # Fallback when no profile root is known (tests, other machines):
    # <drive>:\Users\<name>\<...> is the standard profile shape, so
    # skip the container + account segments. A bare D:\Users\file
    # (no account segment) is still refused.
    if ($segments.Count -ge 3 -and
            $segments[0].ToLowerInvariant() -eq 'users') {
        $segments = @($segments[2..($segments.Count - 1)])
    }
    # Last segment is the file name; check folder segments only.
    if ($segments.Count -gt 1) {
        foreach ($segment in $segments[0..($segments.Count - 2)]) {
            if ($AllowOrganised -and
                    $segment.ToLowerInvariant() -in
                    @('organised', 'organized')) { continue }
            if (Test-WTSystemOrAppFolderName $segment) { return $true }
        }
    }
    return $false
}

function Test-WTDriveFolderManaged {
    <# .SYNOPSIS Reason a top-level drive folder is left alone:
       system/game name, app-managed contents, or a launcher .exe
       alongside data subfolders (installed-app shape). #>
    param(
        [Parameter(Mandatory)][string]$Name,
        [string[]]$SampleContents = @(),
        [string[]]$SubfolderNames = @()
    )
    $reason = Test-WTSystemOrAppFolderName $Name
    if ($reason) { return $reason }
    $reason = Test-WTAppManagedFolder -Name $Name `
        -SampleContents $SampleContents `
        -SubfolderNames $SubfolderNames
    if ($reason) { return $reason }
    $hasExe = @($SampleContents | Where-Object {
        $_ -match '\.exe$' }).Count -gt 0
    $dataDirs = @($SubfolderNames | Where-Object {
        $_.ToLowerInvariant() -in @('binaries', 'content', 'engine',
            'data', 'assets', 'steamapps', 'common', 'paks') })
    if ($hasExe -and $dataDirs.Count -gt 0) {
        return 'installed-app shape (launcher .exe + data subfolders)'
    }
    if (@($SubfolderNames | Where-Object {
            $_.ToLowerInvariant() -eq 'steamapps' }).Count -gt 0) {
        return 'contains steamapps (Steam library)'
    }
    return $null
}

function Get-WTDriveInventory {
    <# .SYNOPSIS Read-only inventory of a drive/folder root: loose
       root files by category/age/size, top-level folders with
       size/count + app-managed flags, largest loose files.
       Subfolders are measured, never entered by the plan.
       Contains file names -- review before sharing. #>
    param(
        [string]$Root = 'D:\',
        [int]$MaxFilesPerFolder = 100000
    )
    if (-not $Root -or -not (Test-Path -LiteralPath $Root `
            -PathType Container)) {
        throw "Drive/folder root not found: $Root"
    }
    $normalRoot = ConvertTo-WTStorageNormalPath $Root
    if ($normalRoot -match '^[A-Za-z]:\\(windows|program files|programdata)(\\|$)') {
        throw "Refusing to inventory a system folder as a root: $Root"
    }
    $now = Get-Date
    $loose = @(); $byCategory = @{}
    $ageBands = [ordered]@{ 'under_30d' = 0; '30_180d' = 0
                            '180_365d' = 0; 'over_365d' = 0 }
    $folders = @()
    $items = @(Get-ChildItem -LiteralPath $Root -Force `
                   -ErrorAction SilentlyContinue)
    foreach ($item in $items) {
        try {
            if ($item.Attributes -band
                    [System.IO.FileAttributes]::ReparsePoint) {
                continue
            }
            if ($item.PSIsContainer) {
                $sample = @(); $subNames = @()
                $children = @(Get-ChildItem -LiteralPath $item.FullName `
                    -Force -ErrorAction SilentlyContinue |
                    Select-Object -First 50)
                foreach ($child in $children) {
                    if ($child.PSIsContainer) {
                        $subNames += $child.Name
                    } else { $sample += $child.Name }
                }
                $reason = Test-WTDriveFolderManaged -Name $item.Name `
                    -SampleContents $sample -SubfolderNames $subNames
                $systemFolder = [bool](
                    Test-WTSystemOrAppFolderName $item.Name)
                $measure = if ($systemFolder) {
                    [pscustomobject]@{ Bytes = 0.0; Files = 0
                                       Truncated = $false }
                } else {
                    Get-WTFolderMeasure -Path $item.FullName `
                        -MaxFiles $MaxFilesPerFolder -NoCandidates
                }
                $folders += [ordered]@{
                    name = $item.Name; path = $item.FullName
                    files = $measure.Files
                    size_mb = [math]::Round($measure.Bytes / 1MB, 1)
                    truncated = [bool]$measure.Truncated
                    app_managed = [bool]$reason
                    skip_reason = $reason
                    sample_contents = @($sample | Select-Object -First 10)
                    subfolder_names = @($subNames | Select-Object -First 20)
                }
                continue
            }
            $category = Get-WTDocumentCategory $item.Name
            $ageDays = [int]($now - $item.LastWriteTime).TotalDays
            if ($ageDays -lt 30) { $ageBands['under_30d']++ }
            elseif ($ageDays -lt 180) { $ageBands['30_180d']++ }
            elseif ($ageDays -lt 365) { $ageBands['180_365d']++ }
            else { $ageBands['over_365d']++ }
            if (-not $byCategory.ContainsKey($category)) {
                $byCategory[$category] = [ordered]@{
                    files = 0; size_mb = 0.0 }
            }
            $byCategory[$category].files++
            $byCategory[$category].size_mb += $item.Length / 1MB
            $loose += [ordered]@{
                name = $item.Name; path = $item.FullName
                category = $category
                size_mb = [math]::Round($item.Length / 1MB, 2)
                age_days = $ageDays
                last_write_time = $item.LastWriteTime.ToString('o')
                read_only = [bool]$item.IsReadOnly
                skip_reason = Get-WTOrganiserSkipReason $item.Name
            }
        } catch { continue }
    }
    foreach ($cat in @($byCategory.Keys)) {
        $byCategory[$cat].size_mb = [math]::Round(
            $byCategory[$cat].size_mb, 1)
    }
    $folders = @($folders | Sort-Object { -$_.size_mb })
    $largest = @($loose | Sort-Object { -$_.size_mb } |
        Select-Object -First 20)
    # Loose files of a named plain subfolder, for opt-in planning.
    $subfolderFiles = @{}
    foreach ($folder in $folders) {
        if ($folder.app_managed) { continue }
        $files = @()
        foreach ($item in @(Get-ChildItem -LiteralPath $folder.path `
                -Force -File -ErrorAction SilentlyContinue)) {
            $files += [ordered]@{
                name = $item.Name; path = $item.FullName
                category = Get-WTDocumentCategory $item.Name
                size_mb = [math]::Round($item.Length / 1MB, 2)
                age_days = [int]($now - $item.LastWriteTime).TotalDays
                last_write_time = $item.LastWriteTime.ToString('o')
                read_only = [bool]$item.IsReadOnly
                skip_reason = Get-WTOrganiserSkipReason $item.Name
            }
        }
        $subfolderFiles[$folder.name] = @($files)
    }
    [pscustomobject][ordered]@{
        root = $normalRoot
        loose_files = @($loose)
        skipped_loose_files = @($loose | Where-Object {
            $_.skip_reason } | ForEach-Object {
            [ordered]@{ name = $_.name; path = $_.path
                        reason = $_.skip_reason } })
        loose_count = @($loose).Count
        by_category = $byCategory
        age_bands = $ageBands
        largest_loose_files = $largest
        folders = $folders
        subfolders = $folders
        subfolder_files = $subfolderFiles
        privacy_note = 'Inventory and plan contain file names and paths. Review before sharing.'
    }
}

function Get-WTDrivePlan {
    <# .SYNOPSIS Pure plan: loose ROOT files only ->
       <Root>\Organised\<Category>\<Year>\. Subfolders are never
       planned by default; one named plain subfolder may opt in and
       app/game/system folders are refused even when named. Never
       overwrites. Apply via Invoke-WTStoragePlan with explicit
       -AllowedSourceRoots/-AllowedDestinationRoots. #>
    param(
        [Parameter(Mandatory)]$Inventory,
        [string]$IncludeSubfolder,
        [string]$OrganisedRoot
    )
    $root = [string](Get-WTOpt $Inventory 'root' '')
    if (-not $OrganisedRoot) {
        $OrganisedRoot = Join-Path $root 'Organised'
    }
    $files = @(@(Get-WTOpt $Inventory 'loose_files' @()))
    $skipped = @()
    if ($IncludeSubfolder) {
        $folder = @(Get-WTOpt $Inventory 'folders' @() |
            Where-Object { $_.name -eq $IncludeSubfolder } |
            Select-Object -First 1)
        if (-not $folder) {
            $skipped += [ordered]@{ name = $IncludeSubfolder
                reason = 'subfolder not in inventory' }
        } elseif ($folder.app_managed -or
                (Test-WTSystemOrAppFolderName $IncludeSubfolder)) {
            $skipped += [ordered]@{ name = $IncludeSubfolder
                reason = [string]$folder.skip_reason }
        } else {
            $subFiles = Get-WTOpt $Inventory 'subfolder_files' $null
            if ($subFiles) {
                $files += @(Get-WTOpt $subFiles $IncludeSubfolder @())
            }
        }
    }
    $plan = @(); $used = @{}
    foreach ($file in $files) {
        $from = [string](Get-WTOpt $file 'path' '')
        $name = [string](Get-WTOpt $file 'name' '')
        if (-not $name -and $from) {
            $name = @((ConvertTo-WTStorageNormalPath $from) -split '\\')[-1]
        }
        if (-not $from) { continue }
        $skipReason = Get-WTOrganiserSkipReason $name
        if ($skipReason) {
            $skipped += [ordered]@{ name = $name
                reason = $skipReason }
            continue
        }
        if ($from -match '\\Organised\\') { continue }
        # Root-only rule: parent must be the root itself, or the one
        # opted-in plain subfolder. Anything deeper is refused.
        $parent = Split-Path (ConvertTo-WTStorageNormalPath $from) -Parent
        $allowedParents = @((ConvertTo-WTStorageNormalPath $root))
        if ($IncludeSubfolder) {
            $allowedParents += (Join-Path $root $IncludeSubfolder)
        }
        if ($parent.ToLowerInvariant() -notin
                @($allowedParents | ForEach-Object {
                    (ConvertTo-WTStorageNormalPath $_).ToLowerInvariant() })) {
            $skipped += [ordered]@{ name = $name
                reason = 'not a loose root file; subfolders are never planned' }
            continue
        }
        if (Test-WTPathInSystemOrAppFolder $from `
                -UserProfileRoot $root) {
            $skipped += [ordered]@{ name = $name
                reason = 'inside system/app/game folder; refused' }
            continue
        }
        $category = [string](Get-WTOpt $file 'category' '')
        if (-not $category) {
            $category = Get-WTDocumentCategory $name
        }
        $year = (Get-Date).Year
        $lastWrite = Get-WTOpt $file 'last_write_time' $null
        $ageDays = Get-WTOpt $file 'age_days' $null
        if ($lastWrite) {
            try { $year = ([datetime]$lastWrite).Year } catch { }
        } elseif ($null -ne $ageDays) {
            $year = (Get-Date).AddDays(-[double]$ageDays).Year
        }
        $destDir = Join-Path (Join-Path $OrganisedRoot $category) `
            ([string]$year)
        $dest = Join-Path $destDir $name
        if ($used.ContainsKey($dest.ToLowerInvariant()) -or
                (Test-Path -LiteralPath $dest)) {
            $base = [System.IO.Path]::GetFileNameWithoutExtension($name)
            $ext = [System.IO.Path]::GetExtension($name)
            for ($i = 1; $i -lt 1000; $i++) {
                $candidate = Join-Path $destDir ("{0}-{1}{2}" -f `
                    $base, $i, $ext)
                if (-not $used.ContainsKey(
                        $candidate.ToLowerInvariant()) -and
                        -not (Test-Path -LiteralPath $candidate)) {
                    $dest = $candidate; break
                }
            }
        }
        $used[$dest.ToLowerInvariant()] = $true
        $plan += [pscustomobject][ordered]@{
            action = 'move'; from = $from; to = $dest
            size_mb = Get-WTOpt $file 'size_mb' $null
            reason = "loose file in drive root; filed under $category/$year"
        }
    }
    [pscustomobject]@{
        plan = @($plan); skipped = @($skipped)
        count = @($plan).Count; root = $root
        organised_root = $OrganisedRoot
    }
}

function Export-WTDrivePlan {
    <# .SYNOPSIS Write drive inventory + plan review files
       (TXT + CSV + JSON). Contains file names: review first. #>
    param(
        [Parameter(Mandatory)]$Inventory,
        [Parameter(Mandatory)]$PlanResult,
        [string]$OutDir = (Join-Path (Get-WTPath 'data') '')
    )
    if (-not (Test-Path $OutDir)) {
        New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    }
    $plan = @($PlanResult.plan)
    $csvPath = Join-Path $OutDir 'drive-plan.csv'
    $txtPath = Join-Path $OutDir 'drive-plan.txt'
    $jsonPath = Join-Path $OutDir 'drive-inventory.json'
    $plan | Select-Object action, from, to, size_mb, reason |
        Export-Csv -LiteralPath $csvPath -NoTypeInformation `
            -Encoding UTF8
    $root = [string](Get-WTOpt $Inventory 'root' '')
    $lines = @(
        'Drive organisation plan (DRY-RUN -- nothing moved yet)',
        "Root: $root",
        'Contains file names: review before sharing.',
        'Loose ROOT files only. Subfolders (games/apps/system) are',
        'listed below and left completely alone.',
        ("{0} loose file(s) would move into Organised\<Category>\<Year>\" -f $plan.Count),
        ''
    )
    foreach ($entry in $plan) {
        $lines += ("{0}  ->  {1}  ({2} MB)" -f $entry.from,
                   $entry.to, $entry.size_mb)
    }
    $lines += ''
    $lines += 'Top-level folders (left alone):'
    foreach ($folder in @(Get-WTOpt $Inventory 'folders' @())) {
        $note = if ($folder.app_managed) {
            " [skipped: $($folder.skip_reason)]" } else { '' }
        $lines += ("  {0}: {1} files, {2} MB{3}" -f $folder.name,
                   $folder.files, $folder.size_mb, $note)
    }
    if (@($PlanResult.skipped).Count -gt 0) {
        $lines += ''; $lines += 'Skipped (left alone):'
        foreach ($skip in @($PlanResult.skipped)) {
            $lines += ("  {0}: {1}" -f $skip.name, $skip.reason)
        }
    }
    $lines += ''
    $lines += 'Apply only after review (journal-first, undoable):'
    $lines += "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots $(ConvertTo-WTQuotedArgument $root) -AllowedDestinationRoots $(ConvertTo-WTQuotedArgument ($root + '\Organised'))          # dry-run"
    $lines += "  Invoke-WTStoragePlan -Plan `$planResult.plan -AllowedSourceRoots $(ConvertTo-WTQuotedArgument $root) -AllowedDestinationRoots $(ConvertTo-WTQuotedArgument ($root + '\Organised')) -Apply   # journal + move"
    $lines += 'Undo afterwards with the journal path it prints.'
    $lines | Set-Content -LiteralPath $txtPath -Encoding UTF8
    $Inventory | ConvertTo-Json -Depth 8 |
        Set-Content -LiteralPath $jsonPath -Encoding UTF8
    [pscustomobject]@{ csv = $csvPath; txt = $txtPath; json = $jsonPath }
}
