# WinTune v1.8.0 — measure, decide, apply with undo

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

1. Install Python 3.10+ from python.org (tick "Add python.exe to
   PATH"), download `WinTune-v1.8.0.zip` and unzip it.
2. **Double-click `WinTune.bat`.** Read-only checks run, then your
   results dashboard opens in your browser with grades and ranked
   fixes already loaded. Nothing is changed or uploaded.

## What's new in v1.8.0

- **One-click seamless version:** no PowerShell, no execution
  policy, no dragging results files into the dashboard. Headline
  verdict + fix-this-first in plain English, on screen and in the
  console. Manual collectors and drag-drop remain for advanced use.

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
