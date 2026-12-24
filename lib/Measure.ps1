# WinTune: repeatable measure sample (v1.26.0). PS 5.1 + 7.
# Read-only: boot time, latest boot duration (Diagnostics-
# Performance event 100, if readable), available RAM, process
# count. Restarts nothing, changes nothing. The Python layer
# (wintune_next/measure.py) stores numbers only and compares
# medians before/after -- one boot proves nothing.

if (-not (Get-Command Get-WTRoot -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot 'Common.ps1')
}

function Get-WTMeasureSample {
    <# .SYNOPSIS One read-only measure sample as a plain object. #>
    $bootTime = $null
    $availableMb = $null
    try {
        $os = Get-CimInstance Win32_OperatingSystem `
            -ErrorAction Stop
        $bootTime = $os.LastBootUpTime.ToString('o')
        # FreePhysicalMemory is in KB.
        $availableMb = [math]::Round(
            [double]$os.FreePhysicalMemory / 1024, 0)
    } catch { }
    $bootSeconds = $null
    try {
        $event = Get-WinEvent -FilterHashtable @{
            LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'
            Id = 100
        } -MaxEvents 1 -ErrorAction Stop
        if ($event) {
            $xml = [xml]$event.ToXml()
            foreach ($data in @($xml.Event.EventData.Data)) {
                if ($data.Name -eq 'BootTime') {
                    $bootSeconds = [math]::Round(
                        [double]$data.'#text' / 1000, 1)
                }
            }
        }
    } catch { }
    $processCount = $null
    try {
        $processCount = @(Get-Process -ErrorAction Stop).Count
    } catch { }
    [pscustomobject]@{
        boot_time        = $bootTime
        boot_seconds     = $bootSeconds
        available_ram_mb = $availableMb
        process_count    = $processCount
    }
}

function Get-WTSystemInfo {
    <# .SYNOPSIS Hardware basics for the support bundle: Windows
       version/build, RAM, cores, drive free space by letter.
       No computer name, username, SSID, IP or serials -- ever. #>
    $info = [ordered]@{
        powershell_version = $PSVersionTable.PSVersion.ToString()
        cpu_cores          = [Environment]::ProcessorCount
    }
    try {
        $os = Get-CimInstance Win32_OperatingSystem `
            -ErrorAction Stop
        $info.windows_version = [string]$os.Caption
        $info.windows_build = [string]$os.BuildNumber
        $info.ram_total_mb = [math]::Round(
            [double]$os.TotalVisibleMemorySize / 1024, 0)
    } catch { }
    try {
        $info.drives = @(Get-CimInstance Win32_LogicalDisk `
            -Filter 'DriveType=3' -ErrorAction Stop |
            ForEach-Object {
                [pscustomobject]@{
                    drive   = [string]$_.DeviceID
                    free_gb = [math]::Round(
                        [double]$_.FreeSpace / 1GB, 1)
                    total_gb = [math]::Round(
                        [double]$_.Size / 1GB, 1)
                }
            })
    } catch { }
    [pscustomobject]$info
}
