# Memory guide

What "memory optimisation" honestly means, what to actually do about a
machine that feels short on RAM, and which popular tweaks do nothing.
Same rules as everywhere in WinTune: **measure → decide → change with
undo → prove it helped.** No placebo claims — if a step can't show a
before/after difference, it isn't recommended here.

## The honest picture

- **Free RAM is wasted RAM.** Windows deliberately fills spare memory
  with cached files (standby list) so apps reopen fast. Task Manager
  showing "80% used" is normal and healthy, not a problem to fix. What
  matters is *pressure*: when the apps you're actively using don't fit,
  Windows pages to disk and everything stutters.
- **The real culprits are almost always apps, not Windows settings.**
  A browser with many tabs, chat/game launchers idling in the tray,
  updaters, and heavy autostart entries are where gigabytes actually go.
- **There is no setting that creates RAM.** Tweaks can only decide
  *which* apps get to use the RAM you have. When the honest answer is
  "your workload doesn't fit", this guide says so (see the last section).

## Measure first

Update, then run the one-script check (read-only — it applies and
deletes nothing):

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-memory-storage.ps1
```

(No git? Download the ZIP from GitHub — green **Code** button →
**Download ZIP** — unzip, and run the same two commands inside.)

It runs the memory audit and storage scan and writes
`memory-storage-results.txt`, `data\memory-audit.json` and
`data\storage-scan.json`. **Privacy:** the results include file names,
folder paths and app/process names — read the results file before
sharing it with anyone. Send `memory-storage-results.txt` back for
assessment.

Or run the pieces by hand:

```powershell
. .\lib\Memory.ps1
Invoke-WTMemory        # read-only audit: RAM, pressure, top consumers, autostart
```

```powershell
python -m wintune_next memory-audit --audit data\memory-audit.json
```

What to look for: how much RAM is installed, how much is committed vs
available under your normal workload, which processes hold the most,
and which autostart entries are heavy. Measure while doing the thing
that feels slow (game + browser + chat open), not on an idle desktop —
idle numbers flatter every machine.

## What actually helps, ranked

1. **Trim heavy autostart.** Apps that launch at sign-in and sit in the
   tray all day (launchers, chat clients, updaters, "helpers") are the
   biggest honest win: RAM back, faster sign-in, nothing lost — you can
   still open them when you want them. Guided and reversible:
   **Settings → Apps → Startup** (or Task Manager → Startup apps),
   sort by impact, disable what you don't need at sign-in. Undo is the
   same toggle. Disable one or two at a time and live with it for a
   day; if you miss one, turn it back on.
2. **Tame the browser.** Usually the single biggest consumer. Close
   tabs you're done with, turn on the browser's memory/energy saver
   (Edge: Settings → System and performance → "Save resources with
   sleeping tabs"; Chrome: Settings → Performance → Memory Saver), and
   audit extensions — each one is a small always-on program. Sleeping
   tabs are the honest version of a "RAM cleaner": the memory comes
   back when you return to the tab.
3. **Close what you're not using before gaming.** Launchers, chat apps
   and browsers compete with the game for RAM and CPU. Closing them is
   free, instant and fully reversible — no tool required.
4. **Leave the pagefile system-managed.** The audit reports the
   pagefile state; the correct setting for almost everyone is
   **"Automatically manage paging file size for all drives"**
   (Settings → System → About → Advanced system settings →
   Performance → Advanced → Virtual memory). If something changed it
   to a fixed tiny size or turned it off, set it back to automatic —
   that's a repair, not a tweak. A bigger pagefile does not make a
   machine faster; it only changes how gracefully it runs out of RAM.
5. **Restart occasionally.** Weeks of uptime let leaky apps and drivers
   accumulate. A restart is a legitimate, boring fix — and if memory
   use climbs steadily day after day after a restart, the audit trend
   will show which process is leaking; updating or replacing that app
   is the fix, not a cleaner.

## Myths, debunked

- **"RAM cleaner / memory booster apps."** They force Windows to dump
  its cache and page working apps out to disk, so the "free RAM"
  number looks great for a screenshot — then everything you reopen is
  *slower*, because it has to come back from disk. Free RAM was never
  the goal.
- **"Purge the standby list."** Same trick, manual edition. The standby
  cache is released instantly when an app needs RAM; purging it only
  throws away fast relaunches.
- **"Disable the pagefile to force Windows to use RAM."** Windows
  already uses RAM first. No pagefile means apps crash instead of
  paging when memory runs out, and crash dumps stop working. It
  removes the safety net and adds nothing.
- **"Registry tweaks (LargeSystemCache, DisablePagingExecutive,
  IOPageLockLimit, …) unlock performance."** Server-era or long-dead
  knobs, cargo-culted between tweak packs for a decade. On a modern
  desktop they are placebos at best and instability at worst. WinTune
  will not apply them.
- **"Kill services / debloat for RAM."** The services people target
  typically hold tens of megabytes between them and break features
  (search, updates, printing) when disabled. The audit shows where the
  gigabytes are; it's apps, every time.
- **"More 'optimised' = more free RAM at idle."** Idle free RAM proves
  nothing. Judge by whether your real workload fits without paging
  stutter — that's what the audit measures.

## When the answer is more RAM

At **16 GB**, a modern game plus a browser plus chat/launchers is
genuinely tight, and no setting changes that arithmetic. If the audit
shows sustained memory pressure *after* autostart and browser trimming
— committed memory near the limit, paging during gameplay — then a RAM
upgrade (16 → 32 GB, if the laptop has slots and supports it) is the
real, honest fix, and it's usually the cheapest large upgrade a laptop
can get. Check slot count and max supported RAM before buying; some
thin laptops have soldered memory, in which case workload discipline
(steps 1–3) is the whole game.

## Prove it

Re-run `.\collect-memory-storage.ps1` after a change, under the same
workload, and compare: available memory, committed memory, and the top
consumers list. One change at a time. If the numbers didn't move, the
change didn't help — undo it (autostart toggles and browser settings
all reverse cleanly) and don't accumulate superstition.
