# WinTune Next (prototype)

**Vision: declarative, reproducible Windows** -- dotfiles/NixOS thinking
for Windows. Desired state as code, plan before apply, journal-first
with verified undo, drift detection, performance budgets, A/B-proven
changes, fresh-install bootstrap. Not a debloater, not a registry-hack
pack. Read **VISION.md** first; **NETWORK.md** for gaming network;
**IDEAS.md** for critique + phased roadmap.

A "next level" prototype for [WinTune](https://github.com/Ayan1302/WinTune),
built separately so nothing in the real repo changes. Cherry-pick what you
like; ignore the rest. Everything here is **read-only**: it analyses and
recommends, it never changes the system. Applying stays WinTune's
`apply -DryRun` → `apply` → `undo` flow, and the safety rules are unchanged
(nothing uninstalled, services never disabled, Defender/Update untouched).

See **IDEAS.md** for the full critique of the current code and the
prioritised roadmap. This README is just: what exists, how to try it, how
it would integrate.

## What's here

| Piece | What it does |
|---|---|
| `wintune_next/stats.py` | Boot analytics: median/MAD robust z-scores per boot, change-point detection ("boots got ~17s slower from 5 Dec"), evidence-ranked culprit scoring |
| `wintune_next/memory.py` | Per-app memory trend as MB/day (Theil–Sen slope over real time), replacing first-3-vs-last-3 medians |
| `wintune_next/recommend.py` | Explainable recommendations joining boot culprits × startup entries × memory trends, with keep-list and protected-item filtering |
| `wintune_next/config.py` | `wintune.json` schema validation (typos become loud errors) + named profiles (`balanced`/`gaming`/`battery`) with diff preview |
| `wintune_next/redact.py` + report | Structured JSON report export with privacy redaction (usernames, paths, machine names, emails, SIDs) for safe sharing |
| `wintune_next/dashboard.py` | Dashboard v2: verdict-first, baseline band + regression markers + change-point on the boot chart, memory chart, responsive, light/dark, offline, instant |
| `lib/Next.ps1` | Drop-in PowerShell: pure-PS robust verdicts + config validation (no Python needed), startup-JSON export, wrapper to the Python core |
| `wintune_next/network.py` | Gaming network analytics: ping/traceroute parsing, latency/jitter/loss grades, bufferbloat (idle vs loaded), evening degradation, explainable fixes, placebo-myth filter, A/B experiment verdicts |
| `lib/Network.ps1` | Drop-in PowerShell: read-only network audit (adapter/Wi-Fi/DNS/MTU/profile/NIC/Delivery Optimisation), interleaved probes, bufferbloat test, dry-run suggestions, journal-first apply/undo for 3 safe changes |
| `NETWORK.md` | Router/SQM guidance, wired-vs-Wi-Fi, CGNAT reality, DNS trade-offs, ISP evidence pack, A/B protocol, myths debunked |
| `VISION.md` | Manifesto/architecture: principles, budgets, what WinTune is NOT, honest Linux comparison |
| `wintune_next/declarative.py` + `lib/Declarative.ps1` | Desired-state engine: plan/diff, journal-first apply, crash rollback, verified undo, idempotency, drift severity |
| `wintune_next/budgets.py` | Performance SLOs (boot/idle/startup/jitter/bufferbloat/DPC): compliance, breaches, culprits |
| `wintune_next/bundle.py` + `lib/Bootstrap.ps1` | Reproducibility bundle (config+winget apps+settings): validate/diff/import-plan; fresh-install bootstrap, dry-run default |
| `wintune_next/benchmark.py` | Before/after benchmark verdicts with noise handling (boot/launch/idle/network/frame-time) |
| `wintune_next/idle.py` | Idle footprint audit: essential/user-chosen/bloat-candidate/unknown, safety-filtered |
| `tests/` | 57 Python unit tests + Pester suites for the PowerShell ports |
| `.github/workflows/ci.yml` | CI: Python tests on Linux, PSScriptAnalyzer + Pester on Windows |
| `sample-data/`, `demo/` | Synthetic data with a planted boot regression + memory leak, and the generated demo report/dashboard |

**Why Python for the core?** The analytics are statistics over CSV/JSON —
exactly the code that benefits from fast, cross-platform unit tests, and
this prototype was built/tested on Linux where PowerShell isn't available.
The PowerShell module covers the boot-verdict maths natively so WinTune
keeps working with zero new dependencies; Python is the optional
"deep analysis" layer. If you'd rather stay pure-PowerShell, `stats.py`
and `config.py` are the two files worth porting (both are stdlib-only,
no clever tricks).

## Try it (2 minutes, any OS with Python 3.10+)

```bash
cd wintune-next
python -m wintune_next demo --dir demo     # synthetic data + report + dashboard
open demo/dashboard.html                   # or just double-click it
python -m wintune_next network-demo        # synthetic bufferbloat story
open demo/network/network-dashboard.html
python -m wintune_next network-myths       # placebos, debunked
python -m wintune_next vision-demo         # declarative+budgets+bundle+benchmark+idle
cat demo/vision/VISION-DEMO.md
python -m unittest discover -s tests -v    # 57 tests
```

The network demo plants its own story: daytime idle is fine (~19 ms to a
Mumbai game proxy), but evenings bring Wi-Fi jitter spikes plus a
background updater saturating the uplink, so loaded latency balloons
(bufferbloat grade F). The analytics rank SQM, Ethernet and capping the
updater top -- and suggest zero registry placebos. See NETWORK.md.

The boot demo data has a story planted in it: boots are ~52s for a month, then
a chat app and a music app start auto-launching and boots shift to ~70s;
the chat app also leaks ~220 MB/day. Watch the analytics find both.

## Try it on your real WinTune data (Windows)

```powershell
# from your WinTune folder, with wintune_next\ copied in (see below)
python -m wintune_next analyze   --boots data\boots.csv
python -m wintune_next validate  --config config\wintune.json
python -m wintune_next profile   --config config\wintune.json --name gaming
python -m wintune_next recommend --boots data\boots.csv --memory data\memory.csv `
    --startup data\startup.json --config config\wintune.json
python -m wintune_next report    --boots data\boots.csv --memory data\memory.csv `
    --startup data\startup.json --config config\wintune.json `
    --redact --out report.json
python -m wintune_next dashboard --boots data\boots.csv --memory data\memory.csv `
    --startup data\startup.json --config config\wintune.json --out dashboard-v2.html
```

Network on real data (Windows): `Invoke-WTNetwork -BenchmarkDns`,
`Invoke-WTNetworkProbe -Count 100 -Load idle`, `Invoke-WTBufferbloatTest`,
`Export-WTNetworkAudit -BenchmarkDns`, then
`python -m wintune_next network-analyze --probes data\network-probes.csv
--audit data\network-audit.json --html network.html`. Game endpoints go
in config `network.endpoints` (e.g. `"valorant-mumbai=<address>"` from
the in-game net graph) -- never hardcoded. A/B any change with
`network-ab` before believing it helped.

`data\startup.json` comes from the PowerShell side:
`Export-WTStartupJson` (in `lib/Next.ps1`), or `Invoke-WTNext recommend`
does the export + call in one step.

## How it would integrate into WinTune

1. **Zero-dependency first step:** copy `lib/Next.ps1` → `lib\Next.ps1`,
   add `'Next'` to the module list in `wintune.ps1`. Then:
   - call `Test-WTConfig` at the top of `Invoke-WTApply` and refuse to
     apply an invalid config (printing the problems);
   - swap the regression rule in `Invoke-WTBootTrack` for
     `Get-WTBootVerdict` (prior boots from history, label → Flag).
2. **Optional analytics layer:** copy `wintune_next\` into the repo root.
   Add commands `analyze`, `recommend`, `report` to the `ValidateSet` in
   `wintune.ps1`, each delegating to `Invoke-WTNext <action>`.
3. **Dashboard:** point `dashboard` at `Invoke-WTNext dashboard` when
   Python is present, falling back to the current `Invoke-WTDashboard`.
   (Or port `dashboard.py`'s chart to PowerShell — it's string building.)
4. **Tests/CI:** copy `tests\` and `.github\workflows\ci.yml` as-is.
5. **Network:** copy `lib/Network.ps1` → `lib\Network.ps1`, add
   `'Network'` to the module list and a `network` command →
   `Invoke-WTNetwork`. Add the `network` config section (schema in
   `config.py`/`Next.ps1`). Probes append to `data\network-probes.csv`;
   a future evening-probe scheduled task mirrors Boot Tracker.
6. **Profiles:** add `apply -Profile gaming` that deep-merges the profile
   over the config in memory, prints `diff_config` output, then runs the
   existing apply path. No new mutation code needed.

## What was deliberately NOT changed

- Nothing in the upstream repo was modified; this folder is standalone.
- No new system mutations anywhere: no service changes, no Defender or
  Windows Update changes, no uninstalls, no registry writes. The
  recommendation engine cannot even *suggest* touching protected items
  (Defender, Update, services, keep-list) — they're filtered before
  scoring, and there's a test that fails if that regresses.
- No telemetry. The dashboard and report are local files; redaction
  exists so sharing them is safe and manual. Network probes only ping
  endpoints you configure (plus gateway/anycast baselines) when you
  explicitly run them; the bufferbloat test asks you to generate load
  yourself rather than saturating your link unasked.
- No placebo latency tweaks: Nagle/NetworkThrottlingIndex/TCP-optimizer
  class changes are debunked in NETWORK.md and hard-filtered out of
  recommendations, with tests. The only network mutations offered are
  DNS servers, home profile, and NIC power saving -- dry-run first,
  journal-before-change, undo from journal.
- WinTune's data formats are read as-is (`boots.csv`, `memory.csv`,
  `wintune.json`). One suggested future change (structured culprit JSON)
  is in IDEAS.md, not imposed here.

## Honest limitations

- Built and tested on Linux with synthetic data. The Python core is
  fully unit-tested; `lib/Next.ps1` and `lib/Network.ps1` are
  syntax-checked by eye and have Pester suites, but have **not** been
  executed (no PowerShell on the build VM) — run
  `Invoke-Pester .\tests\Next.Tests.ps1, .\tests\Network.Tests.ps1`
  on Windows first, and dry-run `Invoke-WTNetworkApply` before `-Apply`.
- ICMP probes are a proxy for UDP game traffic; comparisons (idle vs
  loaded, A vs B) are trustworthy, absolute values approximate.
  Per-process bandwidth needs ETW/Resource Monitor; the audit reports
  connections + interface state honestly instead of faking rates.
- Culprit seconds from Windows overlap (parallel work). Scores rank
  culprits by evidence; they are not promised savings, and the UI says so.
- Change-point detection finds the single biggest regime shift, not
  gradual drift or multiple shifts. Good enough for "when did it get
  slow?", not a full time-series model.
