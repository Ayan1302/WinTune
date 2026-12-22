# WinTune

[![CI](https://github.com/Ayan1302/WinTune/actions/workflows/ci.yml/badge.svg)](https://github.com/Ayan1302/WinTune/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Ayan1302/WinTune/actions/workflows/codeql.yml/badge.svg)](https://github.com/Ayan1302/WinTune/actions/workflows/codeql.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/releases)
[![Downloads](https://img.shields.io/github/downloads/Ayan1302/WinTune/total)](https://github.com/Ayan1302/WinTune/releases)
[![Stars](https://img.shields.io/github/stars/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/stargazers)
[![Last commit](https://img.shields.io/github/last-commit/Ayan1302/WinTune)](https://github.com/Ayan1302/WinTune/commits/main)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6)](https://github.com/Ayan1302/WinTune/releases)
[![Tests: 369](https://img.shields.io/badge/tests-369%20passing-brightgreen)](tests/)

![WinTune — Measure. Decide. Apply with undo. Watch drift.](docs/assets/banner.svg)

**Measure your Windows PC first. Change only what the numbers justify —
with a preview, a journal, and a verified undo.**

> **v1.14.0** · **MIT licence** · **369 Python tests** · **CI green**
> (Python on Linux + Pester on Windows) · Python 3.10+ analytics core
> (any OS) + PowerShell modules for Windows · No telemetry, no cloud,
> no account
>
> The repo (`Ayan1302/WinTune`) is **public** — download the latest
> release ZIP or clone it below; no account needed.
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
you want one click that "optimises everything" — WinTune will show you
a plan and ask first, every time.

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

**Easiest: `WinTune.exe`.** Download it from the
[latest release](https://github.com/Ayan1302/WinTune/releases)
(under Assets, with a SHA256 checksum), double-click, checks run,
dashboard opens — no `.bat`, no Python install, no admin rights.
It is unsigned for now, so SmartScreen will warn; read
[docs/exe-and-smartscreen.md](docs/exe-and-smartscreen.md) before
clicking *More info → Run anyway*, and verify the checksum.

**Alternative ZIP path.** You need: Windows, Python 3.10+ from
[python.org](https://www.python.org/downloads/) (tick
*"Add python.exe to PATH"* during install). No git required.

**Step 1 — get the code.** On GitHub, green **Code** button →
**Download ZIP**, unzip somewhere simple like `C:\WinTune`.
(Prefer git? `git clone https://github.com/Ayan1302/WinTune.git`)

**Step 2 — double-click `WinTune.bat`.** That's the whole job.
It runs the read-only checks in order — network (latency, jitter,
bufferbloat; it explains the upload test in plain English and lets
you skip it), memory/storage/processes, boot/startup — continuing
past any single failure, then opens **`WinTune-Results.html`** in
your browser: the dashboard with *your* grades, charts, headline
verdict and ranked fixes already loaded. Dashboard v2 (1.9.0) turns
every finding into a calm plain-English card — what's wrong, why it
matters, how to fix it, who fixes it (🟢 WinTune safely / 🟡 you
manually / 🔵 no fix needed), risk + undo, severity in words
(Fix first / Worth doing / Ignore). Since v1.12.0 the dashboard WinTune opens is served
locally (127.0.0.1, one-time token) so fix cards and the catalogue
get real buttons -- **Preview plan -> summary -> Apply -> Undo** --
no PowerShell for beginners, with the copy-preview command kept as
the advanced option on every card. Network fixes need administrator
permission to apply: preview still works, and the card calmly offers
**Reopen WinTune with permission** (Windows UAC prompt; same results
dashboard, preview + confirm again -- nothing changes before that).
Raw Windows errors never headline a card; they sit behind an
"Advanced: technical details" toggle. **Fix what's safe** (v1.13.0)
batches only measured, reversible fixes behind one preview + one
confirmation -- DNS/profile/NIC when flagged, plus filing loose
files in Downloads/Documents when found -- each with its own journal,
individual + Undo-all buttons, one administrator prompt for the
group, and honest before -> after proof (re-measured, variance
labelled). Duplicates/relocate/startup/manual fixes are never
batched. Since v1.14.0 the dashboard wears a calm editorial design -- light report-card theme (dark follows your system), giant grade letter, module rows, sticky tab views (Overview / What to do / All fixes / module detail), collapsible catalogue, 44px tap targets and a print-friendly summary; screenshots in this README should be refreshed from the new look. A copyable **short summary** (grade, healthy checks, fixes
done/available, proof; no paths/usernames/IPs) sits at the top. Opened as a plain file there are
no buttons and nothing can run from the browser (see
[docs/dashboard-bridge.md](docs/dashboard-bridge.md) for the threat
model: a random website cannot trigger the buttons). No PowerShell, no
execution-policy step, no dragging files. **Nothing is applied or
changed**; applying a fix is always a separate, reviewed step with
preview, journal and undo. The dashboard also shows the full
**"What WinTune can fix" catalogue** (v1.11.0) — every fix with
what/how/who (🟢 WinTune / 🟡 manual / 🔵 normal)/risk/undo, even
when your audit did not trigger it. After the audit, both the exe
and the `.bat` offer **optional actions** (type `A`, or Enter to
finish and change nothing): organise loose files, find duplicates
(quarantine, never delete), relocate a heavy folder — each scans
first, shows a plan summary, and only moves anything after you
type `APPLY`, journal-first with an undo command printed. If Python is missing, the launcher says
exactly how to install it — it never installs anything silently.
Windows may show a SmartScreen "unknown publisher" warning for a
downloaded `.bat`: choose **More info → Run anyway** only if you
downloaded it from this repo.

> ⚠️ **Privacy:** `WinTune-Results.html` and the results files
> describe *your* machine — file names, folder paths, app and
> process names, Wi-Fi network name. Read them before sharing.

**Advanced / manual path.** Prefer running collectors yourself?
Open PowerShell in the folder:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\collect-results.ps1            # network -> results.txt
.\collect-memory-storage.ps1     # memory/storage/processes
.\collect-boot.ps1               # boot/startup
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
python -m unittest discover -s tests -v    # 369 tests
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
| **Memory** (`lib/Memory.ps1`, `memory-audit`) | Pressure verdict, essential floor, startup cost, ranked fixes, myths debunked | 🆕 New in 1.1.x — CI-tested, first real laptop run done, polish in 1.1.3 |
| **Storage** (`lib/Storage.ps1`, `storage-analyze` / `storage-plan`) | Drive pressure, reclaimable-by-category, quarantine/organisation plan with undo | 🆕 New in 1.1.x — CI-tested, first real laptop run done, polish in 1.1.3 |
| **Processes** (`lib/Processes.ps1`, `process-audit`) | Census by category, svchost/browser explanation, realistic target, safe autostart reductions | 🆕 New in 1.1.x — CI-tested, first real laptop run done, polish in 1.1.3 |
| **Duplicates** (`lib/Duplicates.ps1`, `duplicates-analyze` / `duplicates-plan`) | Verified duplicates (size + SHA256, sample-then-full), keep-one reasoning, quarantine with undo — never auto-delete | 🆕 New in 1.4.0; scan fixes in 1.4.1/1.4.2 after laptop runs |
| **Relocation** (`lib/Relocate.ps1`, `relocate-plan`) | Move a heavy folder off the Desktop: dry-run, journal-first, verified, shortcut left behind, undo — cross-drive refused by default | 🆕 New in 1.5.0 |
| **Boot + startup** (`lib/Boot.ps1`, `boot-audit`) | Real boot durations + named degradation culprits from Diagnostics-Performance, Fast Startup reported (never flipped), startup inventory with protected/caution/disable/delay verdicts, journal-first autostart apply with undo — services never touched | 🆕 New in 1.6.0 |
| **Declarative** (`lib/Declarative.ps1`, `declarative.py`) | Desired state as code: plan/diff, journal-first apply, verified undo, drift severity | ✅ Implemented |
| **Budgets** (`wintune_next/budgets.py`) | Performance SLOs (boot, idle RAM/CPU, jitter, bufferbloat…) with breach attribution | ✅ Implemented |
| **Bundle / bootstrap** (`lib/Bootstrap.ps1`, `bundle.py`) | Reproducibility bundle (config + winget apps + settings); fresh-install bootstrap, dry-run default | ✅ Implemented |
| **One-click launcher + Dashboard** (`WinTune.bat`, `dashboard.html`) | Double-click: read-only checks run, pre-loaded results dashboard opens itself. Manual drop-in still works; parsed entirely in your browser, offline, nothing uploaded | ✅ Calm issue cards in 1.9.0 (launcher 1.8.0, dashboard 1.7.0); demo data labelled synthetic |
| **WinTune.exe packaging** (`packaging/`) | One-file exe (PyInstaller) built by GitHub Actions on a Windows runner from the tagged source: double-click, checks run, dashboard opens — no Python, no `.bat`, no admin. Unsigned; SmartScreen + checksum guidance in [docs/exe-and-smartscreen.md](docs/exe-and-smartscreen.md) | 🆕 New in 1.10.0; downloadable from the first release published with it attached |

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
  **undo is verified** against the journal, not assumed.
- **Never** auto-deleted, auto-uninstalled, or process-killed. Cleanup
  is quarantine-before-deletion; uninstalls are commands for your review.
- **Never disabled:** Windows services, Defender, the firewall, Windows
  Update. The recommender cannot even *suggest* crossing these lines.
- **Myths filtered in code + tests:** Nagle/registry placebos, RAM
  cleaners, pagefile disabling, service-disabling lists, "50 processes"
  debloaters — debunked and un-recommendable.
- **Config typos are loud errors**, not silently ignored keys.
- **No telemetry, no cloud, no account.** Sharing is manual and redacted
  (usernames, paths, machine names, emails, SIDs stripped; secrets
  rejected by validation).

Full text: [docs/safety.md](docs/safety.md).

## Honest limitations

- **PowerShell validation is uneven.** The network module is
  hardware-verified on the author's laptop, and all modules run in CI
  (PSScriptAnalyzer + Pester on Windows, 369 Python tests on Linux).
  But memory/storage/processes are new in 1.1.x and their **first real
  laptop run is still pending** — treat their first outing as a test
  flight: read-only collectors first, dry-run everything.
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

- First real-hardware validation of memory/storage/processes, then fix
  what reality teaches.
- Evening network-probe scheduled task with grade-drop alerts.
- Router SQM helper and ISP evidence-pack export polish.
- Structured culprit storage, data retention/rollups, machine profiles.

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
