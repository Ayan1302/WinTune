# Boot + startup

Measure first: how long does this machine actually take to boot,
what does Windows itself blame when a boot degrades, and which
logon apps are convenience rather than necessity?

## Quick start (beginner)

```powershell
cd C:\tools\WinTune2
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-boot.ps1
```

This is **read-only**: it disables nothing. It writes
`data\boot-results.txt` (human report) and `data\boot-audit.json`
(machine-readable). Review before sharing — startup app names and
paths are in there.

**Admin tip:** the real boot-duration history lives in the
`Microsoft-Windows-Diagnostics-Performance/Operational` event log
(event 100 = boot summary, 101–110 = named degradation culprits),
which often needs an administrator shell to read. Without admin
the report says so honestly and still inventories startup apps.

## What the audit measures

- **Last boot + uptime**, from the OS itself.
- **Boot duration history** (latest + median) and the culprits
  Windows named for slow boots, when the log is readable.
- **Fast Startup** state (`HiberbootEnabled`), reported with its
  trade-offs and never flipped: it hibernates the kernel session
  at shutdown for a faster cold boot, but dual-boot systems can
  see filesystem inconsistency, some driver/update flows want a
  real shutdown, and Restart always does a full boot anyway.
- **Startup inventory**: Run keys (user/machine/32-bit), Startup
  folders, and non-Microsoft logon scheduled tasks — each with
  source, enabled state (honouring Task Manager's
  StartupApproved), whether it is running now, and its resident
  RAM if so.

## Verdicts

| Verdict | Meaning |
|---|---|
| `protected` | Security/OS component. Never recommended against, enforced in code. |
| `caution` | Sync clients (OneDrive…), vendor panels tied to hardware features (Lenovo Vantage…), password managers, VPNs, backup agents. Disabling has side effects; your call, never auto-planned. |
| `disable-candidate` | Launchers/chat/music/clip apps (Steam, Discord, Spotify, Riot, Medal, Wallpaper Engine…) and prelaunchers. Autostart is convenience; launching manually loses nothing. |
| `delay-candidate` | Updaters/helpers. Occasionally useful; no need to fight for disk in the first minute. |
| `leave` | Essential/driver-hardware. Runs the OS or your hardware. |
| `investigate` | Unknown. Identify publisher/purpose first; unknown is not a synonym for bloat. |

Recommendations rank by resident RAM. **Per-app seconds saved is
an estimate**: logon apps launch in parallel, mostly after the
desktop is usable, so the real cost is first-minute contention
(disk/CPU/network checks), not a serial sum of load times. On a
healthy NVMe laptop, trimming launchers makes the first minute
calmer; it will not halve boot time, and anyone promising that
is selling something.

## Applying (only after review)

```powershell
. .\lib\Boot.ps1
$audit = Get-WTBootAudit
$plan  = Get-WTBootPlan -Audit $audit
Invoke-WTProcessReductionPlan -Plan $plan          # dry-run
Invoke-WTProcessReductionPlan -Plan $plan -Apply   # journal + apply
Undo-WTProcessReduction -JournalPath '<path printed by apply>'
```

Apply reuses the process module's journal-first machinery: the
exact Run value is journalled before removal, removal is verified
by re-reading, and undo restores the value exactly (refusing to
overwrite a different value you added since). Startup-folder and
scheduled-task entries become guidance only — WinTune does not
delete shortcuts or tasks. Prefer each app's own autostart
setting where one exists (the plan prints it); it survives
updates and the app will not re-add itself.

**Windows services are never touched.** There is no
service-changing code path in the boot module, and a static test
keeps it that way.

## Myths

`python -m wintune_next boot-myths` — registry cleaners, disabling
all services, boot-booster apps, Fast Startup folklore, msconfig
processor/memory checkboxes, and the serial-sum fallacy.

Python analysis of an audit file:
`python -m wintune_next boot-audit --audit data\boot-audit.json`
