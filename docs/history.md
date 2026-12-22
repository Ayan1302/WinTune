# History & drift watch

Since v1.17.0, every WinTune run remembers how your PC graded — on
your PC only — so the dashboard can answer "is it holding steady, or
quietly drifting back?"

## What happens when you run WinTune

After the read-only checks, WinTune.exe / WinTune.bat appends **one
small entry** to:

```text
backups\history\history.json      (inside the WinTune folder)
```

That is the same machine-local `backups\` tree that already holds
the undo journals, so it is git-ignored, survives `git pull` / ZIP
updates that keep the folder, and is one file you can delete
yourself at any time. For the exe, the folder is `WinTune-results`
next to `WinTune.exe`.

An entry holds only an allowlist: timestamp, WinTune version,
overall + per-module grades/scores, and a few key metrics (DNS
timing and *kind*, Wi-Fi signal/band/channel/link rate (never the
network name), network profile, adapter power-saving flag,
bufferbloat grade, memory commit %, drive free space as letter +
GB, process total, boot median, enabled-startup count, battery
health/wear % + cycle count since v1.20.0 -- never battery names
or serials) plus friendly names of fixes applied since the
previous check. Drift watch also flags a >=5-point battery-health
drop, +100 cycles, or a >=20-point Wi-Fi signal drop.

**Never stored:** file paths, usernames, computer names, Wi-Fi
network names, app/startup names, or IP addresses. DNS servers and
startup names are reduced to a one-way fingerprint plus a plain
kind/count, purely so drift can be detected without keeping the
identifying values — and even the fingerprints are stripped from
exports and from the copy embedded in `WinTune-Results.html`.

**Nothing is uploaded, ever.** There is no telemetry code path.
Demo data is never recorded: the dashboard's demo history is a
separate, labelled synthetic series that is never saved and never
mixes with your real history.

A re-run within 10 minutes that measures identically does not
duplicate the entry. History keeps the last 500 checks (about ten
years of weekly runs). If the history file is ever corrupted,
WinTune reports it calmly and leaves it untouched rather than
guessing or overwriting.

## The History tab

- **Grade over time** — your overall grade/score per check.
- **Monthly health summary** — checks in the last 30 days, grade
  movement, fixes applied, anything worth a look.
- **Per-module trend** — first recorded check → latest, per module.
- **Drift watch** — calm, plain-language comparisons against your
  previous check (and a ~30-day baseline when one exists):
  - "DNS changed back" (was on a fast public resolver, isn't now —
    Windows updates and router resets do this quietly)
  - "Startup creep" (enabled startup apps growing)
  - "Drive C: is filling up" (with how much, since when)
  - grade improved/slipped, home network Public again, adapter
    napping back on, boot getting slower, bufferbloat/memory/
    process-count changes — each labelled *Worth a look*,
    *Good news* or *For information*. No alarm theatre: process
    count rising is information, not a warning.
- **Recent checks** — date, grade, module grades, fixes applied
  since the previous check.

## Export and delete (your control)

In the History tab:

- **Export history (JSON)** downloads a redacted copy — grades,
  key metrics and fix names only, no paths/usernames/IPs — safe to
  share when asking for help. You can drop an exported file back
  onto the dashboard later to view it.
- **Delete history…** asks for confirmation, then deletes exactly
  `backups\history\history.json` and nothing else (undo journals
  and results are untouched). This needs WinTune to have opened
  the page (the local bridge, one-time token); opened as a plain
  file, the page cannot delete anything — deliberately — and tells
  you the one file to delete yourself. Export still works from the
  data already in the page.

Advanced equivalents:

```powershell
python -m wintune_next history show     # monthly summary + recent
python -m wintune_next history drift    # drift items, plain text
python -m wintune_next history export --out my-history.json
python -m wintune_next history delete --confirm
python -m wintune_next history record   # record current data\ audits
```

## Honest limits

- History starts when you first run v1.17.0+; earlier runs are not
  reconstructed (fixes from the last 31 days of undo journals are
  picked up on the first run, names only).
- Drift compares *checks*, so run WinTune every week or two for the
  trend to mean something. One check can wobble (Wi-Fi, a busy
  evening) — drift wording says so.
- If you move/delete the WinTune folder, history goes with it.
  Export first if you want to keep it.
