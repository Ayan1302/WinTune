# WinTune Next

**Declarative, reproducible Windows — optimised by measurement, not folklore.**

WinTune Next brings dotfiles / NixOS thinking to Windows: your machine's
desired state written down as code, a plan shown before anything changes,
every change journalled before it lands and verified after, drift watched
continuously, and performance held to budgets you can check. The goal is a
Windows install so clean, transparent and reproducible that people start
comparing it to Linux — and the comparison survives scrutiny, because every
claim is a measurement, not a vibe.

> **Version 1.1.1** · MIT licence · Python 3.10+ analytics core (any OS) +
> PowerShell modules for Windows · No telemetry, no cloud, no account

## What it is / what it isn't

**It is:**

- A **measure → decide → apply with undo → watch drift** loop. No change
  without a measurement motivating it and a way back from it.
- **Desired state as code.** `wintune.json`, named profiles and a
  reproducibility bundle describe how the machine should be. If it isn't
  in the config, WinTune doesn't do it — and config typos are loud errors,
  not silently ignored keys.
- **Plan before apply.** A Terraform-style diff between current and desired
  state. Re-running apply on a converged machine is a no-op.
- **Journal-first, verified undo.** The before-state is written to disk
  *before* the first mutation, updated as changes land, and undo verifies
  the machine actually matches the journal afterwards. A crash mid-apply
  is recoverable, not a mystery.
- **Performance budgets, not promises.** Boot time, idle RAM/CPU, startup
  count, network jitter/loss and bufferbloat each get an SLO. If WinTune
  claims a win, a budget moved — with sample counts printed next to it.

**It isn't:**

- **Not a debloater.** It doesn't mass-uninstall apps or gut components.
  The idle-footprint audit categorises what runs and why; removal, if ever
  offered, is per-app, informed and reversible.
- **Not a registry-hack pack.** Undocumented values with folklore
  justifications (Nagle, `NetworkThrottlingIndex`, TCP "optimizers") are
  debunked and hard-filtered out of recommendations, with tests.
- **Not a "gaming booster".** It won't kill services, disable security or
  promise FPS. It removes measured interference — background upload
  saturation, Wi-Fi jitter, memory pressure — and proves it with A/B tests.
- **Not a Linux clone.** It borrows Linux *values* (transparency,
  reproducibility, minimalism, control) and implements them the Windows
  way: PowerShell, winget, documented settings. Where Windows can't match
  Linux, [VISION.md](VISION.md) says so plainly.

Safety lines are hard filters, not preferences: **nothing uninstalled by
default, services never disabled, Defender, the firewall and Windows
Update untouched.** The recommender cannot even *suggest* crossing them —
that's enforced in code and covered by tests. See
[docs/safety.md](docs/safety.md).

## Quickstart

### 0. On your Windows laptop, no git needed (5 minutes)

1. On GitHub, click the green **Code** button -> **Download ZIP**, and
   unzip it somewhere simple (e.g. `C:\WinTune2`).
2. Open **Windows PowerShell** inside that folder and run:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\collect-results.ps1
   ```

3. It runs the tests, a read-only network audit, a latency probe and
   the bufferbloat test (type `skip` if you don't want that one), then
   writes everything to `results.txt`. Read-only: nothing is applied
   or changed. (Requires Python 3.10+ from python.org, with
   "Add python.exe to PATH" ticked.)

### 1. Python analytics demo (any OS, 2 minutes)

No dependencies beyond Python 3.10+ (standard library only):

```bash
git clone https://github.com/Ayan1302/WinTune2.git wintune-next
cd wintune-next

python -m wintune_next demo --dir demo     # synthetic data + report + dashboard
open demo/dashboard.html                   # or just double-click it
python -m wintune_next network-demo        # synthetic bufferbloat story
open demo/network/network-dashboard.html
python -m wintune_next network-myths       # placebo latency tweaks, debunked
python -m wintune_next vision-demo         # declarative + budgets + bundle + benchmark + idle
cat demo/vision/VISION-DEMO.md
python -m unittest discover -s tests -v    # unit tests
```

The demo data has stories planted in it. Boots are ~52 s for a month, then
a chat app and a music app start auto-launching and boots shift to ~70 s;
the chat app also leaks ~220 MB/day. Watch the analytics find both. The
network demo is fine by day (~19 ms to a Mumbai game proxy) but evenings
bring Wi-Fi jitter plus a background updater saturating the uplink, so
loaded latency balloons (bufferbloat grade F) — and the ranked fixes are
SQM, Ethernet and capping the updater, with zero registry placebos.

Pre-generated outputs are committed under [`demo/`](demo/) if you just want
to look: [dashboard](demo/dashboard.html),
[network dashboard](demo/network/network-dashboard.html),
[vision demo](demo/vision/VISION-DEMO.md).

### 2. PowerShell on Windows (dry-run first, always)

The PowerShell modules in [`lib/`](lib/) are the Windows-side surface.
Everything that can change the system is **dry-run by default**; mutation
requires an explicit `-Apply`, writes a journal first, and can be undone
from that journal.

```powershell
# Read-only audit + probes (network / gaming)
. .\lib\Network.ps1
Invoke-WTNetwork -BenchmarkDns                 # adapter/Wi-Fi/DNS/MTU/NIC audit
Invoke-WTNetworkProbe -Count 100 -Load idle    # latency / jitter / loss
Invoke-WTBufferbloatTest                       # idle vs loaded latency

# One reversible network change — preview first, apply only when sure
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9          # dry-run
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9 -Apply   # journal-first
Undo-WTNetworkApply                                                          # restore from journal

# Declarative plan + bootstrap, both dry-run by default
. .\lib\Declarative.ps1
. .\lib\Bootstrap.ps1
Invoke-WTBootstrap -BundlePath .\bundle.json   # plan only; add -Apply to execute
```

### 3. On your real data

```bash
python -m wintune_next analyze   --boots data/boots.csv
python -m wintune_next validate  --config examples/balanced.json
python -m wintune_next profile   --config examples/balanced.json --name gaming
python -m wintune_next recommend --boots data/boots.csv --memory data/memory.csv \
    --startup data/startup.json --config examples/balanced.json
python -m wintune_next report    --boots data/boots.csv --memory data/memory.csv \
    --startup data/startup.json --config examples/balanced.json \
    --redact --out report.json
python -m wintune_next dashboard --boots data/boots.csv --memory data/memory.csv \
    --startup data/startup.json --config examples/balanced.json --out dashboard.html
python -m wintune_next network-analyze --probes data/network-probes.csv \
    --audit data/network-audit.json --html network.html
```

Sample configs live in [`examples/`](examples/) (`balanced`, `gaming`,
`battery`). Game endpoints go in config `network.endpoints` (e.g.
`"valorant-mumbai=<address>"` from the in-game net graph) — never
hardcoded. A/B any change with `network-ab` before believing it helped.

## Feature tour

### Measure

- **Boot analytics** (`wintune_next/stats.py`): median/MAD robust z-scores
  per boot, change-point detection ("boots got ~17 s slower from 5 Dec"),
  evidence-ranked culprit scoring. Culprit seconds overlap (parallel work),
  so scores rank culprits — they are never summed into promised savings.
- **Memory trends** (`wintune_next/memory.py`): per-app MB/day via Theil–Sen
  slope over real elapsed time, replacing first-3-vs-last-3 medians.
- **Idle footprint audit** (`wintune_next/idle.py`): everything running at
  idle, categorised essential / user-chosen / bloat-candidate / unknown,
  safety-filtered.
- **Network probes** (`wintune_next/network.py`, `lib/Network.ps1`):
  ping/traceroute parsing, latency/jitter/loss grades, bufferbloat
  (idle vs loaded), evening-degradation detection.

### Decide

- **Explainable recommendations** (`wintune_next/recommend.py`) join boot
  culprits × startup entries × memory trends, with keep-list and
  protected-item filtering applied *before* scoring.
- **Config validation + profiles** (`wintune_next/config.py`): unknown keys
  are errors; `balanced` / `gaming` / `battery` profiles are small
  reviewable deltas with a diff preview.
- **Placebo-myth filter**: Nagle-class tweaks are debunked in
  [NETWORK.md](NETWORK.md) / [docs/faq.md](docs/faq.md) and cannot be
  recommended.
- **A/B experiments**: interleaved blocks, bootstrap median-difference
  verdicts, sample-size guidance. The verdict function is allowed to say
  "within noise — revert it".

### Apply + undo, drift

- **Declarative engine** (`wintune_next/declarative.py`,
  `lib/Declarative.ps1`): plan/diff, journal-first apply, crash rollback,
  verified undo, idempotency, drift severity ranking.
- **Only three network mutations exist** (DNS servers, home network
  profile, NIC power saving) — dry-run first, journal-before-change,
  undo from journal.
- **Drift watch**: actual vs desired state, severity-ranked, so Windows
  Update churn doesn't train you to ignore alerts.

### Budgets

`wintune_next/budgets.py` tracks SLO compliance (boot, idle RAM/CPU,
startup count, jitter, bufferbloat, DPC where measurable), attributes
breaches to culprits, and reports trends. Budgets are yours — a gaming
laptop and a thin-and-light get different numbers. Starting set in
[VISION.md](VISION.md).

### Network / gaming

Built for CS2/Valorant from Bengaluru, generalised for anyone: jitter and
loss over headline ping, bufferbloat grading, SQM (CAKE/fq_codel) guidance,
wired-vs-Wi-Fi, CGNAT reality, DNS trade-offs honestly labelled "menus,
not match ping", and an ISP evidence pack format. Full guide:
[NETWORK.md](NETWORK.md), condensed in
[docs/network-guide.md](docs/network-guide.md).

### Reproducibility

`wintune_next/bundle.py` + `lib/Bootstrap.ps1`: a bundle (config + winget
apps + settings) that can be validated, diffed and import-planned. Fresh
Windows install → one bootstrap command (dry-run by default) → known-good
state. Bundles are shareable because redaction
(`wintune_next/redact.py`) strips usernames, paths, machine names, emails
and SIDs, and secrets are rejected by validation.

### Dashboard & reports

Verdict-first, offline HTML dashboard (baseline band, regression markers,
change-point, memory chart, responsive, light/dark) plus structured JSON
reports with privacy redaction for safe, manual sharing. No telemetry —
reports are local files.

## Architecture overview

```
desired state (code)          measurement (continuous)
  wintune.json + profiles       boot / memory / network / idle / DPC
  bundle manifest (apps)              │
        │                             ▼
        ▼                      budgets (SLOs) ── breach? ──► culprit
  plan (diff, dry-run)                │                      attribution
        │                             ▼
        ▼                      recommendations (explainable,
  journal ─► apply ─► verify   safety-filtered, A/B-tested)
        │                             │
        └────────► drift watch ◄──────┘
              (actual vs desired, severity-ranked)
```

Two layers, deliberately:

- **Python core** (`wintune_next/`, stdlib-only): statistics, planning,
  budgets, bundle validation, dashboards. Cross-platform and unit-tested
  — analytics is exactly the code that benefits from fast tests.
- **PowerShell modules** (`lib/Next.ps1`, `lib/Network.ps1`,
  `lib/Declarative.ps1`, `lib/Bootstrap.ps1`): the Windows surface.
  `Next.ps1` ports the boot-verdict maths and config validation natively so
  WinTune works with zero new dependencies; Python is the optional deep
  analysis layer. If the two ever disagree, Python wins.

Details: [docs/architecture.md](docs/architecture.md) ·
[VISION.md](VISION.md) · [IDEAS.md](IDEAS.md) (critique + roadmap).

## Safety principles

1. Measure → decide → apply with undo → watch drift. No exceptions.
2. Dry-run is the default everywhere; `-Apply` is explicit.
3. Journal before the first mutation; undo is verified, not assumed.
4. Defender, firewall and Windows Update are never disabled. Services are
   never disabled. Nothing is uninstalled by default.
5. No placebo tweaks without A/B evidence that beats noise.
6. Config is validated loudly; typos are errors.
7. No telemetry, no cloud, no account. Sharing is manual and redacted.

Full text: [docs/safety.md](docs/safety.md). These are also hard
contribution rules — see [CONTRIBUTING.md](CONTRIBUTING.md).

## Video explainer

A ~105-second explainer (plus a vertical cut) introduces the idea:
measure first, journal everything, no debloater nonsense. The narration
scripts and build scripts are in [`video/`](video/)
([script.md](video/script.md), [script-vertical.md](video/script-vertical.md)).

Rendered video/audio/poster binaries are **kept out of the repo** (see
`.gitignore`) — they bloat clones and diff badly. Publish them as
**GitHub release assets** on the v1.0.0 release instead, and link them
from the release notes. Numbers shown on screen are illustrative demo
values, not benchmarks.

## Roadmap status

| Phase | Scope | Status in v1.0.0 |
|---|---|---|
| 1 — Safety & correctness | Journal-first apply, verified undo, config validation gate, dry-run defaults, tests + CI | ✅ Implemented (CI workflow file needs manual add — see below) |
| 2 — Measurement & analytics | Boot/memory/network analytics, idle audit, budgets, A/B framework | ✅ Implemented |
| 3 — Declarative engine | Plan/diff/idempotent apply, profiles, drift severity | ✅ Implemented (Python engine + PowerShell drop-in) |
| 4 — Reproducibility & bootstrap | Bundle export/import/diff, fresh-install bootstrap (dry-run default) | ✅ Implemented |
| 5 — Polish & release | Versioning, changelog, docs, examples, contributing rules, licence | ✅ This release |

Still open (see [IDEAS.md](IDEAS.md)): evening network-probe scheduled
task with grade-drop alerts, router SQM helper, ISP evidence-pack export,
structured culprit storage, data retention/rollups, machine-profile
abstraction, and real-hardware validation of the PowerShell modules.

## Honest limitations

- **PowerShell needs testing on Windows.** The Python core is fully
  unit-tested (Linux + any OS). `lib/*.ps1` modules have Pester
  suites (`tests/Common.Tests.ps1`, `tests/Next.Tests.ps1`,
  `tests/Network.Tests.ps1`, `tests/Safety.Tests.ps1`) but were
  developed without a Windows host available — run
  `Invoke-Pester .\tests\Common.Tests.ps1, .\tests\Next.Tests.ps1, .\tests\Network.Tests.ps1, .\tests\Safety.Tests.ps1` on
  Windows first, and dry-run every apply path before using `-Apply`.
- **CI workflow must be added manually.** The GitHub App used to push this
  repo lacks the `workflows` permission, so `.github/workflows/ci.yml`
  could not be pushed with the rest of the code. To enable CI (Python
  tests on Linux; PSScriptAnalyzer + Pester on Windows):
  1. On GitHub, open the repo → **Add file → Create new file**.
  2. Name it exactly `.github/workflows/ci.yml`.
  3. Paste the contents of the local `.github/workflows/ci.yml` from this
     checkout (it is present locally; it just isn't on the remote).
  4. Commit to `main`. Alternatively, push it from a local clone with your
     own credentials: `git add .github/workflows/ci.yml && git commit -m "Add CI workflow" && git push`.
- ICMP probes are a proxy for UDP game traffic; comparisons (idle vs
  loaded, A vs B) are trustworthy, absolute values approximate.
- Culprit seconds from Windows overlap; scores rank, they don't promise.
- Change-point detection finds the single biggest regime shift, not
  gradual drift or multiple shifts.
- Windows has an idle floor (services, Defender, search, shell) that no
  honest tool repeals. WinTune approaches a clean floor and proves it.

## Contributing

Contributions are welcome within the safety lines — they are hard rules,
not style preferences. Read [CONTRIBUTING.md](CONTRIBUTING.md) first:
no Defender/firewall/Update disabling, no placebo tweaks without A/B
evidence, journal-first + verified undo for any mutation, tests required.

## Licence

MIT — see [LICENSE](LICENSE). Copyright © 2026 Ayan Mishra.

## Docs

- [Getting started](docs/getting-started.md)
- [Architecture](docs/architecture.md)
- [Network guide](docs/network-guide.md) (full version: [NETWORK.md](NETWORK.md))
- [Memory guide](docs/memory.md) — pressure, not "free RAM"; no cleaners
- [Storage guide](docs/storage.md) — scan, organise, quarantine with undo
- [Processes guide](docs/processes.md) — why 230-270 processes is normal, and what is safely reducible
- [FAQ — myths debunked](docs/faq.md)
- [Safety](docs/safety.md)
- [Vision](VISION.md) · [Ideas & critique](IDEAS.md) · [Changelog](CHANGELOG.md)
- [Examples](examples/README.md)
