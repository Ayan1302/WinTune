# WinTune v1.7.0 — measure, decide, apply with undo

WinTune is declarative, reproducible Windows optimisation. It is NOT a
debloater, registry-hack pack, or "game booster". It measures first,
explains what it found, applies only reviewed changes with a journal,
and can undo everything it did. Defender, firewall, Windows Update and
Windows services are never disabled. Nothing is auto-deleted or
auto-uninstalled.

## Modules

- **Network:** latency/jitter/loss, bufferbloat, DNS benchmark, gaming
  (CS2/Valorant) guidance, myths debunked, reversible fixes.
- **Memory:** pressure verdict, top consumers, startup RAM cost.
- **Storage:** drives, installers, duplicates (hash-verified, quarantine
  with undo — never delete), Documents/drive organisation, safe
  whole-folder relocation with shortcut + undo.
- **Processes:** census by category, safe autostart reduction.
- **Boot:** real boot-duration history, startup inventory, ranked trims.
- **Declarative engine:** plan/diff, journal-first apply, crash rollback,
  verified undo, drift detection. Performance budgets and redacted
  reports included.

## Quickstart

1. Download `WinTune-v1.7.0.zip` from the release assets and unzip it
   (or `git clone https://github.com/Ayan1302/WinTune.git`).
2. Open PowerShell in the folder:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\collect-results.ps1
   ```

3. Double-click `dashboard.html` and drag in `results.txt` (plus
   `memory-storage-results.txt` and any `data\` audit files) to see
   grades, charts and ranked fixes — parsed entirely in your
   browser, nothing uploaded. Every collector is read-only; applying
   is always a separate, reviewed step with a printed undo command.

## What's new in v1.7.0

- **Dashboard included:** `dashboard.html` at the repo root turns
  collector results into grades and ranked fixes with no manual
  analysis. Offline, client-side only, labelled synthetic demo data
  until you drop your own files in.

Explainer videos (horizontal and vertical) are attached to the GitHub
release as assets; their scripts live in [`video/`](video/).

## Safety promises

Dry-run by default. Journal before any change. Verified undo. Protected
paths, game/app/system folders and shortcuts are refused. No placebo
tweaks.

## Honest limitations

Windows cannot match Linux in every way, and WinTune won't pretend
otherwise. Startup-impact figures are estimates. Some measurements need
an admin shell. PowerShell modules are tested in CI (Pester) and on real
hardware, but your machine may differ — review every plan before applying.

MIT licence. Copyright © 2026 Ayan Mishra.
