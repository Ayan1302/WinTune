# WinTune vision: declarative, reproducible Windows

> Not a debloater. Not a registry-hack pack. Not another black-box
> "optimizer" with a big red TURBO button.
>
> WinTune is **dotfiles / NixOS thinking for Windows**: your machine's
> desired state written down as code, applied idempotently, journalled
> before every change, verified after, watched for drift, and held to
> measured performance budgets. The goal is a Windows install so clean,
> transparent and reproducible that people start comparing it to Linux
> — and the comparison survives scrutiny because every claim is a
> measurement, not a vibe.

## The problem with the genre

Windows "optimisation" tools mostly do three things: delete stuff,
flip undocumented registry values, and show a fake before/after number.
They break Windows Update, Defender, search, the Store, and future
feature updates; they can't tell you what they changed; they can't
undo it reliably; and their "gains" evaporate under an A/B test with
enough samples. Users learn to fear both the tools *and* their own OS.

Linux earned its reputation differently: transparency (you can read
what the system is doing), reproducibility (dotfiles, declarative
config, package manifests), minimalism (idle means idle), and user
control that doesn't require breaking the OS. Windows will never be
Linux — different kernel, driver model, update cadence, telemetry and
compatibility obligations — and WinTune should never pretend
otherwise. But those four *qualities* are portable, and almost nobody
is bringing them to Windows honestly. That's the opening.

## Principles (non-negotiable)

1. **Measure → decide → apply with undo → watch drift.** No change
   without a measurement motivating it and a way back from it.
2. **Desired state as code.** `wintune.json` (plus profiles and a
   bundle manifest) is the source of truth. If it isn't in the config,
   WinTune doesn't do it. Config is validated loudly; typos are errors.
3. **Plan before apply.** Terraform-style: `plan` shows the exact diff
   between current state and desired state. Apply executes the plan,
   nothing else. Re-running apply on a converged machine is a no-op
   (idempotent) — and the test suite proves it.
4. **Journal-first, verified undo.** The before-state is written to
   disk *before* the first mutation, updated as changes land, and
   undo verifies the machine actually matches the journal afterwards.
   A crash mid-apply is recoverable, not a mystery.
5. **Safety lines are hard filters, not preferences.** Nothing
   uninstalled by default, services never disabled, Defender and
   Windows Update untouched, firewall on. The recommender *cannot*
   suggest crossing these lines — enforced in code, covered by tests,
   including placebo "latency fixes" (Nagle, NetworkThrottlingIndex,
   TCP optimizers) that debunk themselves under measurement.
6. **Performance budgets, not promises.** Boot time, idle RAM/CPU,
   startup count, network jitter/loss, DPC latency: each gets an SLO
   (e.g. "p95 boot ≤ 60 s", "idle RAM ≤ 45% of 16 GB", "evening game
   jitter ≤ 5 ms"). Compliance is tracked over time; breaches alert
   with culprit attribution. If WinTune claims a win, a budget moved.
7. **Experiments beat opinions.** Every tweak is an A/B test with
   enough samples to beat noise, interleaved blocks, and a verdict
   function that is allowed to say "within noise — revert it".
   Unproven tweaks do not accumulate.
8. **Reproducibility.** Fresh Windows install → one bootstrap command
   → known-good state: config, apps (winget manifest), settings,
   profiles. The bundle is diffable, versionable, shareable (redacted).
9. **Transparency.** Every change explained in plain language, logged,
   and reversible. Reports are local files. No telemetry, no cloud,
   no account. Sharing is manual and redacted.
10. **Honest benchmarks.** Repeatable protocols, noise handling,
    medians and p95s, sample counts printed next to every claim.
    Where Windows can't match Linux (idle footprint floor, update
    restarts, driver/DPC variance, telemetry), say so plainly.

## What WinTune is NOT

- Not a debloater: it doesn't mass-uninstall apps or gut components.
  Idle-footprint audit *categorises* what runs and why; removal, if
  ever offered, is per-app, informed, and reversible.
- Not a registry-hack pack: undocumented values with folklore
  justifications are debunked, not shipped.
- Not a "gaming booster": it won't kill services, disable security,
  or promise FPS. It removes measured interference (background upload
  saturation, Wi-Fi jitter, memory pressure) and proves it.
- Not a Linux clone: no fake Unix layer, no pretending Windows
  internals are something they're not. It borrows Linux *values*,
  implemented the Windows way (PowerShell, winget, scheduled tasks,
  documented settings).

## Architecture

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

Layers, as built in this prototype:

| Layer | Prototype | Status |
|---|---|---|
| Measurement | boot/memory/network analytics, idle audit | built, tested |
| Budgets | `wintune_next/budgets.py` SLO compliance + breaches | built, tested |
| Recommendations | explainable, safety/myth-filtered | built, tested |
| Experiments | A/B verdicts, sample-size guidance, benchmark harness | built, tested |
| Declarative engine | `wintune_next/declarative.py` plan/journal/verify/undo on synthetic state; `lib/Declarative.ps1` drop-in design | prototype |
| Reproducibility | bundle export/import validation + diff; `lib/Bootstrap.ps1` dry-run-first | prototype |
| Network | audit/probes/bufferbloat/SQM guidance (`NETWORK.md`) | built, tested |
| Dashboard | verdict-first, offline HTML | built |

## Performance budgets (starting set, tune per machine)

| Budget | Example SLO | Why |
|---|---|---|
| Boot | median ≤ 55 s, p95 ≤ 70 s | the daily first impression |
| Idle RAM | ≤ 7 GB on 16 GB after 10 min idle | headroom for games/work |
| Idle CPU | ≤ 3% sustained | fans, battery, DPC headroom |
| Startup entries | ≤ 8 enabled, all classified keep/disable | drift has an opinion |
| Network (game endpoint) | median ≤ 35 ms, jitter ≤ 5 ms, loss ≤ 0.1% | CS2/Valorant feel |
| Bufferbloat | grade B or better (≤ +15 ms p95 loaded) | household-proof matches |
| DPC latency | p99 ≤ 500 µs (where measurable) | audio/game stutter |

Budgets are *yours*: a Legion gaming laptop and a thin-and-light get
different numbers. The system tracks compliance and attributes
breaches; it does not shame you with someone else's thresholds.

## Where Windows can't match Linux (say it plainly)

- **Idle floor:** Windows services, Defender, search indexing and the
  shell set a higher idle RAM/CPU floor than a minimal Linux desktop.
  WinTune can approach a clean floor and prove it; it cannot repeal it.
- **Updates:** Windows Update will occasionally reboot, re-enable, or
  change defaults. Drift detection exists precisely because the OS
  moves under you; Linux-style total control isn't on offer.
- **Drivers/DPC:** vendor driver quality varies; DPC spikes from Wi-Fi/
  GPU drivers are diagnosable, not always fixable in software.
- **Telemetry/privacy:** settings can reduce, not eliminate, OS
  telemetry. WinTune reports state; it doesn't sell false privacy.
- **Compatibility tax:** anti-cheat, games, and pro apps are why this
  machine runs Windows at all. Optimisation that breaks them is failure.

Earning the Linux comparison means being *more* honest than the
optimizer genre, not louder. Transparency, reproducibility,
minimalism, control — measured.

## Roadmap

Phased plan with effort/risk lives in IDEAS.md: (1) safety/correctness
fixes, (2) measurement/analytics, (3) declarative engine,
(4) reproducibility/bootstrap, (5) polish/release. The prototype in
this folder is the evidence base for each phase.
