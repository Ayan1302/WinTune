# Architecture

WinTune Next is a loop, not a pile of tweaks:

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

Principles and the honest Linux comparison live in
[VISION.md](../VISION.md); the critique and phased roadmap in
[IDEAS.md](../IDEAS.md). This page is the map of the code.

## Two layers

### Python core — `wintune_next/` (stdlib-only, any OS)

Analytics and planning are statistics over CSV/JSON — exactly the code
that benefits from fast, cross-platform unit tests (`tests/test_*.py`). The core is read-only/planning by default; it never
mutates the system.

| Module | Responsibility |
|---|---|
| `Common.ps1` | Shared standalone helpers: median, repo-relative paths, config discovery, logging, read-only startup inventory. Every module auto-loads it (and siblings) when missing, so dot-sourcing any single module just works |
| `stats.py` | Boot analytics: median/MAD robust z-scores, change-point detection, evidence-ranked culprit scoring |
| `memory.py` | Per-app memory trend as MB/day (Theil–Sen slope over real time) |
| `recommend.py` | Explainable recommendations: boot culprits × startup entries × memory trends, keep-list/protected filtering before scoring |
| `config.py` | `wintune.json` schema validation (unknown keys are errors) + named profiles with diff preview |
| `declarative.py` | Desired-state engine: plan/diff, journal-first apply, crash rollback, verified undo, idempotency, drift severity |
| `budgets.py` | Performance SLOs (boot/idle/startup/jitter/bufferbloat/DPC): compliance, breaches, culprits |
| `bundle.py` | Reproducibility bundle (config + winget apps + settings): validate/diff/import-plan, secret rejection |
| `benchmark.py` | Before/after benchmark verdicts with noise handling |
| `idle.py` | Idle footprint audit: essential/user-chosen/bloat-candidate/unknown, safety-filtered |
| `network.py` | Latency/jitter/loss grades, bufferbloat, evening degradation, explainable fixes, placebo-myth filter, A/B verdicts |
| `journal.py` | Journal-first apply primitives: entry lifecycle, crash recovery, verified undo (shared schema v1 with `lib/Journal.ps1`) |
| `report.py` | Unified verdict-first health report (boot/memory/network/idle/budgets/drift) → redacted JSON + self-contained HTML dashboard |
| `evidence.py` | ISP/SQM evidence pack from probe data, with an enforced honesty rule (loaded-only degradation is home queueing, not an ISP fault) |
| `profiles.py` | balanced/gaming/battery machine profiles end-to-end: desired state, diff preview, protected keys refused |
| `redact.py` | Privacy redaction for shareable reports (usernames, paths, machine names, emails, SIDs) |
| `dashboard.py`, `network_dashboard.py` | Verdict-first offline HTML dashboards |
| `cli.py` | `python -m wintune_next <command>` entry point |
| `__init__.py` | Single source of truth for the version (`__version__`) |

### PowerShell modules — `lib/` (Windows)

The Windows-side surface, compatible with Windows PowerShell 5.1 and
PowerShell 7. Everything that can mutate is **dry-run by default**,
journal-first, and undoable from the journal.

| Module | Responsibility |
|---|---|
| `Common.ps1` | Shared standalone helpers: median, repo-relative paths, config discovery, logging, read-only startup inventory. Every module auto-loads it (and siblings) when missing, so dot-sourcing any single module just works |
| `Next.ps1` | Pure-PowerShell robust boot verdicts + config validation (zero new dependencies), startup-JSON export, wrapper to the Python core |
| `Network.ps1` | Read-only network audit, interleaved probes, bufferbloat test, dry-run suggestions, journal-first apply/undo for three safe changes |
| `Declarative.ps1` | Plan/journal/verify/undo contract around a caller-supplied setter that maps state paths onto real Windows mutations |
| `Bootstrap.ps1` | Fresh-install bootstrap from a bundle: validate → winget plan → declarative apply → verify, dry-run default |
| `Journal.ps1` | Journal-first apply primitives: atomic journal before mutation, per-entry persistence, read-back verification, crash recovery, verified undo |
| `ApplyGate.ps1` | Pre-apply gate: config schema + protected-path/process refusal (incl. wildcard smuggling) before any mutation |
| `GameMode.ps1` | State-first Game Mode: restore state recorded before closing anything, graceful close with timeout, force-kill only with explicit `-Force` |
| `Maintain.ps1` | Maintenance cleanup, dry-run by default, allowlisted temp roots only, journalled before any deletion |

Why two implementations of some logic? PowerShell keeps WinTune working on
Windows with zero new dependencies; Python is the optional deep-analysis
layer and where logic is unit-tested cross-platform. **If they ever
disagree, Python wins** and the PowerShell side gets fixed. The config
schema exists in both (`config.py` / `Next.ps1`) and must be kept in sync.

## Data flow

1. **Desired state** is code: `wintune.json` (+ profiles) and, for
   reproducibility, a bundle manifest. If it isn't in the config, WinTune
   doesn't do it.
2. **Measurement** appends local data (`boots.csv`, `memory.csv`,
   `network-probes.csv`, audit/startup JSON). Runtime state (`data/`,
   `backups/`, journals, logs) is machine-local and git-ignored.
3. **Budgets** judge measurements against SLOs; breaches get culprit
   attribution, not just a red number.
4. **Recommendations** join measurements to config and propose diffs —
   safety-filtered (protected items, placebo myths) before scoring, each
   with its evidence.
5. **Plan** diffs desired vs actual state. **Apply** executes the plan
   only: journal written before the first mutation, each landed change
   marked, failure rolls back in reverse, result verified. Re-applying a
   converged machine is a no-op (idempotent, tested).
6. **Drift watch** compares actual vs desired over time, severity-ranked,
   so OS churn doesn't drown real changes.
7. **Experiments** close the loop: A/B verdicts decide whether a change
   helped beyond noise; "within noise" means revert.

## Safety architecture

Safety is structural, not a settings page (see [safety.md](safety.md)):

- Protected items (Defender, firewall, Windows Update, services,
  keep-list) are filtered **before** recommendation scoring, with tests
  that fail if that regresses.
- Placebo latency tweaks are hard-filtered by the myth list, with tests.
- The only network mutations are DNS servers, home network profile and
  NIC power saving — each journal-first with verified undo.
- Reports/bundles are local files; sharing is manual, redacted, and
  secret-validated. No telemetry anywhere.

## Testing & CI

- Python: `python -m unittest discover -s tests -v`.
- PowerShell: Pester suites in `tests/*.Tests.ps1`, PSScriptAnalyzer for
  lint. These still need their first full run on real Windows hardware.
- CI definition: `.github/workflows/ci.yml` (Python on Linux;
  PSScriptAnalyzer + Pester on Windows). It must be added to GitHub
  manually — the pushing GitHub App lacks the `workflows` permission;
  exact steps are in the README's "Honest limitations".
