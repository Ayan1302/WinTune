# WinTune: critique + prioritised ideas

> **Status (v1.0.0, 2026-12-19):** Phases 1–5 of the roadmap below are
> implemented in WinTune Next v1.0 — safety/correctness (journal-first
> apply, verified undo, config validation, dry-run defaults), measurement
> & analytics (boot/memory/network, idle audit, budgets, A/B framework),
> the declarative engine (plan/diff/idempotent apply, profiles, drift
> severity), reproducibility/bootstrap (bundle validate/diff/import-plan,
> dry-run bootstrap), and release polish (versioning, changelog, docs,
> examples, contributing rules). See [CHANGELOG.md](CHANGELOG.md) and the
> README roadmap table.
>
> **What remains:** first full PowerShell validation on real Windows
> hardware (Pester suites exist; dry-run before `-Apply`), adding
> `.github/workflows/ci.yml` to GitHub manually (the pushing GitHub App
> lacks the `workflows` permission — instructions in the README), evening
> network-probe task with grade-drop alerts (#22), router SQM helper
> (#23), ISP evidence-pack export (#24), structured culprit storage
> (#10), data retention/rollups (#11), and machine-profile abstraction
> (#12).
>
> The original critique, ideas table and phased roadmap are kept below
> unchanged as the design record.

Written after reading the whole repo (13 files, ~1,650 lines). First, what's
already good, because it constrains everything below: the
measure → decide → apply (with undo) → drift-watch loop is the right shape,
keep-list-wins is the right default, and "nothing uninstalled, services
never disabled, Defender/Update untouched" is a genuinely trustworthy
philosophy in a genre (Windows "optimizers") full of registry-cleaner
snake oil. Every idea here is designed to strengthen that, not dilute it.

## Honest critique: gaps, fragile spots, bugs

Ordered roughly by "could bite you" rather than by file.

### Correctness / safety

1. **Apply writes its backup after making the changes**
   (`lib/Apply.ps1` `Invoke-WTApply`, backup written at the end). A crash,
   power loss or exception mid-apply leaves changes with no undo record —
   exactly the failure the backup exists for. Fix: write a journal/backup
   file *before* the first change and update it as records accumulate
   (or write per-change records append-only). Backup filenames also have
   one-second resolution (`apply-yyyyMMdd-HHmmss.json`), so two applies in
   the same second overwrite each other.
2. **Game Mode force-kills after 3 seconds** (`lib/Memory.ps1`
   `Start-WTGameMode`): `CloseMainWindow`, sleep 3, `Stop-Process -Force`.
   For an app with unsaved state (a chat draft, a half-written note) that's
   data loss with no prompt. Also the state file is written *after*
   closing apps, so a crash mid-close loses the restore list; and only the
   first process's path is remembered for reopening. Fix: write state
   first, make force-kill opt-in per app, report which apps didn't close
   gracefully.
3. **Undo doesn't verify** (`Invoke-WTUndo`): `powercfg /setactive` exit
   code unchecked (apply checks it, undo/game don't), and there's no
   post-undo verification that startup entries actually match the backup.
   A `verify` pass ("state matches backup: yes/no, differences: …") would
   close the loop the README promises.
4. **`maintain` has no dry-run** (`lib/Maintain.ps1`): it's the only
   destructive command without a preview. It recursively deletes temp
   files older than N days and empties directories, with no size preview
   and no record of what was deleted. It fits the philosophy to add
   `-DryRun` ("would delete 412 files, 1.8 GB") since every other
   mutating path has one.
5. **Config is trusted blindly** (`lib/Common.ps1` `Get-WTConfig`):
   typo'd keys are silently ignored (`Get-WTOpt` defaults), an unknown
   `power.plan` is passed to `powercfg` as if it were a GUID
   (`Apply.ps1` line 49), and `boot.*`/`drift.*`/`delayedLaunch.*` are
   dereferenced directly, so a trimmed config breaks background tasks
   silently. → **Built in this prototype** (validation, see README).

### Measurement quality

6. **Boot regression rule is a fixed threshold on a contaminated baseline**
   (`lib/Boot.ps1` `Invoke-WTBootTrack`): median of the previous 10 boots,
   flag at +30% and +15s. If boots genuinely got slower, the baseline
   absorbs the regression within 10 boots and alerts stop; on a very
   consistent machine +30% is far too lax, on a noisy one it cries wolf.
   Flags are also computed once at import and never recomputed, so
   improving the rule doesn't fix history. → **Built** (robust z +
   change-point, recomputed from raw data every run).
7. **Culprits are stored as a display string** (`"Spotify +12.3s; …"`,
   top 4 only). That throws away the structure needed to answer "which
   culprit actually correlates with slow boots?" and truncates at 4.
   DegradationTime values also overlap (parallel work), so nothing should
   ever sum them into promised savings — the UI doesn't warn about this.
   → **Built** (parser + evidence-ranked scoring; long-term, store JSON).
8. **Culprit-to-boot attribution is nearest-in-time within 300s**
   (`Get-WTBootEvents`). Reasonable, but two boots a few minutes apart can
   still swap culprits, and `MaxEvents 50/300` silently truncates history
   on machines that boot often. Worth a comment + a "truncated" warning.
9. **Memory trend ignores time** (`Show-WTMemoryTrend`): median of first 3
   vs last 3 samples whether they span an hour or a week; and
   `memory.csv` only stores the top 15 apps, so an app falling out of the
   top 15 looks like it vanished. Leak threshold (+500 MB and ×1.5) is
   arbitrary. → **Built** (Theil–Sen MB/day slope over real elapsed time).
10. **Working set double-counts shared pages** (`Get-WTMemoryByApp`), so
    per-app RAM sums to more than physical RAM. Private bytes are already
    collected — leading with those (or labelling clearly) would be more
    honest. App-family wildcards also overmatch (`nv*`, `apple*`).
11. **Baseline diff loses information** (`lib/Baseline.ps1`): duplicate
    keys silently overwrite (per-user service suffix stripping can
    collide; drivers keyed by DeviceID; apps deduped by name hiding
    version changes), services record StartMode but not running state,
    and Microsoft scheduled tasks are excluded entirely. Drift also
    suppresses "startup changed to disabled" from "important", which
    hides exactly the change a malicious installer would want hidden in
    reverse. There's no allowlist/severity, so Windows Update noise
    trains the user to ignore drift alerts.

### Fragile / machine-specific

12. **Hardcoded to one laptop**: Lenovo Vantage advice, "GTX 1650",
    "keep ~140 GB free", Fn+Q, `D:\games\steamm` in the committed config,
    README naming the exact model. Fine for a personal tool, but it's the
    main blocker to anyone else using it — and to you using it on your
    next laptop. A `machine` section in config (or auto-detection) fixes
    most of it.
13. **Gaming power check bug**: `BatteryStatus -eq 2` means AC, but a
    fully-charged battery on AC reports 3, so `gaming` can claim "on
    battery" while plugged in (`lib/Gaming.ps1` line 71).
14. **Locale assumptions**: memory counters by English name (already
    handled with a warning — good), `fsutil` output regex, `powercfg`
    parsing. Acceptable, but worth listing as known limits.
15. **Startup coverage gaps**: RunOnce, Active Setup, logon scheduled
    tasks and services aren't startup entries here. That's a defensible
    scope, but `startup` output doesn't say "these other autostart
    locations exist and aren't shown", so "unmanaged: none" can overclaim.
16. **Dashboard** (`lib/Dashboard.ps1`): re-runs health+gaming checks on
    every view (20–40s), `minmax(420px,1fr)` overflows small screens, no
    viewport meta, computer name in the header (unshareable), fixed
    target line but no baseline/trend, memory history never charted.
    → **Built** (dashboard v2).
17. **No tests, no CI, no versioning**: ~1,650 lines of PowerShell that
    touches the registry, with no Pester tests and no PSScriptAnalyzer
    gate. The pure functions (`Get-WTMedian`, `Test-WTMatch`,
    `Compare-WTSnapshot`, plan logic) are very testable. → **Built**
    (Pester suite + CI workflow).
18. **Unbounded data growth**: `boots.csv`, hourly `memory.csv`,
    `wintune.log`, drift/health reports accumulate forever. A retention
    setting (e.g. memory samples >90 days → daily rollups) keeps the
    trend feature fast and the repo folder sane.
19. **Side effects on read paths**: `Get-WTPath` creates directories
    whenever called, including from status/dashboard reads; `status`
    also runs boot tracking. Minor, but "read-only" commands should be
    read-only.
20. **Security surface**: scheduled tasks run with
    `-ExecutionPolicy Bypass -WindowStyle Hidden` from a user-writable
    folder, and config contains executable paths + winget IDs. For a
    personal tool that's a conscious trade-off, but it deserves one
    honest paragraph in the README (anything that can write to
    `C:\tools\WinTune` gets elevated code execution at logon).

## Prioritised ideas

Value = user benefit if it works. Effort/risk are honest for a solo
maintainer. "Built" = working code in this prototype.

| # | Idea | Value | Effort | Risk | Status |
|---|------|-------|--------|------|--------|
| 1 | Boot regression analytics: robust z-scores, change-point ("slower since when"), evidence-ranked culprits | High — turns alerts into explanations | M | Low (read-only) | **Built** |
| 2 | Explainable recommendations connecting measurement → config, with keep-list/protected filtering | High — closes the measure→decide loop | M | Low (advice only, dry-run) | **Built** |
| 3 | Config validation + named profiles with diff preview | High — kills silent-typo failures | S–M | Low | **Built** |
| 4 | Structured JSON report + privacy-redacted export | Med — shareable debugging, future-proof data | S | Low | **Built** |
| 5 | Dashboard v2: verdict-first, baseline band, memory chart, responsive, instant | Med — daily-driver polish | M | Low | **Built** |
| 6 | Tests + CI (Pester, PSScriptAnalyzer, Python) | High long-term | S | None | **Built** |
| 7 | Apply journal: backup written before first change; undo verification | High — protects the core promise | S | Low | Designed (critique #1/#3) |
| 8 | `maintain -DryRun` + deletion report | Med | S | Low | Designed (critique #4) |
| 9 | Drift severity + allowlist (ignore known Update churn, escalate new autostarts) | Med–High — alert fatigue is real | M | Low | Idea |
| 10 | Structured culprit storage (JSON sidecar alongside boots.csv) | Med — enables better analytics | S | Low (additive) | Idea |
| 11 | Data retention/rollups for memory.csv + log rotation | Med | S | Low | Idea |
| 12 | Machine profile abstraction (de-hardcode Lenovo/GTX/paths) | Med — portability | M | Low | Idea |
| 13 | "What changed since last week" digest (drift + boot + memory in one toast/report) | Med | M | Low | Idea |
| 14 | Startup impact estimate per entry (join culprits × startup × delayed-launch) | Med | M | Low | Partially in #2 |
| 15 | Battery-aware profiles (auto-suggest battery profile on battery) | Low–Med | S | Low | Profiles built; auto-switch is not |
| 16 | Winget update *report* (never auto-install): outdated apps in health | Low–Med | S | Low | Idea |
| 17 | Boot what-if simulator ("disabling X historically correlates with −Ys") | Med but dangerous if oversold | M | Med (false precision) | Deliberately cautious in #1/#2 |
| 18 | GUI / tray app | Low for one user | XL | Med | Not recommended |
| 19 | Network module: audit + probes + bufferbloat + jitter/loss grades (CS2/Valorant) | High — gaming is a stated use; evening lag is diagnosable | M | Low (read-only; 3 journalled changes) | **Built** (`lib/Network.ps1`, `network.py`, NETWORK.md) |
| 20 | Placebo-myth filter + debunk doc (Nagle, NetworkThrottlingIndex, DNS-ping, MTU folklore…) | Med — protects the safety-first brand in a snake-oil genre | S | None | **Built** (tested) |
| 21 | A/B experiment framework (bootstrap median-diff verdict, sample-size guidance, ABAB protocol) | High — applies to every future tweak, not just network | S–M | Low | **Built** |
| 22 | Evening probe scheduled task + network drift alert (grade drop toast) | Med — catches ISP/channel degradation early | M | Low | Designed (NETWORK.md integration) |
| 23 | Router SQM helper (detect CAKE/fq_codel, shaping-rate calculator from measured throughput) | Med — bufferbloat fix is router-side, WinTune can only advise today | M | Med (router diversity) | Idea |
| 24 | ISP evidence-pack export (redacted probes + traceroutes + line stats, one file) | Med — turns complaints into tickets that get fixed | S | Low | Partially in NETWORK.md; export not built |

### Notes on the top few not built

- **#7 Apply journal** is the single highest-value *safety* change and
  it's small: create the backup file first with the full intended plan,
  append each change record as it's made, mark complete at the end.
  Undo then also works for a half-finished apply, and can report
  "journal incomplete — last completed step: power plan".
- **#9 Drift severity**: classify changes (new autostart = high, driver
  version bump = low, app version bump = info), support a
  `drift.ignore` pattern list in config, and only toast on high. This is
  what makes drift-watch sustainable for years instead of weeks.
- **#17 What-if** is tempting and risky: culprit seconds overlap and
  correlation isn't causation. If built, phrase as ranges with evidence
  counts ("on boots where X was absent, median was 9s lower, n=12"),
  never as a promise.

### Network notes (ideas 19–24)

The network module extends the same loop to the connection: audit and
probes measure, the recommender decides with evidence (bufferbloat →
SQM, Wi-Fi jitter → Ethernet, upload hog → cap/schedule, slow DNS →
resolver switch honestly labelled as menus-not-ping), and the only
mutations are three journal-first reversible changes. Game endpoints
are config, never hardcoded IPs. The myth filter is the point as much
as the analytics: in this genre, *not* suggesting Nagle edits is a
feature, and now it's a tested one.

## What I deliberately did not do

- No service disabling, no Defender/Update tweaks, no registry "cleaning",
  no debloat lists — same line WinTune draws.
- No auto-apply of recommendations. The engine proposes config edits;
  `apply -DryRun` → `apply` → `undo` remains the only mutation path.
- No telemetry, no cloud anything. Reports are local files; redaction
  exists precisely so sharing stays a manual choice. (Network probes
  ping only configured endpoints, only when explicitly run.)
- No placebo latency tweaks and no security cuts for ping: firewall/
  Defender/IPv6 stay on, MTU stays auto unless measured broken.

## Phased roadmap: from toolkit to declarative Windows

Vision and principles: **VISION.md**. The phases below sequence the
ideas above (numbers refer to the table) plus the network/vision work
(19–24) into a path a solo maintainer can actually walk. Each phase
ends shippable; nothing requires a big-bang rewrite.

### Phase 1 — Safety & correctness (do first)
*Effort: S–M. Risk: low. Value: protects the core promise.*
- Apply journal: backup-before-change + undo verification (#7,
  critique #1/#3). Prototype contract proven in
  `wintune_next/declarative.py` (crash-rollback + verified undo tests).
- `maintain -DryRun` + deletion report (#8).
- Config validation gate in `apply` (#3, built: `lib/Next.ps1`).
- Game Mode: state-before-close, opt-in force-kill (critique #2).
- Fix gaming AC/battery check (critique #13).
- Tests + CI gate on every commit (#6, built).

### Phase 2 — Measurement & analytics
*Effort: M. Risk: low (read-only). Value: every later claim depends on it.*
- Boot regression analytics + culprit scoring (#1, built).
- Memory leak trends over real time (built).
- Network module: audit/probes/bufferbloat/jitter grades (#19, built).
- Idle footprint audit + performance budgets/SLO tracking (built:
  `idle.py`, `budgets.py`); wire budgets into dashboard + drift alerts.
- Structured culprit storage (#10), data retention/rollups (#11).
- Evening network probe task + grade-drop drift alert (#22).

### Phase 3 — Declarative engine
*Effort: M–L. Risk: medium (mutation path). Value: the identity shift.*
- Plan/diff/idempotent apply/journal/verify/undo as the *only*
  mutation path (#7 generalised; prototype built, PS drop-in design
  in `lib/Declarative.ps1`).
- Profiles as desired-state deltas (#3, built) + drift severity/
  allowlist (#9) so Windows Update churn doesn't train alert-blindness.
- Recommendation engine proposes config diffs; plan previews them;
  A/B framework (#21, built) judges whether they helped.
- Machine profile abstraction (#12) so desired state survives a new
  laptop.

### Phase 4 — Reproducibility & bootstrap
*Effort: M. Risk: medium (fresh-install path). Value: "one command to
known-good" — the Linux-comparison headline.*
- Bundle export/import/diff (built: `bundle.py`); bootstrap dry-run →
  journal → winget apps → declarative apply → verify
  (`lib/Bootstrap.ps1` prototype).
- Fresh-install checklist + first-week budget measurement.
- ISP evidence-pack export (#24); router SQM helper (#23).
- Redacted bundle sharing (no secrets — validated, tested).

### Phase 5 — Polish & release
*Effort: M, ongoing. Risk: low. Value: other people can use it.*
- Versioning (semver), CHANGELOG, signed releases, update check
  (report-only, never auto-apply).
- Docs site structure: vision/principles, quickstart, config schema
  reference, network guide (NETWORK.md), myths page, benchmark
  protocol, contribution guide (safety lines are contribution rules:
  no debloat lists, no placebo registry hacks, tests required).
- Dashboard as the daily surface: budgets, drift, verdicts.
- Community desired-state examples (gaming laptop, dev workstation,
  family PC) as reviewed bundles, not tweak packs.

### What Ayan should do first
1. Phase 1 journal + config gate (smallest diff, protects everything).
2. Run the network audit/probes on the real laptop at match hours;
   configure Mumbai endpoints; fix whatever the evidence ranks first
   (likely SQM/Ethernet/upload hog — in that order of suspicion).
3. Adopt budgets for a month; let breach data, not folklore, choose
   the next optimisation.
4. Only then Phase 3 declarative apply as the single mutation path.
