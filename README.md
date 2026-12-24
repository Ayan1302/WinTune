# WinTune

[![CI](https://github.com/Ayan1302/WinTune/actions/workflows/ci.yml/badge.svg)](https://github.com/Ayan1302/WinTune/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Ayan1302/WinTune/actions/workflows/codeql.yml/badge.svg)](https://github.com/Ayan1302/WinTune/actions/workflows/codeql.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/releases)
[![Downloads](https://img.shields.io/github/downloads/Ayan1302/WinTune/total)](https://github.com/Ayan1302/WinTune/releases)
[![Stars](https://img.shields.io/github/stars/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/stargazers)
[![Last commit](https://img.shields.io/github/last-commit/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/commits/main)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6)](https://github.com/Ayan1302/WinTune/releases)
[![Tests: 693](https://img.shields.io/badge/tests-693%20passing-brightgreen)](tests/)

![WinTune — Measure. Decide. Apply with undo. Watch drift.](docs/assets/banner.svg)

**Measure your Windows PC first. Change only what the numbers justify —
with a preview, a journal, and a verified undo.**

> **v1.27.0** · **MIT licence** · **693 Python tests** · **CI green**
> (Python on Linux + Pester on Windows) · Python 3.10+ analytics core
> (any OS) + PowerShell modules for Windows · No telemetry, no cloud,
> no account
>
> The repo (`Ayan1302/WinTune`) is **public** — no account needed.
>
> **Honest version status:** the code in this repo is **v1.27.0**;
> the latest **published release is v1.10.0** (the first with
> `WinTune.exe`, tested on the author's laptop). The v1.11–v1.26
> features below (photo organiser, merge folders, fix catalogue, dashboard buttons, Fix what's
> safe, new design, history + drift watch, guided first run,
> app updates audit, battery health + Wi-Fi placement,
> declarative profile, opt-in update check) are in this
> code and in
> the ZIP/`WinTune.bat` path, and reach the downloadable exe when
> v1.27.0 is tagged and
> published. The Latest-release badge above always shows what is
> actually downloadable.
>
> Formerly developed as **WinTune2**; the original prototype is
> archived as
> [WinTune-legacy](https://github.com/Ayan1302/WinTune-legacy).

## Who it's for — the 30-second pitch

Your Windows laptop feels slower than it should. The internet's answer is
a debloater script, a registry pack, or a "gaming booster" that disables
half the OS and promises FPS. WinTune is the opposite bet:

1. **Measure** — boot time, memory pressure, disk, processes, network
   latency/jitter/bufferbloat. Real numbers, with sample counts.
2. **Decide** — ranked, explainable recommendations. Every one shows its
   evidence, expected impact, risk, and how to undo it. Placebo tweaks
   are filtered out in code, not just discouraged in prose.
3. **Apply with undo** — dry-run by default. `-Apply` writes a journal of
   the before-state *before* touching anything, then verifies.
4. **Watch drift** — desired state as code (`wintune.json`, profiles, a
   reproducibility bundle), so "how should this machine be?" has an
   answer you can diff, not a memory you can lose.

The ambition: a Windows install so clean, transparent, and reproducible
that people compare it to Linux — and the comparison survives scrutiny,
because every claim is a measurement. Where Windows can't match Linux,
[VISION.md](VISION.md) says so plainly.

**Good fit if** you game (it was built around CS2/Valorant latency),
your 16 GB laptop is under memory pressure, your disk is filling up, or
you just want to know *why* there are 256 processes. **Not a fit if**
you want one click that silently "optimises everything" — even the
one-button **Fix what's safe** shows a preview and asks first.

**Two layers, one engine.** If you are not technical: double-click,
read plain words, click **Preview → Apply → Undo**; nothing is auto-deleted and fixes can be undone (app updates excepted, honestly labelled). If you are a developer: the
same fixes are PowerShell/Python commands, journals, JSON and config
files, kept visible as the advanced option on every card.

![The WinTune loop: measure, decide, apply with undo, watch drift](docs/assets/loop.svg)

## What it is NOT

| The usual tool | What it does | The WinTune way |
|---|---|---|
| **Debloater** | Mass-uninstalls apps, guts components | Categorises what runs and why; removal is per-app, informed, reversible — nothing uninstalled by default |
| **Registry-hack pack** | Nagle, `NetworkThrottlingIndex`, TCP "optimisers" | Debunked in [NETWORK.md](NETWORK.md) / [docs/faq.md](docs/faq.md) and hard-filtered out of recommendations, with tests |
| **RAM cleaner** | Purges standby list, "frees" memory | Measures *pressure* (available RAM, commit charge); high usage is usually Windows caching working as designed — see [docs/memory.md](docs/memory.md) |
| **Gaming booster** | Kills services, disables security, promises FPS | Removes measured interference (upload saturation, Wi-Fi jitter, memory pressure) and proves it with A/B tests |
| **Process killer** | Chases a fantasy "50 processes" screenshot | Explains why 230–270 is normal, computes your essential floor and a realistic target — see [docs/processes.md](docs/processes.md) |
| **PC cleaner** | Auto-deletes "junk" files | Scans and reports; cleanup is *quarantine with a journal*, deletion stays a separate manual step — see [docs/storage.md](docs/storage.md) |

![Cheap debloater vs WinTune](docs/assets/comparison.svg)

## Quickstart (beginners, Windows)

### Easiest: `WinTune.exe` (published release)

1. Download **`WinTune.exe`** from the
   [latest release](https://github.com/Ayan1302/WinTune/releases)
   (under Assets, with a SHA256 checksum file).
2. **Double-click it.** Read-only checks run — network (latency,
   jitter, bufferbloat; the upload test is explained in plain
   English and skippable), memory/storage/processes, boot/startup —
   continuing past any single failure.
3. Your **dashboard opens itself** with your grades, a short
   summary, and calm fix cards already loaded. No `.bat`, no Python
   install, no admin rights, nothing applied or uploaded.

It is unsigned for now, so SmartScreen will warn ("Windows protected
your PC"). That means *unknown publisher*, not *known bad* — but only
choose **More info → Run anyway** for a file downloaded from this
repo, and verify the checksum first. Calm walkthrough:
[docs/exe-and-smartscreen.md](docs/exe-and-smartscreen.md).

> Note the version honesty above: the published exe is v1.10.0
> today. For the newest dashboard (buttons, Fix what's safe, new
> design, history, guided first run, app updates, battery/Wi-Fi,
> declarative profile, update check, merge folders, photo organiser) before v1.27.0 is published, use the ZIP path below.

### ZIP path (newest code, needs Python)

You need Windows and Python 3.10+ from
[python.org](https://www.python.org/downloads/) (tick
*"Add python.exe to PATH"* during install). No git required.

1. Green **Code** button → **Download ZIP**, unzip somewhere simple
   like `C:\WinTune`. (Prefer git?
   `git clone https://github.com/Ayan1302/WinTune.git`)
2. **Double-click `WinTune.bat`.** Same checks, same dashboard.
   If Python is missing, the launcher explains how to install it —
   it never installs anything silently. A SmartScreen warning for a
   downloaded `.bat` is handled the same calm way as the exe.

### What the dashboard gives you (v1.27.0)

- **Simple mode first** (v1.26.0, redesigned in v1.26.1): the
  dashboard opens like a short PC health report -- verdict,
  overall grade, **Fix what's safe**, **Undo last fix**, **More
  details**. No navigation or secondary panels compete with that
  first decision. Every existing tab (history, app updates,
  battery, Wi-Fi, profile, all fixes, network/memory/storage/
  processes/boot) is still there behind **More details**; nothing
  was removed, and no new tabs were added. Your choice is
  remembered on that PC.
- **Live speed test** (v1.27.0): **Test my speed** on the
  first screen -- live download/upload, ping and wobble
  (jitter), Stop any time, plain gaming/streaming verdict.
  Empty test data only (about 35 MB), nothing personal sent,
  results compared with your usual median. Details and
  recent tests under More details -> Wi-Fi;
  `.\wintune-cli.ps1 speed` in PowerShell.
- **One entry point** (v1.26.0): `.\wintune-cli.ps1 help` --
  `audit | measure | speed | apply dns|profile|nic |
  undo -Last/-All | boot-culprits | drift | support-bundle`. Preview is the default;
  undo finds the journal for you. After `. .\commands.ps1`, the
  same verbs work as `wintune <verb>`.
- **Proof + help, simply** (v1.26.0): `measure` records boot
  time/RAM/processes per boot (changes nothing) and compares
  medians before/after (3+ boots each side before it calls a
  winner). `support-bundle` writes one redacted zip a tester can
  send. Boot culprits show frequency ("5 of 14 boots, typically
  +2.0s") inside Details. Drift watch is opt-in, weekly,
  read-only, and lives in Details -- never a new tab.

- **Photo organiser** (v1.25.0): the catalogue's **Organise
  photos by date taken** card renames iPhone HEIC/JPG/MOV files to
  `YYYY-MM-DD_HHmmss_IMG_1234.heic` and files them under
  `YYYY\MM` using the date *inside* each file (EXIF
  `DateTimeOriginal` / video `creation_time`), never the modified
  date. Live Photo pairs and `.aae` sidecars stay together;
  nothing is converted. Files with no date inside are labelled
  and skipped unless you explicitly tick the modified-date
  fallback. Duplicates quarantined, journal-first, Undo restores
  original names/locations. Advanced: actions menu -> Organise
  photos, `collect-photos.ps1`, `Organise-WTPhotos`, or
  `python -m wintune_next photos-plan` (preview only). Details:
  [docs/storage.md](docs/storage.md).
- **Merge folders** (v1.23.0): the catalogue's **Merge folders
  into one** card merges several folders (for example
  `Photos 2` to `Photos 13`) into one destination -- one source
  per line, Preview plan, then Merge. Same-name different files
  are kept both, renamed `name (2)`; exact duplicates (size +
  SHA256) are kept aside in `WinTune-Quarantine`, never deleted;
  shortcuts/open files stay put and are reported. Journal-first,
  verified, empty source folders removed only after verification,
  Undo restores the original folders. Cross-drive merges need
  the acknowledgement checkbox. Advanced: actions menu -> Merge
  folders, `collect-merge.ps1`, `Merge-WTFolders`, or
  `python -m wintune_next merge-plan` (preview only). Details:
  [docs/storage.md](docs/storage.md).
- **Opt-in update check** (v1.22.0): a **Check for updates**
  button (plus an automatic box you tick yourself) asks GitHub
  only for WinTune's latest release number -- nothing about your
  PC is sent, the answer is cached on this PC for 24 hours, and
  offline is a calm message. A newer release shows a banner
  linking to the release page; WinTune **never downloads or
  installs updates itself**. Plain-file mode explains and links
  instead of fetching. Details:
  [docs/update-check.md](docs/update-check.md). The same release
  prepares (but does not enable or submit) code signing and
  WinGet: researched options/costs/eligibility in
  [docs/code-signing.md](docs/code-signing.md) -- the exe is
  still unsigned today -- and a portable-exe WinGet manifest
  template + submission guide in
  [docs/winget.md](docs/winget.md).
- **Declarative profile** (v1.21.0): the **Profile** tab exports
  your verified settings (DNS / network profile / adapter, power
  & startup preferences, organiser folder rules, optional winget
  app list) to one schema-versioned, human-readable
  `wintune.json` -- settings only, redacted (no files, passwords,
  Wi-Fi names, usernames or paths; private/router DNS left out
  unless opted in). Import on a new laptop previews the diff
  grouped by administrator permission, applies only ticked items
  journal-first with Undo, and refuses unknown keys outright.
  Private profile and app installs stay unticked by default;
  app installs are honestly **not undoable**. Plain-file mode
  degrades to copy-commands. Details:
  [docs/declarative-profile.md](docs/declarative-profile.md).
- **Battery health + Wi-Fi placement** (v1.20.0): the **Battery**
  tab shows wear honestly -- design vs full-charge capacity
  (health % / wear %), cycle count when the firmware reports it,
  charge/status, and a rough drain estimate with its limits
  stated; desktops get a calm "no battery" result, and battery
  serial numbers are never collected. The **Wi-Fi** tab is a
  walk-around mode: live signal % / band / channel / link rate
  every few seconds via the bridge, mark spots and compare
  averages (under ~5 points apart is noise, not a winner), Stop
  button, network name shown locally only -- never in the copied
  summary or history. Plain-file mode degrades to copy-commands
  plus a labelled demo walk-around. Details:
  [docs/battery-wifi.md](docs/battery-wifi.md).
- **App updates audit** (v1.19.0): the **App updates** tab lists
  outdated apps via winget (read-only check, counts for ready /
  unknown-version / pinned / excluded), then updates only the apps
  you tick and confirm, one by one (`winget upgrade --id --exact`,
  never `--all`, never silent; installers/UAC shown). Unknown and
  pinned apps are excluded from one-click. Honest exception to
  the undo promise: **app updates are NOT undoable by WinTune** --
  warned before confirm, restore point suggested, close-the-app
  warning, a note (not an undo journal) kept in
  `backups\app-updates\`. Plain-file mode degrades to per-app
  copy-commands; demo list is labelled synthetic. Details:
  [docs/app-updates.md](docs/app-updates.md).
- **Guided first run** (v1.18.0): a calm 3-screen welcome on
  first visit -- what WinTune does, nothing is deleted /
  measurement first, you approve every change
  (Preview -> Do it -> Undo) -- with Skip, progress dots and
  "Don't show this again". Inline, never blocking your
  results; replay it any time from **Help / About**.
- **Short summary** at the top: overall grade, healthy checks, what
  to fix first, proof highlights — copyable as redacted text (no
  paths, usernames or IPs) to share for help.
- **Calm fix cards** in plain English: what's wrong, why it matters,
  how to fix it, who fixes it (WinTune safely / you manually / no fix
  needed), risk + undo, severity in words (Fix first / Worth doing /
  Ignore). No alarm-red theatre.
- **Real buttons** when WinTune opened the page: **Preview plan →
  summary → Apply → Undo** for organise, duplicates quarantine,
  relocate and merge folders (including cross-drive copies behind
  an explicit acknowledgement, with size/free-space preview and
  progress) and the network fixes — no PowerShell needed. The page is
  served only on your own PC (`127.0.0.1`, one-time token), so a
  random website cannot trigger the buttons; opened as a plain file,
  there are no buttons and nothing can run from the browser. Threat
  model: [docs/dashboard-bridge.md](docs/dashboard-bridge.md); edge cases: [docs/edge-cases.md](docs/edge-cases.md).
- **Fix what's safe**: one button batches only measured, reversible
  fixes (DNS / home profile / adapter power saving when flagged,
  filing loose files in Downloads/Documents when found) behind one
  preview + one confirmation, each with its own journal, individual
  and Undo-all buttons, one administrator prompt for the group, and
  honest **before → after proof** re-measured after applying
  (variance labelled, no fake improvements). Duplicates, relocating,
  merging folders,
  startup trims and manual fixes are never batched — they need a
  human decision and keep their own cards.
- **"What WinTune can fix" catalogue**: every fix with
  what/how/who/risk/undo, even when your audit did not trigger it.
- **Administrator fixes handled calmly**: preview always works;
  applying a network fix offers **Reopen WinTune with permission**
  (Windows prompt, same results, preview + confirm again — nothing
  changes before that). Raw Windows errors never headline a card;
  they sit behind "Advanced: technical details".
- **New editorial design**: light report-card theme (dark follows
  your system), giant grade letter, module rows, sticky tab views
  (Overview / What to do / All fixes / module detail), collapsible
  catalogue, large tap targets, print-friendly summary, offline
  font fallbacks.
- **History & drift watch** (v1.17.0): every run saves one small
  entry on this PC only (`backups\history\history.json` — grades +
  key metrics, no paths, usernames or IP addresses, nothing
  uploaded) and the History tab shows grade over time, per-module
  trend, a monthly health summary, and calm drift warnings
  ("DNS changed back", startup creep, storage filling, grade
  slips) versus your previous check. Export (redacted JSON) and
  delete controls are in the tab; demo history is a separate
  labelled synthetic series that is never saved. Details:
  [docs/history.md](docs/history.md).
- **Actions menu** (exe and `.bat`): after the audit, type `A` — or
  Enter to finish and change nothing — for organise loose files,
  find duplicates (quarantine, never delete), relocate a heavy
  folder, or merge folders into one. Each scans first, shows a plan summary, and only moves
  anything after you type `APPLY`, journal-first, undo printed.

Applying any fix is always a separate, reviewed step with preview,
journal and undo (app updates: preview + confirm, honestly not
undoable). The advanced copy-command stays on every card for
developers.

> ⚠️ **Privacy:** `WinTune-Results.html` and the results files
> describe *your* machine — file names, folder paths, app and
> process names, Wi-Fi network name. Read them before sharing.
> The copyable short summary is the redacted exception.

**Advanced / manual path.** Prefer running collectors yourself?
Open PowerShell in the folder:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\collect-results.ps1            # network -> results.txt
.\collect-memory-storage.ps1     # memory/storage/processes
.\collect-boot.ps1               # boot/startup
.\collect-app-updates.ps1        # app updates list (winget, read-only)
.\collect-battery.ps1            # battery health (read-only; desktops: no battery)
```

Then double-click `dashboard.html` and drop the results files in —
same grades and ranked fixes, parsed entirely in your browser,
offline, nothing uploaded. It opens on labelled synthetic demo
data until your files land.

**Just want to look first?** Pre-generated demo outputs are committed:
[dashboard](demo/dashboard.html) ·
[network dashboard](demo/network/network-dashboard.html) ·
[dashboard v3](demo/dashboard-v3.html) ·
[vision demo](demo/vision/VISION-DEMO.md).
Or generate them yourself on any OS (stdlib only, no dependencies):

```bash
python -m wintune_next demo --dir demo     # synthetic data + report + dashboard
python -m wintune_next network-demo        # synthetic bufferbloat story
python -m wintune_next network-myths       # placebo latency tweaks, debunked
python -m wintune_next vision-demo         # declarative + budgets + bundle + idle
python -m unittest discover -s tests -v    # 693 tests
```

The demo data has stories planted in it: boots regress from ~52 s to
~70 s when two apps start auto-launching, one app leaks ~220 MB/day,
and evening network latency collapses under load (bufferbloat grade F).
Watch the analytics find all three — with zero registry placebos.

## Worked examples

Output *format* below is the real analyser format, trimmed. Numbers are
**illustrative** (synthetic/demo-style data), not benchmarks — your
machine will produce its own.

### Network: grades, not vibes

![Example network grades chart (illustrative demo data)](docs/assets/grades.svg)

```text
  cloudflare-dns: median 5.0 ms, p95 9.0 ms, jitter 1.5 ms, loss 0.0%, grade A
  gateway:        median 2.0 ms, ...
  bufferbloat: grade A (loaded p95 only +0.1 ms vs idle)

Ranked fixes:
1. Switch this home network's profile from Public to Private
   Evidence: profile is Public on a trusted home network ...
```

Jitter and loss dominate the grade; headline ping is context. DNS
changes are honestly labelled "menus, not match ping". Full guide:
[NETWORK.md](NETWORK.md), condensed in
[docs/network-guide.md](docs/network-guide.md).

### Memory: pressure, not "free RAM"

```text
Memory audit
============
[tight] Memory is tight: 2100 of 16384 MB available (13%) ...
Total 16384 MB, available 2100 MB, commit .../... MB.
Essential Windows floor: 2320 MB (sized for honesty, never touched).

Recommendations:
1. Delay Discord autostart  [high confidence]
   Do:       Turn off start-with-Windows; open it when you want it.
   Impact:   frees ~780 MB from logon until you launch it.
   Undo:     Fully reversible in the same app setting.
```

And when the numbers genuinely say so, it will tell you the honest
thing: on a tight 16 GB machine doing this workload, 32 GB is the real
fix — no cleaner app changes that arithmetic.

### Storage: quarantine before deletion

```text
Storage analysis
================
Drives:
  C: 38 GB free of 512 GB (7.4%) [tight]

Reclaimable by category:
  old_installers: 7.42 GB
  ... (other categories) ...
  total (upper bound): 22.27 GB
  Upper bound: categories can overlap ... quarantine comes before deletion.

Recommendations:
1. Quarantine old installers (7.42 GB) ...
   Undo: Fully reversible from the quarantine journal.
```

Nothing is auto-deleted, ever. Cleanup moves files to quarantine with a
journal; permanent deletion is a later, manual decision. Uninstalls are
generated as winget commands *for your review* — never run for you.

### Processes: 256 is normal, 50 is a fantasy

```text
Process audit
=============
256 processes: within the normal 230-270 range for Windows 11 with a
browser and a few apps open. The count itself is not a performance
metric -- idle RAM, CPU wakeups and autostart choices are. ...

Why so many processes:
  72 of 256 processes (28%) are svchost service hosts -- one isolated
  host per Windows service, by design ...

Realistic target: 245-251 processes (trimming autostart helpers,
never a fantasy number below the essential+driver floor)
```

Reduction means delaying specific autostart helpers — never killing
processes, never disabling services. Protected OS/security processes
are refused in code, even in hand-made plans.

### One reversible change, end to end (DNS)

Dry-run first, always. This is the only pattern WinTune uses to change
anything:

```powershell
. .\lib\Network.ps1

# 1. Preview — changes nothing
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9
# [dry-run] Set DNS on Wi-Fi to 1.1.1.1, 9.9.9.9 (was: ...).
#           Affects resolution speed/privacy/filtering only; in-game ping unchanged.
# [dry-run] Re-run with -Apply (admin) to journal + apply.

# 2. Apply — journal (before-state) is written BEFORE the change, then verified
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9 -Apply
# Applied. Journal: ...\backups\network\network-20261219-200200-123.json
# Verify with probes, A/B the change, undo if within noise:
#   Undo-WTNetworkApply -JournalPath '...\network-20261219-200200-123.json'

# 3. Undo — restores exactly what the journal recorded
Undo-WTNetworkApply -JournalPath '...\backups\network\network-20261219-200200-123.json'
```

Only three network mutations exist (DNS servers, home network profile,
NIC power saving) — deliberately few, each journal-first. A crash
mid-apply leaves a journal, not a mystery.

## Module map

![WinTune architecture: PowerShell modules, Python core, reports](docs/assets/architecture.svg)

| Area | What it does | Status |
|---|---|---|
| **Network** (`lib/Network.ps1`, `wintune_next/network.py`) | Adapter/Wi-Fi/DNS/MTU/NIC audit, latency/jitter/loss grades, bufferbloat, A/B verdicts, ISP evidence pack | ✅ Hardware-verified on the author's laptop |
| **Memory** (`lib/Memory.ps1`, `memory-audit`) | Pressure verdict, essential floor, startup cost, ranked fixes, myths debunked | ✅ Hardware-verified on the author's laptop; CI-tested |
| **Storage** (`lib/Storage.ps1`, `storage-analyze` / `storage-plan`) | Drive pressure, reclaimable-by-category, quarantine/organisation plan with undo | ✅ Hardware-verified on the author's laptop; CI-tested |
| **Processes** (`lib/Processes.ps1`, `process-audit`) | Census by category, svchost/browser explanation, realistic target, safe autostart reductions | ✅ Hardware-verified on the author's laptop; CI-tested |
| **Duplicates** (`lib/Duplicates.ps1`, `duplicates-analyze` / `duplicates-plan`) | Verified duplicates (size + SHA256, sample-then-full), keep-one reasoning, quarantine with undo — never auto-delete | ✅ Hardware-verified (real duplicate scans); dashboard button + actions menu |
| **Relocation** (`lib/Relocate.ps1`, `relocate-plan`) | Move a heavy folder: dry-run, journal-first, verified, shortcut left behind, undo; cross-drive dashboard preview + acknowledgement | ✅ Hardware-verified (141.7 GB moved + verified) |
| **Photo organiser** (`lib/PhotoOrganiser.ps1`, `photos-plan`) | Rename/file HEIC/JPG/MOV by EXIF/creation_time date taken into `YYYY/MM`; Live Photo pairs together, missing dates labelled, duplicates quarantined, journal + undo | 🆕 v1.25.0 |
| **Merge folders** (`lib/MergeFolders.ps1`, `merge-plan`) | Merge several folders into one: preview, same-name kept both, duplicates quarantined, journal-first, undo restores originals | 🆕 v1.23.0, audit-hardened v1.24.0 |
| **Boot + startup** (`lib/Boot.ps1`, `boot-audit`) | Real boot durations + named degradation culprits from Diagnostics-Performance, Fast Startup reported (flipped only by an explicit, journalled profile import), startup inventory with protected/caution/disable/delay verdicts, journal-first autostart apply with undo — services never touched | ✅ Hardware-verified on the author's laptop |
| **Declarative** (`lib/Declarative.ps1`, `declarative.py`, `declarative_profile.py`) | Desired state as code: plan/diff, journal-first apply, verified undo, drift severity; portable `wintune.json` profile export/import for a new laptop (strict schema, redacted, admin-grouped preview) | ✅ Implemented (v1.21.0 profile) |
| **Budgets** (`wintune_next/budgets.py`) | Performance SLOs (boot, idle RAM/CPU, jitter, bufferbloat…) with breach attribution | ✅ Implemented |
| **Bundle / bootstrap** (`lib/Bootstrap.ps1`, `bundle.py`) | Reproducibility bundle (config + winget apps + settings); fresh-install bootstrap, dry-run default | ✅ Implemented |
| **Launcher + dashboard** (`WinTune.bat`, `WinTune.ps1`, `dashboard.html`, `actions.ps1`) | Double-click: read-only checks run, pre-loaded dashboard opens. Short summary, calm cards, fix catalogue, Preview/Apply/Undo buttons via local bridge, Fix what's safe with before/after proof, actions menu (organise/duplicates/relocate/merge/photos). Manual drop-in still works; parsed entirely in your browser, offline, nothing uploaded | ✅ v1.14 editorial design; buttons/Fix-what's-safe hardware-tested via `.bat`; demo data labelled synthetic |
| **WinTune.exe packaging** (`packaging/`) | One-file exe (PyInstaller) built by GitHub Actions on a Windows runner from the tagged source: double-click, checks run, dashboard opens — no Python, no `.bat`, no admin. Unsigned; SmartScreen + checksum guidance in [docs/exe-and-smartscreen.md](docs/exe-and-smartscreen.md) | ✅ Published in v1.10.0 and tested on the author's laptop; v1.27.0 exe pending tag/publish |

Two layers, deliberately: a **Python core** (`wintune_next/`,
stdlib-only, cross-platform, unit-tested) for statistics and planning,
and **PowerShell modules** (`lib/`) as the Windows surface. Details in
[docs/architecture.md](docs/architecture.md). Sample configs
(`balanced` / `gaming` / `battery`) live in [`examples/`](examples/).

## Safety promises

These are hard filters in code, covered by tests — not preferences:

- **Measure first.** No change without a measurement motivating it.
- **Dry-run by default.** Mutation requires an explicit `-Apply`.
- **Journal-first.** The before-state hits disk before the first change;
  **undo is verified** against the journal, not assumed. One honest
  exception: **app updates are NOT undoable by WinTune** (the app
  maker controls the installer) -- preview + warnings +
  acknowledgement + confirm, a note kept, no Undo offered. See
  [docs/app-updates.md](docs/app-updates.md).
- **Never** auto-deleted, auto-uninstalled, or process-killed. Cleanup
  is quarantine-before-deletion; uninstalls are commands for your review.
- **Never disabled:** Windows services, Defender, the firewall, Windows
  Update. The recommender cannot even *suggest* crossing these lines.
- **Myths filtered in code + tests:** Nagle/registry placebos, RAM
  cleaners, pagefile disabling, service-disabling lists, "50 processes"
  debloaters — debunked and un-recommendable.
- **Config typos are loud errors**, not silently ignored keys.
- **No telemetry, no cloud, no account.** The one outbound call
  is the opt-in update check (latest release number only, cached
  24 h, banner-only -- [docs/update-check.md](docs/update-check.md)).
  Sharing is manual and redacted
  (usernames, paths, machine names, emails, SIDs stripped; secrets
  rejected by validation).

Full text: [docs/safety.md](docs/safety.md).

## Honest limitations

- **Published exe lags the code.** v1.10.0 is the downloadable exe;
  v1.11–v1.26 features are code/ZIP-path until v1.27.0 is tagged,
  built by CD, tested from the draft, and published. The exe is
  also **unsigned**, so SmartScreen warns — code signing is a future
  paid step, not hidden.
- **PowerShell validation is real but narrow.** Modules are
  hardware-verified on the author's laptop (network fixes applied
  with journals, 2,316 Downloads files organised, duplicates
  scanned, 141.7 GB relocated, boot history read) and run in CI
  (PSScriptAnalyzer + Pester on Windows, 693 Python tests on Linux).
  Other machines, drivers and Windows builds will teach new lessons;
  read-only collectors and previews come first for a reason.
- **ICMP is a proxy** for UDP game traffic. Comparisons (idle vs loaded,
  A vs B) are trustworthy; absolute values are approximate.
- **Culprit seconds overlap** (Windows does parallel work), so scores
  rank culprits — they are never summed into promised savings.
- **Change-point detection** finds the single biggest regime shift, not
  gradual drift or multiple shifts.
- **Windows has an idle floor** (services, Defender, search, shell)
  that no honest tool repeals. WinTune approaches a clean floor and
  proves it; it does not match a minimal Linux install, and won't
  pretend to.

## Roadmap

Short version (full critique in [IDEAS.md](IDEAS.md)):

- Tag/publish v1.27.0 only (supersedes the v1.26.x/v1.25.1 tag plans) so the downloadable exe matches this README,
  then first non-author users and fix what reality teaches.
- Before/after proof shared as redacted reports. (History + drift
  watch — "your DNS changed back", grade trend — shipped in
  v1.17.0.)
- Code signing: researched and prepared in v1.22.0
  ([docs/code-signing.md](docs/code-signing.md)); the remaining
  step is the maintainer choosing/paying for a certificate --
  Azure Artifact Signing is not eligible for an individual in
  India today, Certum Open Source (~EUR 49/yr, manual) and
  SSL.com IV + eSigner (~$309/yr, CI-automated) are. Signing
  starts the SmartScreen reputation clock; it is not instant.
  WinGet manifest + guide prepared, not submitted
  ([docs/winget.md](docs/winget.md)); submit after a signed,
  published release. Opt-in update check shipped in v1.22.3.
- Router SQM helper per model. (Declarative profile
  `wintune.json` new-laptop setup shipped in v1.21.0.)
- Honest idle-footprint benchmarks vs clean Windows vs Linux —
  earning the comparison, not claiming it.

## Screenshots

The images in this README are **illustrative SVG diagrams**, not
screenshots. Real screenshots of the v1.14 dashboard (new editorial
design, short summary, Fix what's safe) still need to be captured
from a real run and added here — placeholder until then, rather than
faking them. The labelled synthetic demo is linked in the quickstart.

## Video explainer

A ~105-second explainer (plus a vertical cut) introduces the idea:
measure first, journal everything, no debloater nonsense. Narration and
build scripts are in [`video/`](video/)
([script.md](video/script.md),
[script-vertical.md](video/script-vertical.md)); rendered binaries are
kept out of the repo and belong on a GitHub Release as assets — see
[docs/releases-and-packages.md](docs/releases-and-packages.md).
Numbers on screen are illustrative demo values, not benchmarks.

## Contributing

Welcome, within the safety lines — they are hard rules, not style
preferences. Read [CONTRIBUTING.md](CONTRIBUTING.md) first: no
Defender/firewall/Update disabling, no placebo tweaks without A/B
evidence, journal-first + verified undo for any mutation, tests required.

## Licence

MIT — see [LICENSE](LICENSE). Copyright © 2026 Ayan Mishra.

## Docs index

| Doc | What's in it |
|---|---|
| [Getting started](docs/getting-started.md) | Beginner walkthrough, demo, first config |
| [Exe & SmartScreen](docs/exe-and-smartscreen.md) | Downloading, the unsigned warning, checksum verification |
| [Dashboard bridge](docs/dashboard-bridge.md) | How dashboard buttons work, localhost token, threat model |
| [Edge cases](docs/edge-cases.md) | Second window, open files, OneDrive placeholders, partial copies, Undo recovery |
| [History & drift watch](docs/history.md) | Local grade history, drift warnings, monthly summary, export/delete |
| [Boot guide](docs/boot.md) | Boot durations, degradation culprits, startup trims |
| [Releases & Packages](docs/releases-and-packages.md) | GitHub Releases vs Packages vs Actions, explained simply |
| [Architecture](docs/architecture.md) | Two-layer design, module by module |
| [Network guide](docs/network-guide.md) | Condensed; full version in [NETWORK.md](NETWORK.md) |
| [Memory guide](docs/memory.md) | Pressure, not "free RAM"; no cleaners |
| [Storage guide](docs/storage.md) | Scan, organise, quarantine with undo |
| [Processes guide](docs/processes.md) | Why 230–270 processes is normal |
| [FAQ — myths debunked](docs/faq.md) | Placebo tweaks, answered |
| [Safety](docs/safety.md) | The hard lines, in full |
| [Vision](VISION.md) | Declarative, reproducible Windows — the why |
| [Ideas & critique](IDEAS.md) | Roadmap and self-critique |
| [Changelog](CHANGELOG.md) | What changed, version by version |
| [Examples](examples/README.md) | `balanced` / `gaming` / `battery` configs |
