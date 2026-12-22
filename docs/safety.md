# Safety

WinTune exists because the Windows "optimizer" genre is full of tools that
break machines and can't undo it. Safety here is structural — enforced in
code and covered by tests — not a promise in a README. These lines are
also hard contribution rules ([CONTRIBUTING.md](../CONTRIBUTING.md)).

## The loop

**Measure → decide → apply with undo → watch drift.** No change without a
measurement motivating it and a way back from it. Recommendations propose
config diffs; they never auto-apply.

## Hard lines (never crossed)

- **Defender, the firewall and Windows Update are never disabled** — not
  by code, not by config, not by recommendation, not by documentation
  suggesting you do it manually.
- **Services are never disabled.**
- **Nothing is uninstalled by default.** No debloat lists. The idle audit
  categorises what runs and why; removal, if ever offered, is per-app,
  informed and reversible.
- **No placebo tweaks.** Nagle-class registry folklore is debunked
  ([NETWORK.md](../NETWORK.md), [faq.md](faq.md)) and hard-filtered out of
  recommendations, with tests. A tweak ships only with A/B evidence that
  beats noise *and* a practical-effect floor.
- **Protected items are filtered before scoring.** The recommender cannot
  suggest touching Defender, Update, services or keep-list entries; a
  test fails if that regresses.

## Mutation contract

Every path that can change the system follows the same contract:

1. **Dry-run by default.** Preview is the default; mutation requires an
   explicit `-Apply`.
2. **Plan before apply.** The exact diff between current and desired
   state is shown first. Apply executes the plan, nothing else.
3. **Journal-first.** The before-state is written to disk *before* the
   first mutation and updated as each change lands. (Writing the backup
   after the changes — the classic failure — is critique #1 in
   [IDEAS.md](../IDEAS.md).)
4. **Crash-safe.** A failure mid-apply rolls back landed changes in
   reverse; a half-finished apply is recoverable from its journal, not a
   mystery.
5. **Verified undo.** Undo restores from the journal and then verifies
   the machine actually matches it, reporting differences instead of
   assuming success.
6. **Idempotent.** Re-running apply on a converged machine is a no-op,
   and the test suite proves it.

The only network mutations that exist are DNS servers, home network
profile and NIC power saving — each under the same contract.

**One honest exception: app updates (v1.19.0).** Updating an app via
winget cannot follow steps 3-5: the app maker controls the
installer and there is no reliable way back, so **app updates are
NOT undoable by WinTune**. They therefore get *more* friction, not
less: read-only preview list, unknown-version/pinned apps excluded
from one-click, warnings (restore point suggested, close the apps
first) plus an explicit acknowledgement and a confirm restating
the exact list, then per-app `winget upgrade --id --exact` (never
`--all`, never `--silent`). A note of what changed is written to
`backups/app-updates/` before the first installer runs — a record,
explicitly not an undo journal, and no Undo is offered. App
updates are never batched into "Fix what's safe". See
[app-updates.md](app-updates.md).

**Declarative profile (v1.21.0) follows the same contract.**
Export is read-only and redacted by construction (allowlisted
settings only; no SSID, paths, usernames, or IPs beyond chosen
DNS; private/router DNS opt-in). Import validates strictly
(unknown keys refused), previews grouped by administrator
permission, applies only ticked items journal-first with
verified read-back, and undoes from the journal. Private
network profile and winget app installs stay unticked by
default; app installs are **not undoable** (same honest
exception as app updates) and need an explicit
acknowledgement. A profile is not a PC clone. See
[declarative-profile.md](declarative-profile.md).

**Battery + Wi-Fi checks (v1.20.0) are read-only measurement.**
Battery health reads CIM/`powercfg` capacities (serial numbers
never collected) and never edits power plans or charge limits;
the Wi-Fi walk-around samples one fixed
`netsh wlan show interfaces` command and never connects,
disconnects or edits profiles. The SSID is shown locally only and
kept out of summaries/history/exports. See
[battery-wifi.md](battery-wifi.md).

## Config safety

- Desired state is code (`wintune.json` + profiles + bundle). If it isn't
  in the config, WinTune doesn't do it.
- **Unknown keys are errors**, with the known keys listed — a typo'd
  `stratup.disable` must be loud, not silently ignored. Values are
  type- and range-checked; power plans must be real plan names, never
  passed through as would-be GUIDs.
- `startup.keep` always wins over `startup.disable`; the same pattern in
  both lists is a validation error.
- Game/server endpoints are config, never hardcoded addresses.

## Privacy

- **No telemetry, no cloud, no account.** Reports and dashboards are
  local files. The only outbound call is the opt-in update check
  (v1.22.0): latest-release number only, no PC data sent, 24-hour
  on-PC cache, banner-link only, never a download/install -- see
  `update-check.md`.
- Sharing is manual and redacted: usernames, paths, machine names, emails
  and SIDs are stripped (`wintune_next/redact.py`), and bundles are
  validated to reject secrets.
- Network probes ping only endpoints you configure (plus gateway/anycast
  baselines), only when explicitly run. The bufferbloat test asks you to
  generate load yourself rather than saturating your link unasked.
- Runtime state (`data/`, `backups/`, journals, logs) is machine-local
  and git-ignored. Never commit real machine data.

## Honest limits of the safety story

- The Python core is fully unit-tested. The PowerShell modules
  have Pester suites but still need a first full run on real Windows
  hardware — run `Invoke-Pester .\tests\Common.Tests.ps1, .\tests\Next.Tests.ps1, .\tests\Network.Tests.ps1, .\tests\Safety.Tests.ps1`
  and dry-run every apply path before `-Apply`.
- ICMP probes proxy UDP game traffic; comparisons are trustworthy,
  absolute values approximate.
- Culprit seconds overlap (parallel work); scores rank culprits and are
  never promised savings.
- Scheduled tasks running from a user-writable folder are a conscious
  trade-off for a personal tool: anything that can write to the WinTune
  folder could get code execution at logon. Keep the folder somewhere
  only you can write.
- Windows itself moves under you (updates re-enable and change defaults).
  Drift detection exists for exactly this; total Linux-style control is
  not on offer, and WinTune doesn't pretend otherwise.
