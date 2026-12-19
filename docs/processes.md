# Processes guide

Why your process count is probably fine, which processes actually
matter, and how to reduce the ones that don't — safely. Same rules as
everywhere in WinTune: **measure → decide → change with undo → prove
it helped.** The goal is a machine that idles quietly and has CPU and
RAM free for what you're doing, not a small number in Task Manager.

**Privacy first:** a process census lists process names from your
machine. The results stay on your machine; read
`memory-storage-results.txt` (and `data\process-census.json`) before
sharing them with anyone.

## Why 230–270 processes is normal

Open Task Manager on a healthy modern Windows laptop — browser, chat
app and a game launcher open — and 230–270 processes is unremarkable.
Three design choices explain most of it:

- **`svchost.exe` splitting.** Windows used to pack many system
  services into a few shared host processes. Modern Windows gives
  services their own `svchost.exe` process instead, so one misbehaving
  service can't take the others down with it and each can be secured
  separately. Dozens of `svchost.exe` entries is that isolation
  working as designed; most of them are tiny and idle.
- **Browsers are multi-process.** Every tab, extension, GPU process,
  network service and utility gets its own process, so one crashed
  tab doesn't kill the browser. Twenty tabs can honestly mean 30–50
  processes — that's the browser, not bloat.
- **Electron apps are browsers in a trench coat.** Discord, Spotify,
  Teams, VS Code and friends are built on the same multi-process
  engine, so each one you leave open adds a main process plus
  renderer, GPU and helper processes. Three chat/music apps in the
  tray can be 15–25 processes between them.

**The count is not the metric.** A process that is sitting idle costs
almost nothing: near-zero CPU, a modest slice of RAM that Windows can
page out if something else needs it. 250 mostly-idle processes are
cheaper than 90 processes where one is spinning a CPU core, waking
the disk every second, or leaking memory. Judge by **idle CPU, RAM
pressure, and whether anything is misbehaving** — fan noise, battery
drain and stutter come from activity, not from the length of the
list. That is what the census measures.

## Measure first

Update, then run the one-script check (read-only — it closes, kills
and changes nothing; the storage part can take a few minutes):

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-memory-storage.ps1
```

(No git? Download the ZIP from GitHub — green **Code** button →
**Download ZIP** — unzip, and run the same two commands inside. The
script keeps its old name; it now covers memory, storage *and*
processes.)

It writes `memory-storage-results.txt`, `data\memory-audit.json`,
`data\storage-scan.json` and `data\process-census.json`. Review the
results file, then send `memory-storage-results.txt` back for
assessment.

Or run the process pieces by hand:

```powershell
. .\lib\Processes.ps1
Invoke-WTProcesses     # read-only census: count, categories, top CPU/RAM users
```

```powershell
python -m wintune_next process-audit --census data\process-census.json
```

Measure under your normal load — browser, chat and launcher open, the
way you actually use the machine — and again at idle if you want the
contrast. An idle-desktop number on its own flatters everything.

## The categories, explained

The census sorts every process into one of these buckets. The bucket
decides what, if anything, you should do about it:

- **Essential — never touch.** Windows core: `System`, `Registry`,
  `smss.exe`, `csrss.exe`, `wininit.exe`, `winlogon.exe`,
  `services.exe`, `lsass.exe`, the `svchost.exe` family, `dwm.exe`
  (draws your desktop), `explorer.exe` (taskbar and windows), and
  Defender (`MsMpEng.exe`). Killing or disabling these causes
  crashes, logoffs, a broken desktop, or no antivirus. They are not
  bloat and they are never part of a reduction plan.
- **Drivers and hardware.** GPU, audio, network, touchpad, battery
  and laptop-vendor services. They look unfamiliar but they make
  hardware work; killing them loses features or devices. The fix for
  a misbehaving one is a driver update from the vendor, not removal.
- **Your apps.** Browser, game, chat, editor, music — the things you
  opened on purpose. Yours to close when you're done with them, and
  the biggest honest lever there is (see below). Nobody needs a tool
  for this; the close button is fully reversible.
- **Helpers.** Tray icons, updaters, sync clients, game launchers,
  overlays, RGB/printer/phone companions. Each is small; together
  they are where autostart trimming pays. Usually safe to stop
  starting at sign-in — the app still works when you open it.
- **Bloat candidates.** Preinstalled trials, duplicate updaters,
  toolbars, "optimiser" suites, apps you have never opened. The
  honest fix is uninstalling or disabling autostart, once — not
  killing the process every day while the app keeps relaunching it.
- **Unknown.** A name the census can't place. Unknown does not mean
  malware, and it does not mean safe. Check before acting: in Task
  Manager → Details, right-click → **Open file location** — a real
  app lives in its own program folder with a recognisable publisher
  (right-click the file → Properties → Digital Signatures). A random
  name running from a temp folder, or anything unknown using lots of
  CPU, earns a Defender full scan (Windows Security → Virus & threat
  protection → Scan options), not a manual delete.

## A realistic target

There is no magic number, and chasing one is how machines get broken.
Realistic framing:

- **230–270 with your usual apps open is normal.** If idle CPU is low
  and nothing is hogging RAM, you are done — no reduction needed.
- **Trimming helpers might remove 10–40 processes** and a few hundred
  megabytes to a gigabyte or so of RAM, mostly by stopping tray apps
  and launchers from starting at sign-in. Worth doing for sign-in
  speed and quiet idle; it will not transform gaming performance.
- **Under ~150 usually means very little is installed** (or a
  stripped-down Windows — see myths). It is a side effect of a bare
  machine, not a goal to aim a normal one at.
- **Success looks like:** idle CPU in low single digits most of the
  time, no mystery process at the top of the list, RAM pressure fine
  under your workload (see [memory.md](memory.md)), and sign-in that
  settles quickly. Count going down is a bonus, not the proof.

## Safe reductions, ranked

1. **Trim autostart, with a journal and undo.** The reduction plan
   proposes disabling or delaying helper/bloat autostart entries —
   nothing essential, no drivers. Dry-run is the default; applying
   writes a journal *before* the first change, and one undo command
   puts every entry back exactly as it was:

   ```powershell
   . .\lib\Processes.ps1

   Get-WTProcessReductionPlan        # read the proposed plan first -- changes nothing
   Invoke-WTProcessReductionPlan     # dry-run: shows exactly what would change
   Invoke-WTProcessReductionPlan -Apply   # applies it, journal written first
   ```

   Keep the journal path the apply step prints. Changed your mind,
   or miss something?

   ```powershell
   Undo-WTProcessReduction           # restores every autostart entry from the journal
   ```

   Prefer buttons? **Settings → Apps → Startup** does the same
   toggles by hand. Either way: disable a few at a time, live with it
   for a day, re-enable anything you miss. Delaying (starting a
   helper a minute after sign-in instead of instantly) suits things
   you want running eventually but not competing with sign-in.
2. **Use each app's own settings.** This is where background
   processes actually come from, and the app's own toggle is the
   cleanest off-switch:
   - **Browser:** turn off "Continue running background apps when
     [browser] is closed" (Chrome: Settings → System; Edge: Settings
     → System and performance — also consider turning off Startup
     boost there), and enable Memory Saver / sleeping tabs so idle
     tabs release RAM.
   - **Discord:** Settings → Windows Settings → turn off "Open
     Discord" on startup if you don't need it at sign-in.
   - **Spotify:** Settings → "Open Spotify automatically after you
     log into the computer" → **No** (or minimized, if you like it
     ready).
   - **Steam:** Settings → Interface → turn off "Run Steam when my
     computer starts"; close it fully instead of minimising to tray
     when you're not playing.
   - **Updaters:** keep Windows Update, Defender and your browser
     updating automatically — that's security, not bloat. Third-party
     updaters can usually be set to check when the app opens instead
     of running all day; the app's settings page is the place.
3. **Close, don't kill, before gaming.** Browser, chat and launchers
   compete with the game for CPU and RAM. Closing them normally (so
   they save state and actually stay closed) beats killing processes,
   which apps often just restart. WinTune's Game Mode close-list
   exists for exactly this: a chosen list closed for the session and
   reopened afterwards, instead of permanent changes.
4. **Uninstall what you never use.** Bloat candidates from the census
   that you don't recognise or need: **Settings → Apps → Installed
   apps** → uninstall. One uninstall removes the process, its
   autostart entry and its updater permanently — no daily killing
   required.

## Myths, debunked

- **"Debloated Windows with 50 processes!"** Those screenshots come
  from stripped install images with services, Store, Search, update
  components and sometimes Defender ripped out, usually shown idle on
  a fresh install with nothing open. The count is real; so are the
  breakages — failed updates, broken search, games and anti-cheat
  that refuse to run, and no supported way back short of reinstalling.
  A low count bought by removing parts of Windows is not optimisation.
- **"Copy this service-disable list."** Lists copied between forums
  for a decade, aimed at services that hold a few megabytes each and
  that other features depend on. Disabling them breaks printing,
  search, updates, Bluetooth or sign-in in ways that surface weeks
  later, long after you've forgotten the list. The census shows where
  CPU and RAM actually go; it is apps and helpers, not services.
- **"Process killers / game boosters that close everything for you."**
  They kill processes indiscriminately — including things that then
  restart themselves, lose unsaved state, or were mid-update — and
  the "freed RAM" is often just cache Windows would have released
  anyway. Closing your own apps (or a close-list you chose) does the
  honest version of the same job.
- **"Kill the extra svchost.exe processes."** There are no extras;
  each hosts a service (see the splitting explanation above). Killing
  one kills that service — audio, networking, updates — and Windows
  will usually restart it anyway. If one `svchost.exe` is using real
  CPU, the census names the service inside it; fix that service's
  cause, don't shoot the host.
- **"Fewer processes = more FPS."** Idle processes don't render
  frames. What costs FPS is *activity* competing with the game: a
  browser chewing CPU, an updater scanning, a launcher downloading.
  Close active apps before gaming; leave the idle list alone.

## Prove it

Re-run `.\collect-memory-storage.ps1` after a change, under the same
workload, and compare idle CPU, the top CPU/RAM consumers, and RAM
pressure — count last, if at all. One change at a time. If the
numbers didn't move, the change didn't help: undo it
(`Undo-WTProcessReduction`, or the same Startup toggles you flipped)
and don't accumulate superstition.
